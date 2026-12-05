"""Run the written rep-reply cases (tests/cases/answers.yaml) through a real document call, in
process: the real spotter, checker and decider on a CallSession, a scripted customer that asks one
question (after the earlier turns a case may give in `history`), and the rep's reply fed in as if
transcribed. Needs credentials (export .env first).

    python scripts/run_cases.py [--doc tervelune-laptops] [--ids a,b] [--repeat 3]
                                [--jobs 3] [--model-concurrency 4] [-v]

While fixing something, run one pass of the cases the fix touches:

    python scripts/run_cases.py --ids laptop_vague_price,bank_off_topic

Before calling it done (the gate: no case may flip), run everything three times:

    python scripts/run_cases.py --repeat 3

Cases run --jobs at a time (default 3); live model calls (spotter, checker, embeddings) are
bounded to --model-concurrency at once (default 4) across all cases, and a call that hits the
quota (429 / RESOURCE_EXHAUSTED) is retried with exponential backoff and jitter. A run whose
spotter, checker, embedder or profiler calls did not go through that bound fails loudly. Note that
the checker's own time limit (check_timeout_s, 7 s) includes time a check spends waiting for a
model-call slot or backing off after a 429: under heavy contention a check can time out first,
and the case is then run again. Each sample PDF is ingested once per run and its in-memory
knowledge base shared by every case on it.

-v shows, for every case, what the spotter made of each rep turn, the checker's verdict and the
decider's action. An error in the call's own pipeline (for example the decider raising) fails the
case it happened in and is shown, since it would otherwise look like a quiet reply. A model call
that gave no answer (quota, timeout) makes the case run again; if it still has one after the last
attempt the case fails and says whether quota was the cause. A case run that raises (an ingest
that failed, a crashed session) is a FAIL ("runner error"), and the other runs go on.

Prints one PASS or FAIL line per case run (with its seconds), then per case the passes across
repeats ("3/3"; FLAKY if some but not all passed) and the total wall time. Exits non-zero if any
case failed or was flaky."""
import argparse
import asyncio
import contextvars
import itertools
import json
import logging
import random
import re
import sys
import time
import traceback
from collections import defaultdict
from contextlib import asynccontextmanager
from dataclasses import dataclass, field
from pathlib import Path
from types import SimpleNamespace

import yaml

ROOT = Path(__file__).resolve().parent.parent
CASES = ROOT / "tests" / "cases" / "answers.yaml"
SAMPLES = ROOT / "data" / "samples"
PROFILES = ROOT / "tests" / "cases" / "profiles"  # the pinned profile of each sample, <pdf name>.json
STAGE_TIMEOUT_S = 90.0
RETRIES = 2  # a case whose model call failed (quota, timeout) is run again, and says so
CASE_BACKOFF_S = 5.0  # before running a case again after a quota error: 5 s, 10 s, ... plus jitter
MODEL_RETRIES = 4  # a single model call that hit the quota is tried again this many times
MODEL_BACKOFF_S = 1.0  # 1 s, 2 s, 4 s, 8 s (capped), plus jitter
MODEL_BACKOFF_CAP_S = 8.0
# log lines that mean a model call gave no answer at all, so the case proved nothing either way
# (a check that used up both attempts is caught in Tracker.checker by its fallback verdict)
NO_ANSWER = ("spotter failed", "checker timed out")
SETTLE_S = 0.3  # let the send loop write the last events


def load_cases(path: Path = CASES) -> list[dict]:
    return yaml.safe_load(Path(path).read_text(encoding="utf-8"))


def _squash(s: str) -> str:
    return re.sub(r"[\s,]+", "", str(s or "")).lower()


