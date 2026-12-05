"""Call and statement logging: Firestore `calls/{id}` (full record + transcript) and BigQuery.

BigQuery rows go through an injected `bq_insert(table, rows)`; Firestore writes go through the
DataStore. Both run on background threads and never raise into the call. Privacy: for talk/live
calls (a judge's own speech) the BigQuery `text` column is always NULL; the transcript lives only
in Firestore.
"""
import asyncio
import json
import logging
from collections.abc import Callable
from collections import OrderedDict
from concurrent.futures import Future, ThreadPoolExecutor, wait
from dataclasses import dataclass, field
from datetime import UTC, datetime
from typing import Any

from pydantic import BaseModel

from agents.checker.store import DataStore
from backend.models import CheckResult, Turn
from scripts.bq_schema import CALLS_COLUMNS, STATEMENTS_COLUMNS

log = logging.getLogger(__name__)

# Allowlist (fail closed): only these sources may put statement text into BigQuery. Anything
# else (talk, live, missing, unknown) gets NULL text.
PUBLIC_SOURCES = frozenset({"test", "replay"})
MAX_RECORDS = 50
STATEMENT_KEYS = [c[0] for c in STATEMENTS_COLUMNS]
CALL_KEYS = [c[0] for c in CALLS_COLUMNS]
# adjacent pipeline timestamps -> stage names (epoch seconds from CallSession)
_STAGES = (("spoken_end", "turn_closed", "turn"), ("turn_closed", "spotted", "spot"),
           ("spotted", "checked", "check"), ("checked", "pushed", "push"))


class CallRecord(BaseModel):
    call_id: str
    ts: str
    source: str | None = None
    lang: str | None = None
    noise: str | None = None
    duration_s: float = 0.0
    checked: int = 0
    notes: int = 0
    fixed: int = 0
    alerts: int = 0
    ended_by: str | None = None


@dataclass
class _Call:
    call_id: str
    ts: str
    source: str | None = None
    lang: str | None = None
    noise: str | None = None
    turns: list[dict] = field(default_factory=list)
    checked: int = 0
    notes: int = 0
    fixed: int = 0
    alerts: int = 0
    fixed_note_ids: set[str] = field(default_factory=set)


def _now() -> str:
    return datetime.now(UTC).isoformat()


def _stages(timings: dict | None) -> dict[str, int]:
    """Per-stage durations in ms from the pipeline's epoch-second stamps (only complete pairs)."""
    if not timings:
        return {}
    return {name: round((timings[b] - timings[a]) * 1000)
            for a, b, name in _STAGES if a in timings and b in timings}


