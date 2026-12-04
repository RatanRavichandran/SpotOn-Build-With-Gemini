"""Call and statement logging: Firestore `calls/{id}` (full record + transcript) and BigQuery.

BigQuery rows go through an injected `bq_insert(table, rows)`; Firestore writes go through the
DataStore. Both run on background threads and never raise into the call. Privacy: for talk/live
calls (a judge's own speech) the BigQuery `text` column is always NULL; the transcript lives only
in Firestore.
"""
import json
import logging
from collections.abc import Callable
from concurrent.futures import Future, ThreadPoolExecutor, wait
from dataclasses import dataclass, field
from datetime import UTC, datetime
from typing import Any

from pydantic import BaseModel

from agents.checker.store import DataStore
from backend.models import CheckResult, Turn
from scripts.bq_schema import CALLS_COLUMNS, STATEMENTS_COLUMNS

log = logging.getLogger(__name__)

PRIVATE_SOURCES = frozenset({"talk", "live"})
STATEMENT_KEYS = [c[0] for c in STATEMENTS_COLUMNS]
CALL_KEYS = [c[0] for c in CALLS_COLUMNS]
# adjacent pipeline timestamps -> stage names (epoch seconds from CallSession)
_STAGES = (("turn_closed", "spotted", "spot"), ("spotted", "checked", "check"),
           ("checked", "pushed", "push"))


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
    record: CallRecord | None = None


def _now() -> str:
    return datetime.now(UTC).isoformat()


def _stage_ms(timings: dict | None) -> str | None:
    """JSON of per-stage durations in ms; keys that are not known pipeline stamps pass through."""
    if not timings:
        return None
    out: dict[str, Any] = {}
    for a, b, name in _STAGES:
        if a in timings and b in timings:
            out[name] = round((timings[b] - timings[a]) * 1000)
    if not out:
        out = dict(timings)
    return json.dumps(out)


class CallLogger:
    def __init__(self, store: DataStore, bq_insert: Callable[[str, list[dict]], None]):
        self.store = store
        self.bq_insert = bq_insert
        self._calls: dict[str, _Call] = {}
        # one worker each keeps writes ordered; a hung BigQuery never delays Firestore
        self._bq_pool = ThreadPoolExecutor(max_workers=1, thread_name_prefix="bq-log")
        self._fs_pool = ThreadPoolExecutor(max_workers=1, thread_name_prefix="fs-log")
        self._futures: list[Future] = []

    # ------------------------------------------------------------------ public API
    def start_call(self, call_id: str, start_msg: dict) -> None:
        c = self._get(call_id)
        c.source = start_msg.get("source")
        c.lang = start_msg.get("lang")
        c.noise = start_msg.get("noise")
        self._write_doc(c, "live")

    def log_turn(self, call_id: str, turn: Turn) -> None:
        self._get(call_id).turns.append(turn.model_dump())

    def log_check(self, call_id: str, check: CheckResult, action: str,
                  latency_ms: int | None, note_color: str | None,
                  stage_ms: dict | None = None) -> None:
        c = self._get(call_id)
        c.checked += 1
        c.notes += action == "note"
        c.fixed += action == "fixed"
        src = check.sources[0] if check.sources else None
        row = {
            "call_id": call_id, "ts": _now(), "source": c.source, "lang": c.lang,
            "noise": c.noise, "speaker": check.speaker, "type": check.type,
            "product_id": check.details.get("product_id"),
            "text": None if c.source in PRIVATE_SOURCES else check.text,
            "result": check.result, "confidence": check.confidence,
            "seriousness": check.seriousness, "action": action, "note_color": note_color,
            "fixed": action == "fixed", "latency_ms": latency_ms,
            "stage_ms": _stage_ms(stage_ms),
            "source_record": f"{src.from_}/{src.record}" if src else None,
        }
        self._insert("statements", [row])

    def log_alert(self, call_id: str, note_id: str) -> None:
        self._get(call_id).alerts += 1

    def finish_call(self, call_id: str, ended_by: str, duration_s: float) -> CallRecord:
        c = self._get(call_id)
        if c.record is not None:  # idempotent
            return c.record
        c.record = CallRecord(
            call_id=call_id, ts=c.ts, source=c.source, lang=c.lang, noise=c.noise,
            duration_s=duration_s, checked=c.checked, notes=c.notes, fixed=c.fixed,
            alerts=c.alerts, ended_by=ended_by)
        self._insert("calls", [{k: getattr(c.record, k) for k in CALL_KEYS}])
        self._write_doc(c, "ended")
        return c.record

    def flush(self, timeout: float = 10.0) -> None:
        """Wait for queued background writes (shutdown and tests)."""
        wait(list(self._futures), timeout=timeout)
        self._futures = [f for f in self._futures if not f.done()]

    # ------------------------------------------------------------------ internals
    def _get(self, call_id: str) -> _Call:
        c = self._calls.get(call_id)
        if c is None:
            c = self._calls[call_id] = _Call(call_id, _now())
        return c

    def _write_doc(self, c: _Call, status: str) -> None:
        doc: dict[str, Any] = {
            "call_id": c.call_id, "ts": c.ts, "source": c.source, "lang": c.lang,
            "noise": c.noise, "status": status, "transcript": list(c.turns),
            "checked": c.checked, "notes": c.notes, "fixed": c.fixed, "alerts": c.alerts,
        }
        if c.record is not None:
            doc["duration_s"] = c.record.duration_s
            doc["ended_by"] = c.record.ended_by
        self._submit(self._fs_pool, "firestore write", self.store.put, "calls", c.call_id, doc)

    def _insert(self, table: str, rows: list[dict]) -> None:
        self._submit(self._bq_pool, f"bigquery insert into {table}", self.bq_insert, table, rows)

    def _submit(self, pool: ThreadPoolExecutor, what: str, fn: Callable, *args) -> None:
        def run():
            try:
                fn(*args)
            except Exception:
                log.exception("%s failed", what)

        try:
            self._futures.append(pool.submit(run))
        except RuntimeError:  # pool shut down
            log.warning("%s dropped: logger closed", what)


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