def judge(case: dict, first: list[dict], later: list[dict]) -> tuple[bool, str]:
    """Did the events after rep_reply (`first`) and after the green_after reply (`later`) give
    what the case expects? Returns (ok, short description of what happened)."""
    notes = [e["note"] for e in first if e.get("type") == "note"]
    colors = [n["color"] for n in notes]
    got = ",".join(colors) or "quiet"
    expect = case["expect"]
    if isinstance(expect, dict):
        fixed = {e["note_id"] for e in later if e.get("type") == "note_update" and e.get("status") == "fixed"}
        ids = {n["id"] for n in notes if n["color"] == "red"}  # the case means red, then green
        ok = bool(ids) and bool(ids & fixed)
        return ok, f"{got} then {'green' if ids & fixed else 'not fixed'}"
    if expect == "quiet":
        return not notes, got
    if expect == "red":  # red_notes: this many red notes at least (one claim each, none deduped away)
        return colors.count("red") >= case.get("red_notes", 1), got
    # yellow: at least one yellow, never red, and the real answer in it when the case names one
    ok = "yellow" in colors and "red" not in colors
    wants = case.get("say_this_has")
    if ok and wants:
        said = " ".join(_squash(n["check"].get("say_this")) for n in notes if n["color"] == "yellow")
        if not any(_squash(w) in said for w in wants):
            return False, f"{got} without the real answer"
    return ok, got


# ---------------------------------------------------------------------------- live harness
def history_turns(case: dict) -> list[tuple[str, str]]:
    """The earlier turns of a case as (side, text), oldest first: customer and rep alternate,
    starting with the customer and ending with the rep, so the case's question comes next."""
    return [next(iter(t.items())) for t in case.get("history") or []]


class ScriptedCustomer:
    """Stands in for the AI customer: says its first line as a closed turn, then listens; the
    runner makes it say each later line with say()."""

    def __init__(self, question: str, cb: dict):
        self.question, self.cb = question, cb
        self._stop = asyncio.Event()

    def say(self, text: str) -> None:
        self.cb["text"](text)
        self.cb["turn_done"]()

    async def run(self) -> None:
        self.cb["event"]({"type": "customer", "state": "ready"})
        self.say(self.question)
        await self._stop.wait()

    async def send(self, pcm: bytes) -> None:
        pass

    async def send_text(self, text: str) -> None:
        pass

    async def close(self) -> None:
        self._stop.set()


class _SilentLive:
    """A rep transcriber session that never hears anything: the rep's words are fed in directly."""

    def __init__(self):
        self._closed = asyncio.Event()

    async def send_realtime_input(self, **_):
        pass

    async def receive(self):
        await self._closed.wait()
        raise ConnectionError("closed")
        yield  # pragma: no cover - makes this an async generator

    async def close(self):
        self._closed.set()


def _silent_connect(_side):
    @asynccontextmanager
    async def connect(*, model, config):
        s = _SilentLive()
        try:
            yield s
        finally:
            await s.close()
    return connect


@dataclass
class CaseLog:
    """What one attempt at one case logged: model calls that gave no answer, errors in the call's
    own pipeline, and quota errors. Each attempt sets its own in CASE_LOG; every task the call
    spawns inherits that context, so a record lands in the case it came from even when several
    cases run at once."""
    no_answer: list[str] = field(default_factory=list)
    errors: list[str] = field(default_factory=list)
    quota_hits: int = 0  # 429s seen (each was retried with backoff, or gave up)
    quota_lines: list[str] = field(default_factory=list)  # calls that still hit the quota after every retry


CASE_LOG: contextvars.ContextVar[CaseLog | None] = contextvars.ContextVar("case_log", default=None)
UNATTRIBUTED = CaseLog()  # records from outside any case (none expected); printed and fail the run


def case_log() -> CaseLog:
    return CASE_LOG.get() or UNATTRIBUTED


class _NoAnswerLog(logging.Handler):
    """Model calls that gave no answer (quota, timeout), for the case they came from."""

    def __init__(self):
        super().__init__(logging.WARNING)

    def emit(self, record):
        msg = record.getMessage()
        if any(m in msg for m in NO_ANSWER):
            case_log().no_answer.append(f"    model: {msg[:160]}")


class _PipelineErrors(logging.Handler):
    """Errors the call logs about its own pipeline (a turn, check or decision that raised), for the
    case they came from. Such a reply gets no note, which would look like quiet, so the case fails
    and the error is shown."""

    def __init__(self):
        super().__init__(logging.ERROR)

    def emit(self, record):
        msg = record.getMessage()
        if record.exc_info and record.exc_info[1] is not None:
            msg += f": {record.exc_info[1]!r}"
        case_log().errors.append(f"    error: {msg[:200]}")


