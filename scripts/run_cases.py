"""Run the written rep-reply cases (tests/cases/answers.yaml) through a real document call, in
process: the real spotter, checker and decider on a CallSession, a scripted customer that asks one
question (after the earlier turns a case may give in `history`), and the rep's reply fed in as if
transcribed. Needs credentials (export .env first).

    python scripts/run_cases.py [--doc tervelune-laptops] [--ids a,b] [--repeat 3] [-v]

-v shows, for every case, what the spotter made of each rep turn, the checker's verdict and the
decider's action. An error in the call's own pipeline (for example the decider raising) fails the
case and is shown, since it would otherwise look like a quiet reply.

Prints one PASS or FAIL line per case and exits non-zero if any case failed."""
import argparse
import asyncio
import logging
import re
import sys
from collections import Counter
from contextlib import asynccontextmanager
from pathlib import Path

import yaml

ROOT = Path(__file__).resolve().parent.parent
CASES = ROOT / "tests" / "cases" / "answers.yaml"
SAMPLES = ROOT / "data" / "samples"
STAGE_TIMEOUT_S = 90.0
RETRIES = 2  # a case whose model call failed (quota, timeout) is run again, and says so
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


class _NoAnswerLog(logging.Handler):
    """Counts model calls that gave no answer (quota, timeout). Cases run one at a time by
    default, so a count taken around one case belongs to that case."""

    def __init__(self):
        super().__init__(logging.WARNING)
        self.count = 0
        self.lines: list[str] = []

    def emit(self, record):
        msg = record.getMessage()
        if any(m in msg for m in NO_ANSWER):
            self.count += 1
            self.lines.append(f"    model: {msg[:160]}")


NO_ANSWER_LOG = _NoAnswerLog()


class _PipelineErrors(logging.Handler):
    """Errors the call logs about its own pipeline (a turn, check or decision that raised). Such a
    reply gets no note, which would look like quiet, so the case fails and the error is shown."""

    def __init__(self):
        super().__init__(logging.ERROR)
        self.lines: list[str] = []

    def emit(self, record):
        msg = record.getMessage()
        if record.exc_info and record.exc_info[1] is not None:
            msg += f": {record.exc_info[1]!r}"
        self.lines.append(f"    error: {msg[:200]}")


PIPELINE_ERRORS = _PipelineErrors()


class Tracker:
    """Wraps the spotter and checker of one call so the runner knows when a reply is settled, and
    keeps what they produced for the report line."""

    def __init__(self):
        self.spotted = 0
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
                try:
                    r = await inner.check(stmt, ctx)
                    if r.result == "CANT_TELL" and r.confidence == 0.0 and not r.sources and r.say_this is None:
                        NO_ANSWER_LOG.count += 1  # agents.checker.agent._cant_tell: no verdict at all
                        NO_ANSWER_LOG.lines.append("    model: the checker gave no verdict (both attempts failed)")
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