class CallLogger:
    def __init__(self, store: DataStore, bq_insert: Callable[[str, list[dict]], None]):
        self.store = store
        self.bq_insert = bq_insert
        self._calls: dict[str, _Call] = {}
        # one worker each keeps writes ordered; a hung BigQuery never delays Firestore
        self._bq_pool = ThreadPoolExecutor(max_workers=1, thread_name_prefix="bq-log")
        self._fs_pool = ThreadPoolExecutor(max_workers=1, thread_name_prefix="fs-log")
        self._futures: list[Future] = []
        self._records: OrderedDict[str, tuple[CallRecord, Future | None]] = OrderedDict()

    # ------------------------------------------------------------------ public API
    def start_call(self, call_id: str, start_msg: dict) -> None:
        c = self._get(call_id)
        src = start_msg.get("source")
        mode = start_msg.get("mode")
        if mode in ("talk", "live", "kb"):
            c.source = mode
        else:
            c.source = src.strip().lower() if isinstance(src, str) else None
            if c.source is None and mode == "replay":
                c.source = "replay"
        c.lang = start_msg.get("lang")
        c.noise = start_msg.get("noise")
        self._write_doc(c, "live")

    def log_turn(self, call_id: str, turn: Turn) -> None:
        self._get(call_id).turns.append(turn.model_dump())

    def log_check(self, call_id: str, check: CheckResult, action: str,
                  latency_ms: int | None, note_color: str | None,
                  stage_ms: dict | None = None, fixed_ids: list[str] | None = None) -> None:
        c = self._get(call_id)
        now = _now()
        c.checked += 1
        c.notes += action == "note"
        if action == "fixed":
            c.fixed_note_ids.update(fixed_ids or [])
        stages = _stages(stage_ms)
        if latency_ms is None and len(stages) == len(_STAGES):
            latency_ms = sum(stages.values())  # spoken_end -> pushed
        src = check.sources[0] if check.sources else None
        row = {
            "call_id": call_id, "statement_id": check.id, "ts": now, "source": c.source,
            "lang": c.lang, "noise": c.noise, "speaker": check.speaker, "type": check.type,
            "product_id": check.details.get("product_id"),
            "text": check.text if c.source in PUBLIC_SOURCES else None,
            "result": check.result, "confidence": check.confidence,
            "seriousness": check.seriousness, "action": action, "note_color": note_color,
            "fixed": action == "fixed", "latency_ms": latency_ms,
            "stage_ms": json.dumps(stages) if stages else None,
            "source_record": f"{src.from_}/{src.record}" if src else None,
            "fixed_ids": json.dumps(list(fixed_ids)) if action == "fixed" and fixed_ids else None,
            "note_created_at": now if action == "note" else None,
            "fixed_at": now if action == "fixed" else None,
        }
        self._insert("statements", [row])

    def log_alert(self, call_id: str, note_id: str) -> None:
        self._get(call_id).alerts += 1

    def finish_call(self, call_id: str, ended_by: str, duration_s: float) -> CallRecord:
        done = self._records.get(call_id)
        if done is not None:  # idempotent
            return done[0]
        c = self._get(call_id)
        rec = CallRecord(
            call_id=call_id, ts=c.ts, source=c.source, lang=c.lang, noise=c.noise,
            duration_s=duration_s, checked=c.checked, notes=c.notes,
            fixed=len(c.fixed_note_ids), alerts=c.alerts, ended_by=ended_by)
        self._insert("calls", [{k: getattr(rec, k) for k in CALL_KEYS}])
        written = self._write_doc(c, "ended", rec)
        self._records[call_id] = (rec, written)
        while len(self._records) > MAX_RECORDS:
            self._records.popitem(last=False)
        del self._calls[call_id]  # writes are queued with copies; free the transcript
        return rec

    async def wait_for_call(self, call_id: str) -> None:
        """Wait for this call's final Firestore snapshot and leave BigQuery independent."""
        entry = self._records.get(call_id)
        written = entry[1] if entry is not None else None
        if written is None or not await asyncio.shield(asyncio.wrap_future(written)):
            raise RuntimeError("Final call snapshot unavailable")

    def flush(self, timeout: float = 10.0) -> None:
        """Wait for queued background writes (shutdown and tests)."""
        wait(list(self._futures), timeout=timeout)

    # ------------------------------------------------------------------ internals
    def _get(self, call_id: str) -> _Call:
        c = self._calls.get(call_id)
        if c is None:
            c = self._calls[call_id] = _Call(call_id, _now())
        return c

    def _forget(self, fut: Future) -> None:
        try:
            self._futures.remove(fut)
        except ValueError:
            pass

    def _write_doc(self, c: _Call, status: str, rec: CallRecord | None = None) -> Future | None:
        doc: dict[str, Any] = {
            "call_id": c.call_id, "ts": c.ts, "source": c.source, "lang": c.lang,
            "noise": c.noise, "status": status, "transcript": list(c.turns),
            "checked": c.checked, "notes": c.notes, "fixed": len(c.fixed_note_ids),
            "alerts": c.alerts,
        }
        if rec is not None:
            doc["duration_s"] = rec.duration_s
            doc["ended_by"] = rec.ended_by
        return self._submit(self._fs_pool, "firestore write", self.store.put, "calls", c.call_id, doc)

    def _insert(self, table: str, rows: list[dict]) -> None:
        self._submit(self._bq_pool, f"bigquery insert into {table}", self.bq_insert, table, rows)

    def _submit(self, pool: ThreadPoolExecutor, what: str, fn: Callable, *args) -> Future | None:
        def run():
            try:
                fn(*args)
                return True
            except Exception:
                log.exception("%s failed", what)
                return False

        try:
            fut = pool.submit(run)
            self._futures.append(fut)
            fut.add_done_callback(self._forget)
            return fut
        except RuntimeError:  # pool shut down
            log.warning("%s dropped: logger closed", what)
            return None


def make_bq_insert(project: str, dataset: str) -> Callable[[str, list[dict]], None]:
    client = None

    def insert(table: str, rows: list[dict]) -> None:
        nonlocal client
        if client is None:
            from google.cloud import bigquery

            client = bigquery.Client(project=project)
        errors = client.insert_rows_json(f"{project}.{dataset}.{table}", rows)
        if errors:
            raise RuntimeError(f"bigquery insert into {table} failed: {errors}")

    return insert