NO_ANSWER_LOG = _NoAnswerLog()
PIPELINE_ERRORS = _PipelineErrors()
_LOGGERS = {"agents.checker": (NO_ANSWER_LOG, logging.WARNING),  # calls that gave no answer: NO_ANSWER
            "backend.spotter": (NO_ANSWER_LOG, logging.WARNING),
            "backend.call": (PIPELINE_ERRORS, logging.ERROR)}  # a turn, check or decision that raised
_saved: dict[str, tuple[int, bool]] = {}


def install_log_handlers() -> None:
    for name, (handler, level) in _LOGGERS.items():
        lg = logging.getLogger(name)
        _saved[name] = (lg.level, lg.propagate)
        lg.setLevel(level)
        lg.addHandler(handler)
        lg.propagate = False


def uninstall_log_handlers() -> None:
    for name, (handler, _) in _LOGGERS.items():
        lg = logging.getLogger(name)
        lg.removeHandler(handler)
        if name in _saved:
            lg.level, lg.propagate = _saved.pop(name)


# ---------------------------------------------------------------------------- model calls
def is_quota_error(e: BaseException) -> bool:
    """A 429 from the model API. google.genai's APIError carries the HTTP code, and then the code
    alone decides; only an error without one is judged by the quota wordings of its message."""
    code = getattr(e, "code", None)
    if isinstance(code, int):
        return code == 429
    text = str(e)
    return "RESOURCE_EXHAUSTED" in text or "Quota exceeded" in text


def _backoff(base: float, attempt: int, cap: float) -> float:
    """Exponential, capped, with up to 50% jitter so parallel cases do not retry in step."""
    return min(cap, base * 2 ** attempt) * (1 + 0.5 * random.random())


class ModelGate:
    """Every live model call of the run goes through here: at most `limit` at once (so --jobs
    cases together stay under the Vertex rate limit), and a 429 is retried with exponential
    backoff and jitter, `retries` times, without holding a slot while it waits. Any other error,
    and a 429 that outlasts the retries, is raised to the product code as before."""

    def __init__(self, limit: int = 4, retries: int = MODEL_RETRIES, base_s: float = MODEL_BACKOFF_S,
                 cap_s: float = MODEL_BACKOFF_CAP_S, sleep=asyncio.sleep):
        self._slots = asyncio.Semaphore(max(1, limit))
        self.retries, self.base_s, self.cap_s, self.sleep = retries, base_s, cap_s, sleep
        self.used: dict[str, int] = {}  # calls per caller (spotter, checker, ...): see check_gate_used

    async def call(self, fn, *args, **kwargs):
        for attempt in itertools.count():
            async with self._slots:
                try:
                    return await fn(*args, **kwargs)
                except Exception as e:
                    if not is_quota_error(e):
                        raise
                    log = case_log()
                    log.quota_hits += 1
                    if attempt >= self.retries:
                        log.quota_lines.append(f"    model: quota error after {self.retries} retries: {str(e)[:120]}")
                        raise
            await self.sleep(_backoff(self.base_s, attempt, self.cap_s))


class GatedModels:
    """A genai `client.aio.models` whose generate_content and embed_content go through the gate,
    counted under `label` in gate.used."""

    def __init__(self, models, gate: ModelGate, label: str = "model"):
        self._models, self._gate, self.label = models, gate, label

    def _count(self) -> None:
        self._gate.used[self.label] = self._gate.used.get(self.label, 0) + 1

    async def generate_content(self, **kwargs):
        self._count()
        return await self._gate.call(self._models.generate_content, **kwargs)

    async def embed_content(self, **kwargs):
        self._count()
        return await self._gate.call(self._models.embed_content, **kwargs)

    def __getattr__(self, name):
        return getattr(self._models, name)


class GatedClient:
    """A genai client for the spotter (it only calls client.aio.models), gated."""

    def __init__(self, client, gate: ModelGate):
        self._client = client  # keep it: a collected Client closes its HTTP session
        self.aio = SimpleNamespace(models=GatedModels(client.aio.models, gate, "spotter"))

    def __getattr__(self, name):
        return getattr(self._client, name)


def gate_checker(checker, gate: ModelGate):
    """Route the checker's own model handles (fast and slow) through the gate."""
    inner = checker._get_models
    gated: dict[str, GatedModels] = {}

    def get_models(kind: str):
        if kind not in gated:
            gated[kind] = GatedModels(inner(kind), gate, "checker")
        return gated[kind]
    checker._get_models = get_models
    return checker