async def run_case(case: dict, env: dict) -> tuple[bool, str, list[str]]:
    from backend.call import CallDeps, CallSession
    from backend.decide import Decider
    from config.pack import load_pack

    settings, kb, svc = env["settings"], env["kbs"][case["doc"]], env["svc"]
    tracker = Tracker()
    earlier = history_turns(case)
    lines = [t for side, t in earlier if side == "customer"] + [case["customer_question"]]
    customers: list[ScriptedCustomer] = []
    errors_mark = len(PIPELINE_ERRORS.lines)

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
    session = CallSession(f"case-{case['id']}", {"type": "start", "mode": "kb", "lang": case["lang"]},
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
        errors = PIPELINE_ERRORS.lines[errors_mark:]
        if errors:
            ok, got = False, got + f" (pipeline errors: {len(errors)})"
        return ok, got, tracker.rows + errors
    except TimeoutError:
        return False, "timed out", tracker.rows + PIPELINE_ERRORS.lines[errors_mark:]
    finally:
        await session.end("user")
        await asyncio.gather(runner, return_exceptions=True)


async def build_env(docs: set[str]) -> dict:
    from agents.checker.agent import Checker, warm_up
    from agents.checker.store import MemoryStore
    from backend.kb import GenaiEmbedder, GenaiProfiler, KBService
    from backend.live_session import make_genai_client
    from backend.spotter import Spotter
    from config.pack import load_pack
    from config.settings import settings

    warm_up(settings)
    client = make_genai_client(settings)
    embedder = GenaiEmbedder(make_genai_client(settings, location=settings.embed_location), settings)
    svc = KBService(MemoryStore(), embedder,
                    GenaiProfiler(make_genai_client(settings, location=settings.check_location), settings),
                    settings, load_pack("document"))
    kbs = {}
    for doc in sorted(docs):
        out = await svc.ingest_sample(f"sample-{doc}", (SAMPLES / f"{doc}.pdf").read_bytes())
        kbs[doc] = await svc.load(out["kb_id"])
    return {"settings": settings, "svc": svc, "kbs": kbs,
            "checker": Checker([], load_pack(settings.pack), settings, embedder=embedder),
            "make_spotter": lambda pack, hint: Spotter(client, pack, settings, catalog_hint=hint)}


async def main(argv: list[str]) -> int:
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("--doc", help="only cases on this sample (a PDF name in data/samples)")
    ap.add_argument("--ids", help="only these case ids, comma separated")
    ap.add_argument("--repeat", type=int, default=1, help="run the whole list this many times")
    ap.add_argument("--jobs", type=int, default=1,
                    help="cases run at once (more than 1 hits model quota and mixes up retries)")
    ap.add_argument("-v", "--verbose", action="store_true", help="show spotter and checker output for every case")
    args = ap.parse_args(argv)
    logging.basicConfig(level=logging.CRITICAL)
    for name in ("agents.checker", "backend.spotter"):  # calls that gave no answer: see NO_ANSWER
        logging.getLogger(name).setLevel(logging.WARNING)
        logging.getLogger(name).addHandler(NO_ANSWER_LOG)
        logging.getLogger(name).propagate = False
    call_log = logging.getLogger("backend.call")  # a turn, check or decision that raised: see PIPELINE_ERRORS
    call_log.setLevel(logging.ERROR)
    call_log.addHandler(PIPELINE_ERRORS)
    call_log.propagate = False

    cases = load_cases()
    if args.doc:
        cases = [c for c in cases if c["doc"] == args.doc.removesuffix(".pdf")]
    if args.ids:
        wanted = {i.strip() for i in args.ids.split(",")}
        cases = [c for c in cases if c["id"] in wanted]
    if not cases:
        print("no cases selected")
        return 2
    env = await build_env({c["doc"] for c in cases})
    slots = asyncio.Semaphore(max(1, args.jobs))

    async def one(case):
        async with slots:
            notes: list[str] = []
            for attempt in range(RETRIES + 1):
                before, mark = NO_ANSWER_LOG.count, len(NO_ANSWER_LOG.lines)
                ok, got, rows = await run_case(case, env)
                failed_calls = NO_ANSWER_LOG.count - before
                # a pass with a failed call proves nothing either (a timed-out check is quiet)
                if not failed_calls or attempt == RETRIES:
                    if failed_calls:
                        ok, got = False, got + f" (model calls failed: {failed_calls})"
                    return case, (ok, got, notes + rows + NO_ANSWER_LOG.lines[mark:])
                notes.append(f"  retried: {failed_calls} model call(s) gave no answer (quota or timeout); got {got}")
                notes.extend(NO_ANSWER_LOG.lines[mark:])

    passes: Counter = Counter()
    failed_any = False
    for n in range(1, args.repeat + 1):
        print(f"=== run {n} of {args.repeat}" if args.repeat > 1 else "=== run")
        ok_count = 0
        for case, (ok, got, rows) in await asyncio.gather(*(one(c) for c in cases)):
            expect = case["expect"] if isinstance(case["expect"], str) else "green_after"
            print(f"{'PASS' if ok else 'FAIL'} {case['id']}: expected {expect}, got {got}")
            if args.verbose or not ok:
                print("\n".join(rows))
            ok_count += ok
            passes[case["id"]] += ok
            failed_any |= not ok
        print(f"--- {ok_count}/{len(cases)} passed")
    if args.repeat > 1:
        flips = [i for i, k in passes.items() if 0 < k < args.repeat]
        print("flipped: " + (", ".join(f"{i} ({passes[i]}/{args.repeat})" for i in flips) if flips else "none"))
    return 1 if failed_any else 0


if __name__ == "__main__":
    sys.path.insert(0, str(ROOT))
    sys.exit(asyncio.run(main(sys.argv[1:])))