def engage_gate(gate: ModelGate, *, client, embedder, profiler, checker):
    """Put every live model handle of the run behind the gate, and fail loudly if one is not where
    the runner expects it (the bound would otherwise silently not apply). Returns the spotter's
    gated client."""
    for name, obj in (("embedder", embedder), ("profiler", profiler)):
        if not hasattr(obj, "_models"):
            raise RuntimeError(f"cannot gate the {name}: it has no _models handle")
        obj._models = GatedModels(obj._models, gate, name)
    if not callable(getattr(checker, "_get_models", None)):
        raise RuntimeError("cannot gate the checker: it has no _get_models")
    gate_checker(checker, gate)
    if not hasattr(getattr(client, "aio", None), "models"):
        raise RuntimeError("cannot gate the spotter: its client has no aio.models")
    return GatedClient(client, gate)


def check_gate_used(env: dict) -> list[str]:
    """Callers that made no call through the gate although the run needed them: every run ingests
    (embedder, and the profiler unless profiles are pinned) and spots; the checker is expected once
    a check ran. Any name returned means those calls bypassed the bound."""
    profiler = [] if env.get("profile_mode", "pinned") == "pinned" else ["profiler"]
    want = ["spotter", "embedder", *profiler] + (["checker"] if env.get("checks") else [])
    return [w for w in want if not env["gate"].used.get(w)]


_INGESTING = contextvars.ContextVar("run_cases_ingesting", default=None)  # the sample being ingested


class ProfileSource:
    """The profiler the run's KBService uses. "pinned" (the default) gives the checked-in profile
    of the sample being ingested and asks no model: a profile written live at temperature 0.4 goes
    into the spotter's and checker's prompts, so one run could pass and the next fail on the same
    code (Dec 2026). "fresh" asks the live profiler as a real upload does; "save" does that and
    writes the result as the new pinned profile."""

    def __init__(self, live, mode: str = "pinned", directory: Path = PROFILES):
        if mode not in ("pinned", "fresh", "save"):
            raise ValueError(f"unknown profile mode {mode!r}")
        self.live, self.mode, self.directory = live, mode, directory

    def path(self, doc: str) -> Path:
        return self.directory / f"{doc}.json"

    async def profile(self, pages: list[str]) -> dict:
        doc = _INGESTING.get()
        if doc is None:
            raise RuntimeError("a profile was asked for outside KBCache.get")
        if self.mode == "pinned":
            path = self.path(doc)
            if not path.exists():
                raise RuntimeError(f"no pinned profile for {doc} ({path}); write one with --save-profiles")
            return json.loads(path.read_text(encoding="utf-8"))
        raw = await self.live.profile(pages)
        if self.mode == "save":
            self.directory.mkdir(parents=True, exist_ok=True)
            self.path(doc).write_text(json.dumps(raw, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
        return raw


class KBCache:
    """The sample documents' knowledge bases, each ingested (and embedded) once per run, on first
    use, behind a lock per document so cases that start together wait for the one ingest."""

    def __init__(self, svc, read=lambda doc: (SAMPLES / f"{doc}.pdf").read_bytes()):
        self.svc, self.read = svc, read
        self._kbs: dict[str, object] = {}
        self._locks: defaultdict[str, asyncio.Lock] = defaultdict(asyncio.Lock)

    async def get(self, doc: str):
        async with self._locks[doc]:
            if doc not in self._kbs:
                token = _INGESTING.set(doc)  # tells ProfileSource which sample this is
                try:
                    out = await self.svc.ingest_sample(f"sample-{doc}", self.read(doc))
                finally:
                    _INGESTING.reset(token)
                self._kbs[doc] = await self.svc.load(out["kb_id"])
            return self._kbs[doc]


class Tracker:
    """Wraps the spotter and checker of one call so the runner knows when a reply is settled, and
    keeps what they produced for the report line."""

    def __init__(self):
        self.spotted = 0
        self.checks = 0
        self.busy = 0  # spots running plus checks not finished yet
        self.rows: list[str] = []

    def spotter(self, inner):
        tracker = self

        class Spot:
            async def spot(self, turn, history, customer_id):
                tracker.busy += 1
                try:
                    res = await inner.spot(turn, history, customer_id)
                    tracker.busy += len(res.statements)  # each check ends one; counted before they start
                    if turn.side == "rep":
                        tracker.rows.append(f"  rep: {turn.text}")
                        for s in res.statements:
                            tracker.rows.append(f"    spot {s.type} {s.text!r} {s.details}")
                        if not res.statements:
                            tracker.rows.append(f"    spot (no statement){' needs_more_context' if res.needs_more_context else ''}")
                    return res
                finally:
                    tracker.spotted += turn.side == "rep"
                    tracker.busy -= 1
        return Spot()

    def checker(self, inner):
        tracker = self

        class Check:
            embedder = inner.embedder
            tools = inner.tools

            async def check(self, stmt, ctx):
                tracker.checks += 1
                try:
                    r = await inner.check(stmt, ctx)
                    if r.result == "CANT_TELL" and r.confidence == 0.0 and not r.sources and r.say_this is None:
                        # agents.checker.agent._cant_tell: no verdict at all
                        case_log().no_answer.append("    model: the checker gave no verdict (both attempts failed)")
                    tracker.rows.append(f"    check {r.result} {r.seriousness} conf={r.confidence} "
                                        f"say={r.say_this!r} right={r.right_fact!r}")
                    for src in r.sources:
                        tracker.rows.append(f"      quote {src.record}: {src.value[:120]!r}")
                    return r
                finally:
                    tracker.busy -= 1
        return Check()


async def _until(cond, what: str) -> None:
    async with asyncio.timeout(STAGE_TIMEOUT_S):
        while not cond():
            await asyncio.sleep(0.05)


_session_no = itertools.count(1)


async def run_case(case: dict, env: dict) -> tuple[bool, str, list[str]]:
    """One run of one case. Pipeline errors and model calls with no answer are collected in the
    CaseLog that attempt_case set, and judged there."""
    from backend.call import CallDeps, CallSession
    from backend.decide import Decider
    from config.pack import load_pack

    settings, kb, svc = env["settings"], await env["kbs"].get(case["doc"]), env["svc"]
    tracker = Tracker()
    earlier = history_turns(case)
    lines = [t for side, t in earlier if side == "customer"] + [case["customer_question"]]
    customers: list[ScriptedCustomer] = []

    def make_customer(kb_, lang, cb):
        customers.append(ScriptedCustomer(lines[0], cb))
        return customers[-1]
    events: list[dict] = []

    async def send_json(ev):
        events.append(ev)

    async def send_bytes(_b):
        pass

    deps = CallDeps(
        spotter=lambda: None,
        spotter_for=lambda pack, hint: tracker.spotter(env["make_spotter"](pack, hint)),
        checker=tracker.checker(env["checker"]),
        decider_factory=lambda clock: Decider(load_pack(settings.pack), settings, clock),
        live_factory=_silent_connect,
        customer_factory=make_customer,
        kb=svc, settings=settings)
    session = CallSession(f"case-{case['id']}-{next(_session_no)}", {"type": "start", "mode": "kb", "lang": case["lang"]},
                          send_json, send_bytes, deps, kb=kb)
    runner = asyncio.create_task(session.run())
    try:
        def heard(text: str):
            return lambda: bool(session.history) and session.history[-1].side == "customer" \
                and session.history[-1].text == text

        await _until(heard(lines[0]), "the customer's question")

        async def reply(text: str) -> list[dict]:
            start, want = len(events), tracker.spotted + 1
            session._on_text("rep", text)
            session._on_turn_complete("rep")
            await _until(lambda: tracker.spotted >= want and tracker.busy == 0
                         and session._turns.empty() and session._outbox.empty(), "the reply's checks")
            await asyncio.sleep(SETTLE_S)
            return events[start:]

        asked = 1
        for side, text in earlier[1:]:  # the first earlier line is the customer's opening, said already
            if side == "rep":
                await reply(text)  # checked like any reply, but only the case's own reply is judged
            else:
                customers[0].say(text)
                await _until(heard(text), "an earlier customer turn")
                asked += 1
        if asked < len(lines):
            customers[0].say(lines[asked])
            await _until(heard(lines[asked]), "the customer's question")

        first = await reply(case["rep_reply"])
        later = await reply(case["expect"]["green_after"]) if isinstance(case["expect"], dict) else []
        ok, got = judge(case, first, later)
        for row in session._decider.log_rows:
            tracker.rows.append(f"    decide {row['check_id']} {row['result']} -> {row['action']}"
                                + (f" {row['note_color']}" if row["note_color"] else ""))
        return ok, got, tracker.rows
    except TimeoutError:
        return False, "timed out", tracker.rows
    finally:
        env["checks"] = env.get("checks", 0) + tracker.checks
        await session.end("user")
        await asyncio.gather(runner, return_exceptions=True)


async def attempt_case(case: dict, env: dict, run=None, sleep=asyncio.sleep):
    """Run a case, again (up to RETRIES more times) while a model call in it gave no answer, since
    such a run proved nothing either way; after a quota error it waits first, with backoff and
    jitter. Each attempt has its own CaseLog, so another case running meanwhile cannot fail this
    one. Returns (case, (ok, got, rows))."""
    run = run or run_case
    notes: list[str] = []
    for attempt in range(RETRIES + 1):
        log = CaseLog()
        token = CASE_LOG.set(log)
        try:
            ok, got, rows = await run(case, env)
        finally:
            CASE_LOG.reset(token)
        if log.errors:
            ok, got = False, got + f" (pipeline errors: {len(log.errors)})"
        failed = len(log.no_answer)
        quota = f", quota errors: {log.quota_hits}" if log.quota_hits else ""
        # a pass with a failed call proves nothing either (a timed-out check is quiet)
        if not failed or attempt == RETRIES:
            if failed:
                ok, got = False, got + f" (model calls failed: {failed}{quota})"
            return case, (ok, got, notes + rows + log.errors + log.no_answer + log.quota_lines)
        cause = "quota" if log.quota_hits else "quota or timeout"
        notes.append(f"  retried: {failed} model call(s) gave no answer ({cause}{quota}); got {got}")
        notes.extend(log.errors + log.no_answer + log.quota_lines)
        if log.quota_hits:
            await sleep(_backoff(CASE_BACKOFF_S, attempt, 4 * CASE_BACKOFF_S))


def summarize(results: dict[str, list[tuple[bool, float]]], repeat: int,
              wall_s: float) -> tuple[list[str], int]:
    """Per case: passes across the repeats ("3/3"), FLAKY if some but not all passed, FAIL if
    none did, and the mean seconds of a run. Returns (lines, exit code): 0 only when every case
    passed every time."""
    width = max((len(i) for i in results), default=0)
    lines = [f"--- per case over {repeat} run(s): passes, mean seconds"]
    flaky, failed = [], []
    for cid, runs in results.items():
        k = sum(ok for ok, _ in runs)
        mean = sum(s for _, s in runs) / len(runs) if runs else 0.0
        word = "PASS" if k == repeat else "FLAKY" if k else "FAIL"
        (flaky if word == "FLAKY" else failed if word == "FAIL" else []).append(cid)
        lines.append(f"{word:<5} {k}/{repeat}  {cid:<{width}}  {mean:.1f}s")
    steady = len(results) - len(flaky) - len(failed)
    lines.append(f"--- {steady}/{len(results)} cases passed every run"
                 f"; flaky: {', '.join(flaky) or 'none'}; failed: {', '.join(failed) or 'none'}")
    lines.append(f"--- wall time {wall_s:.1f}s")
    return lines, 1 if flaky or failed else 0


async def build_env(model_concurrency: int = 4, profile_mode: str = "pinned") -> dict:
    from agents.checker.agent import Checker, warm_up
    from agents.checker.store import MemoryStore
    from backend.kb import GenaiEmbedder, GenaiProfiler, KBService
    from backend.live_session import make_genai_client
    from backend.spotter import Spotter
    from config.pack import load_pack
    from config.settings import settings

    warm_up(settings)
    gate = ModelGate(limit=model_concurrency)
    embedder = GenaiEmbedder(make_genai_client(settings, location=settings.embed_location), settings)
    profiler = GenaiProfiler(make_genai_client(settings, location=settings.check_location), settings)
    checker = Checker([], load_pack(settings.pack), settings, embedder=embedder)
    client = engage_gate(gate, client=make_genai_client(settings), embedder=embedder,
                         profiler=profiler, checker=checker)
    svc = KBService(MemoryStore(), embedder, ProfileSource(profiler, profile_mode), settings,
                    load_pack("document"))
    return {"settings": settings, "svc": svc, "kbs": KBCache(svc), "gate": gate, "checker": checker,
            "profile_mode": profile_mode,
            "checks": 0,
            "make_spotter": lambda pack, hint: Spotter(client, pack, settings, catalog_hint=hint)}


def parse_args(argv: list[str]) -> argparse.Namespace:
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("--doc", help="only cases on this sample (a PDF name in data/samples)")
    ap.add_argument("--ids", help="only these case ids, comma separated")
    ap.add_argument("--repeat", type=int, default=1, help="run every selected case this many times")
    ap.add_argument("--jobs", type=int, default=3, help="cases run at once")
    ap.add_argument("--model-concurrency", type=int, default=4,
                    help="live model calls at once, across all cases")
    ap.add_argument("--fresh-profile", action="store_true",
                    help="write each sample's profile live (as a real upload does) instead of using the "
                         "pinned one in tests/cases/profiles; results can then vary from run to run")
    ap.add_argument("--save-profiles", action="store_true",
                    help="like --fresh-profile, and save the new profiles as the pinned ones")
    ap.add_argument("-v", "--verbose", action="store_true", help="show spotter and checker output for every case")
    return ap.parse_args(argv)


async def main(argv: list[str]) -> int:
    args = parse_args(argv)
    logging.basicConfig(level=logging.CRITICAL)
    install_log_handlers()

    cases = load_cases()
    if args.doc:
        cases = [c for c in cases if c["doc"] == args.doc.removesuffix(".pdf")]
    if args.ids:
        wanted = {i.strip() for i in args.ids.split(",")}
        cases = [c for c in cases if c["id"] in wanted]
    if not cases:
        print("no cases selected")
        return 2
    repeat, jobs = max(1, args.repeat), max(1, args.jobs)
    print(f"=== {len(cases)} case(s) x {repeat} run(s), {jobs} at a time, "
          f"{args.model_concurrency} model calls at a time, "
          f"{'live' if args.fresh_profile or args.save_profiles else 'pinned'} profiles", flush=True)
    started = time.monotonic()
    mode = "save" if args.save_profiles else "fresh" if args.fresh_profile else "pinned"
    env = await build_env(args.model_concurrency, mode)
    slots = asyncio.Semaphore(jobs)
    results: dict[str, list[tuple[bool, float]]] = {c["id"]: [] for c in cases}

    async def one(case: dict, n: int) -> None:
        async with slots:
            t0 = time.monotonic()
            try:
                _, (ok, got, rows) = await attempt_case(case, env)
            except Exception as e:  # an ingest that failed, a crashed session: a FAIL, the run goes on
                got = f"runner error: {type(e).__name__}: {str(e)[:160]}"
                ok, got = False, got + (" (quota)" if is_quota_error(e) else "")
                rows = ["    " + line for line in traceback.format_exc().splitlines()[-8:]]
            secs = time.monotonic() - t0
        results[case["id"]].append((ok, secs))
        expect = case["expect"] if isinstance(case["expect"], str) else "green_after"
        run = f" [run {n}]" if repeat > 1 else ""
        print(f"{'PASS' if ok else 'FAIL'} {case['id']}{run}: expected {expect}, got {got} ({secs:.1f}s)")
        if (args.verbose or not ok) and rows:
            print("\n".join(rows))
        sys.stdout.flush()

    # every run of every case in one pool, first runs first
    await asyncio.gather(*(one(c, n) for n in range(1, repeat + 1) for c in cases))
    lines, code = summarize(results, repeat, time.monotonic() - started)
    print("\n".join(lines))
    bypassed = check_gate_used(env)
    if bypassed:  # those calls ran without the concurrency bound and quota backoff
        print(f"--- model calls that did not go through the gate: {', '.join(bypassed)}")
        code = code or 1
    stray = UNATTRIBUTED.errors + UNATTRIBUTED.no_answer + UNATTRIBUTED.quota_lines
    if stray:  # logged outside any case: cannot be pinned on one, so the run does not count
        print("--- logged outside any case:\n" + "\n".join(stray))
        code = code or 1
    return code


if __name__ == "__main__":
    sys.path.insert(0, str(ROOT))
    sys.exit(asyncio.run(main(sys.argv[1:])))
