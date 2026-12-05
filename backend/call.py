"""CallSession: wires one call's pipeline inside a single asyncio.TaskGroup.

transcribers (rep, customer) -> turn groupers -> spot -> check (max 4 at once) -> decider,
with a decider ticker (manager alerts) and the per-call cap timer. Every event for the browser
goes through one outbox/sender task so frames are written by a single writer, in order.
"""
import array
import asyncio
import logging
import time
from collections import deque
from collections.abc import Awaitable, Callable
from contextlib import aclosing
from dataclasses import dataclass, field
from functools import partial
from typing import Any, Protocol

from agents.checker.agent import CallContext
from agents.checker.store import DataStore
from backend.actions import issue_actions
from backend.after_call_client import AFTER_CALL_TIMEOUT_S, fallback_summary, with_logged_counts
from backend.ask import AskSession
from backend.live_session import LiveFatalError, LiveTranscriber
from backend.log import PUBLIC_SOURCES, CallRecord
from backend.models import AfterCall, CheckResult, Turn
from backend.turns import TurnGrouper
from config.settings import settings as default_settings

log = logging.getLogger(__name__)

SIDES = ("rep", "customer")
AI_TURN_SILENCE_MS = 6000
SPEECH_RMS = 1200  # int16 level that counts as the rep speaking (quiet room noise is far below)
CHANNEL_SIDES = {0: "rep", 1: "customer"}
MANAGER_EVENTS = frozenset({"alert", "note_update", "summary"})
ASK_EVENTS = frozenset({"ask_transcript", "ask_done"})
MAX_CHECKS = 4
CLOSE_TIMEOUT_S = 2.0
SUMMARY_SEND_RESERVE_S = 0.05
ASK_HOLD_TIMEOUT_S = 45.0
ASK_ANSWER_TIMEOUT_S = 20.0
ASK_BUFFER_FRAMES = 250  # 10 seconds at 40 ms/frame, while opening or backlogged


class CallLoggerProtocol(Protocol):
    def start_call(self, call_id: str, start_msg: dict) -> None: ...

    def log_turn(self, call_id: str, turn: Turn) -> None: ...

    def log_check(self, call_id: str, check: CheckResult, action: str,
                  latency_ms: int | None, note_color: str | None,
                  stage_ms: dict | None = None,
                  fixed_ids: list[str] | None = None) -> None: ...

    def log_alert(self, call_id: str, note_id: str) -> None: ...

    def finish_call(self, call_id: str, ended_by: str, duration_s: float) -> Any: ...


class NullLogger:
    """Does nothing; the default when no real logger is wired in."""

    def start_call(self, call_id, start_msg): pass

    def log_turn(self, call_id, turn): pass

    def log_check(self, call_id, check, action, latency_ms, note_color, stage_ms=None,
                  fixed_ids=None): pass

    def log_alert(self, call_id, note_id): pass

    def finish_call(self, call_id, ended_by, duration_s): pass


class ManagerHub:
    """In-process pub/sub keyed by call_id, plus a registry of live sessions."""

    def __init__(self):
        self._subs: dict[str, set[asyncio.Queue]] = {}
        self._sessions: dict[str, "CallSession"] = {}

    def subscribe(self, call_id: str) -> asyncio.Queue:
        q: asyncio.Queue = asyncio.Queue()
        self._subs.setdefault(call_id, set()).add(q)
        return q

    def unsubscribe(self, call_id: str, q: asyncio.Queue) -> None:
        subs = self._subs.get(call_id)
        if subs is not None:
            subs.discard(q)
            if not subs:
                del self._subs[call_id]

    def publish(self, call_id: str, event: dict) -> None:
        for q in self._subs.get(call_id, ()):
            q.put_nowait(event)

    def register(self, call_id: str, session: "CallSession") -> bool:
        if call_id in self._sessions:
            return False
        self._sessions[call_id] = session
        return True

    def unregister(self, call_id: str, session: "CallSession") -> None:
        if self._sessions.get(call_id) is session:
            del self._sessions[call_id]

    def session(self, call_id: str) -> "CallSession | None":
        return self._sessions.get(call_id)

    async def manager_control(self, call_id: str, msg: dict) -> None:
        """A manager socket may do exactly one thing: mark a note seen. Anything else is ignored."""
        note_id = msg.get("note_id")
        if msg.get("type") != "mark_seen" or not isinstance(note_id, str):
            return
        session = self._sessions.get(call_id)
        if session is not None:
            await session.on_control({"type": "mark_seen", "note_id": note_id})


@dataclass
class CallDeps:
    spotter: Callable[[], Any]  # factory: one Spotter per call (it numbers statement ids)
    checker: Any  # async check(stmt, CallContext) -> CheckResult; shared across calls
    decider_factory: Callable[[Callable[[], float]], Any]  # clock -> Decider
    live_factory: Callable[[str], Callable]  # side -> connect(model=, config=) async CM
    logger: CallLoggerProtocol = field(default_factory=NullLogger)
    after_call: Callable[[str], Awaitable[AfterCall | None]] | None = None
    action_store: DataStore | None = None
    settings: Any = field(default_factory=lambda: default_settings)
    vocab: list[str] = field(default_factory=list)
    hub: ManagerHub = field(default_factory=ManagerHub)
    kb: Any = None  # backend.kb.KBService: uploaded and sample documents (None: feature off)
    spotter_for: Callable[[Any, str], Any] | None = None  # (pack, catalog_hint) -> Spotter, for document calls
    customer_factory: Callable[[Any, str, Callable], Any] | None = None  # the AI customer (document calls)


class CallSession:
    def __init__(self, call_id: str, start_msg: dict,
                 send_json: Callable[[dict], Awaitable[None]],
                 send_bytes: Callable[[bytes], Awaitable[None]], deps: CallDeps, *,
                 record_id: str | None = None, kb: Any = None,
                 clock: Callable[[], float] = time.time,
                 sleep: Callable[[float], Awaitable[None]] = asyncio.sleep,
                 poll_s: float = 0.05, tick_s: float = 0.25):
        self.call_id = call_id
        self.record_id = record_id or call_id
        self.start_msg = start_msg
        self.send_json = send_json
        self.send_bytes = send_bytes  # only private Ask audio (channel 3) uses it
        self.deps = deps
        self.settings = deps.settings
        self.clock = clock
        self._sleep = sleep
        self._poll_s = poll_s
        self._announced_rep_turn = ""
        self._tick_s = tick_s

        self.customer_id: str | None = start_msg.get("customer_id")
        self.lang: str = start_msg.get("lang") or "en"
        self.product_in_focus: str | None = None
        self.history: deque[Turn] = deque(maxlen=self.settings.context_turns)

        # A document call swaps in that document's pack (spotter, vocabulary) and passages (checker).
        # Without one nothing below differs from a store call.
        self.kb = kb
        self._pack = deps.kb.pack_for(kb) if kb is not None and deps.kb is not None else None
        if self._pack is not None and deps.spotter_for is not None:
            names = ", ".join(kb.profile.get("vocab", [])[:20])
            self._spotter = deps.spotter_for(self._pack, f"Plans, products and topics in the document: {names}." if names else "")
        else:
            self._spotter = deps.spotter()
        self._decider = deps.decider_factory(clock)
        self._decider.kb = self._pack is not None  # document call: the can't-tell note names the document
        if self._pack is not None:
            # the decider was built with the store pack, which has no document statement types: every
            # POLICY claim shared one dedupe key, so a second note on another topic was dropped
            self._decider.pack = self._pack
        self._logged_rows = 0
        # The AI customer's words arrive in bursts with pauses between them, so its turn ends when the
        # model says it is done (or is interrupted), with a long silence only as a safety net.
        ai_customer = kb is not None and deps.customer_factory is not None
        self._groupers = {
            s: TurnGrouper(s, AI_TURN_SILENCE_MS if (ai_customer and s == "customer") else self.settings.turn_silence_ms,
                           clock, max_joins=self.settings.max_joins)
            for s in SIDES}
        self._held: dict[str, Turn | None] = {s: None for s in SIDES}  # awaiting a join
        self._transcribers = {
            s: LiveTranscriber(s, self.settings, self._pack.vocab if self._pack is not None else deps.vocab,
                               on_text=partial(self._on_text, s),
                               on_turn_complete=partial(self._on_turn_complete, s),
                               on_status=partial(self._on_live_status, s),
                               connect=deps.live_factory(s), sleep=sleep)
            for s in SIDES}
        self._customer = None  # the AI customer of a document call
        if kb is not None and deps.customer_factory is not None:
            self._customer = deps.customer_factory(kb, self.lang, {
                "audio": self._outbox_put, "text": partial(self._on_text, "customer"),
                "turn_done": partial(self._on_turn_complete, "customer"), "event": self._emit})
        self._closed_at: dict[str, float] = {}
        self._turns: asyncio.Queue[Turn] = asyncio.Queue()
        self._outbox: asyncio.Queue[dict | bytes] = asyncio.Queue()
        self._ask_audio: asyncio.Queue[bytes | None] | None = None
        self._ask_task: asyncio.Task | None = None
        self._ask_held = False  # a failed provider can finish before the rep lets go
        self._check_slots = asyncio.Semaphore(MAX_CHECKS)
        self._tasks: set[asyncio.Task] = set()
        self._tg: asyncio.TaskGroup | None = None
        self._t0: float | None = None
        self._ended = False
        self._end_done = asyncio.Event()

    @property
    def ended(self) -> bool:
        return self._ended

    # ------------------------------------------------------------------ lifecycle
    async def run(self) -> None:
        if self._ended:
            return
        self._t0 = self.clock()
        self._safe_log("start_call", self.start_msg)
        self._emit({"type": "status", "state": "live", "reason": None})
        failed = False
        try:
            async with asyncio.TaskGroup() as tg:
                self._tg = tg
                self._spawn(self._send_loop())
                for side in SIDES:
                    # a document call's customer is the AI: its words arrive as text, not as audio
                    if side != "customer" or self._customer is None:
                        self._spawn(self._run_transcriber(side))
                    self._spawn(self._poll_loop(side))
                if self._customer is not None:
                    self._spawn(self._customer.run())
                self._spawn(self._turn_worker())
                self._spawn(self._tick_loop())
                self._spawn(self._cap_timer())
        except Exception:  # an ExceptionGroup from a crashed child
            log.exception("call %s crashed", self.call_id)
            failed = True
        finally:
            self._tg = None
            # ends the call if nothing else did; otherwise waits until end() has fully finished
            await self.end("error" if failed else "cancelled")

    async def end(self, reason: str) -> None:
        """Stop everything exactly once; safe to call from inside or outside the TaskGroup.

        A repeated call waits until the first one has finished (ended + summary sent)."""
        if self._ended:
            await self._end_done.wait()
            return
        self._ended = True
        try:
            deadline = asyncio.get_running_loop().time() + AFTER_CALL_TIMEOUT_S
            await self._shutdown(reason, deadline)
        finally:
            self._end_done.set()

    async def _shutdown(self, reason: str, deadline: float) -> None:
        loop = asyncio.get_running_loop()
        status_by = deadline - SUMMARY_SEND_RESERVE_S
        cleanup_by = min(status_by - SUMMARY_SEND_RESERVE_S, loop.time() + CLOSE_TIMEOUT_S)
        try:
            closing = asyncio.gather(*(tr.close() for tr in self._transcribers.values()),
                                     *([self._customer.close()] if self._customer is not None else []),
                                     return_exceptions=True)
            try:
                await asyncio.wait([closing], timeout=max(0.0, cleanup_by - loop.time()))
            finally:
                if not closing.done():
                    log.warning("closing live sessions timed out for %s", self.call_id)
                    closing.cancel()
                    closing.add_done_callback(lambda future: future.exception() if not future.cancelled() else None)
            me = asyncio.current_task()
            others = [t for t in list(self._tasks) if t is not me]
            for t in others:
                t.cancel()
            if others:
                await asyncio.wait(others, timeout=max(0.0, cleanup_by - loop.time()))
        finally:
            duration = self.clock() - self._t0 if self._t0 is not None else 0.0
            record = self._safe_log("finish_call", ended_by=reason, duration_s=duration)
        drain_by = min(status_by - SUMMARY_SEND_RESERVE_S, loop.time() + CLOSE_TIMEOUT_S)
        try:
            async with asyncio.timeout_at(drain_by):
                while loop.time() < drain_by and not self._outbox.empty():
                    await self._safe_send(self._outbox.get_nowait())
        except TimeoutError:
            log.debug("outbox drain timed out for %s", self.call_id)
        await self._send_before({"type": "status", "state": "ended", "reason": reason}, status_by)
        if self.deps.after_call is not None or self.deps.action_store is not None:
            await self._send_summary(record, deadline, reason)

    async def _send_summary(self, record: CallRecord | None, deadline: float, reason: str) -> None:
        summary = fallback_summary(record)
        action_store = self.deps.action_store if reason != "disconnect" else None
        # Reserve time for issuing approval capabilities and sending the result within the call budget.
        send_by = deadline - SUMMARY_SEND_RESERVE_S
        agent_by = send_by - (1.0 if action_store is not None else 0.0)
        loop = asyncio.get_running_loop()
        if (self.deps.after_call is not None and loop.time() < agent_by
                and (record is None or record.source in PUBLIC_SOURCES)
                and self.start_msg.get("mode") not in ("talk", "live", "kb")):
            try:
                async with asyncio.timeout_at(agent_by):
                    wait_for_call = getattr(self.deps.logger, "wait_for_call", None)
                    if wait_for_call is not None:
                        await wait_for_call(self.record_id)
                    proposed = await self.deps.after_call(self.record_id)
                if proposed is not None:
                    summary = with_logged_counts(proposed, summary) if record is not None else proposed
            except Exception as error:
                log.warning("after-call fallback for %s (%s)", self.record_id, type(error).__name__)
        ev = {"type": "summary", "summary": summary.model_dump(by_alias=True)}
        self.deps.hub.publish(self.call_id, ev)
        if action_store is not None and summary.drafts and loop.time() < send_by:
            try:
                async with asyncio.timeout_at(send_by):
                    action = await asyncio.to_thread(issue_actions, action_store, self.record_id, summary)
                ev = {**ev, "action": action}
            except Exception as error:
                log.warning("after-call approvals unavailable for %s (%s)", self.record_id, type(error).__name__)
        await self._send_before(ev, deadline)

    # ------------------------------------------------------------------ inputs
    async def on_audio(self, channel: int, pcm: bytes) -> None:
        if self._ended:
            return
        if channel == 2:
            if self._ask_audio is not None and pcm and self._ask_audio.qsize() < ASK_BUFFER_FRAMES:
                self._ask_audio.put_nowait(pcm)
            return
        side = CHANNEL_SIDES.get(channel)
        if side is None:
            return
        if (side == "rep" and (self._ask_held or self._ask_task is not None)
                and self.start_msg.get("mode") != "replay"):
            return
        if side == "customer" and self._customer is not None:
            return  # the AI customer is not fed from the browser
        if side == "rep" and self.start_msg.get("mode") != "replay":
            self._announce_rep_speech(pcm)
        await self._transcribers[side].send(pcm)
        if side == "rep" and self._customer is not None:
            await self._customer.send(pcm)  # so the customer can hear the answer and reply

    def _announce_rep_speech(self, pcm: bytes) -> None:
        """Tell the page the rep has started talking, so their line sits where they spoke.

        The rep's words are transcribed a second or two after they are said, by which time
        the AI customer may already be asking the next question. An empty transcript event for
        the turn that is about to open makes the page reserve the rep's place at once."""
        g = self._groupers["rep"]
        turn_id = g.next_turn_id
        if turn_id == self._announced_rep_turn or len(pcm) < 2:
            return
        samples = array.array("h", pcm[: len(pcm) // 2 * 2])
        if (sum(x * x for x in samples) / len(samples)) ** 0.5 >= SPEECH_RMS:
            self._announced_rep_turn = turn_id
            self._emit({"type": "transcript", "side": "rep", "turn_id": turn_id, "text": "", "final": False})

    async def on_control(self, msg: dict) -> None:
        if self._ended:
            return
        kind = msg.get("type")
        if kind == "end":
            await self.end("user")
        elif kind == "mark_seen":
            for ev in self._decider.mark_seen(str(msg.get("note_id"))):
                self._emit(ev)
        elif kind == "rep_text":  # temporary test hook: a typed rep line on a document call
            text = str(msg.get("text", "")).strip()
            if self.settings.typed_rep_enabled and self._customer is not None and 0 < len(text) <= 500:
                self._on_text("rep", text)
                self._on_turn_complete("rep")
                await self._customer.send_text(text)
        elif kind == "ask_start" and self._ask_task is None and not self._ask_held:
            self._start_ask()
        elif kind == "ask_end":
            self._ask_held = False
            if msg.get("cancel") is True and self._ask_task is not None:
                self._ask_audio = None
                self._ask_task.cancel()
            elif self._ask_audio is not None:
                self._ask_audio.put_nowait(None)
                self._ask_audio = None

    def _start_ask(self) -> None:
        audio: asyncio.Queue[bytes | None] = asyncio.Queue()
        task = self._spawn(self._run_ask(audio))
        if task is not None:
            self._ask_audio = audio
            self._ask_task = task
            self._ask_held = True
            task.add_done_callback(self._finish_ask)

    async def _run_ask(self, audio: asyncio.Queue[bytes | None]) -> str:
        ask = None
        try:
            ctx = CallContext(self.customer_id, self.product_in_focus, self.lang)
            tools, instruction = getattr(self.deps.checker, "tools", ()), None
            if self.kb is not None:  # the rep's private question is answered from the call's document
                from agents.checker.kbcheck import ASK_INSTRUCTION, make_document_tool

                tools = [make_document_tool(self.kb, self.deps.checker.embedder)]
                instruction = ASK_INSTRUCTION
            ask = AskSession(self.settings, tools, ctx,
                             connect=self.deps.live_factory("ask"),
                             on_text=lambda text: self._emit({"type": "ask_transcript", "text": text}),
                             instruction=instruction)
            async with asyncio.timeout(ASK_HOLD_TIMEOUT_S):
                await ask.open()
                spoken = False
                while (pcm := await audio.get()) is not None:
                    await ask.send(pcm)
                    spoken = True
            if not spoken:
                return "empty"
            async with asyncio.timeout(ASK_ANSWER_TIMEOUT_S), aclosing(ask.finish()) as answer:
                async for pcm in answer:
                    self._outbox.put_nowait(b"\x03" + pcm)
            return "complete"
        except TimeoutError:
            return "timeout"
        except Exception as error:
            log.warning("Ask failed for %s (%s)", self.call_id, type(error).__name__)
            return "error"
        finally:
            if ask is not None:
                try:
                    async with asyncio.timeout(CLOSE_TIMEOUT_S):
                        await ask.close()
                except Exception as error:
                    log.warning("Closing Ask session for %s failed (%s)", self.call_id, type(error).__name__)

    def _finish_ask(self, task: asyncio.Task) -> None:
        self._ask_task = None
        self._ask_audio = None
        if not self._ended:
            reason = "cancelled" if task.cancelled() else task.result()
            self._emit({"type": "ask_done", "reason": reason})

    # ------------------------------------------------------------------ transcriber callbacks
    def _on_text(self, side: str, text: str) -> None:
        g = self._groupers[side]
        turn_id = g.next_turn_id
        g.feed(text)
        if text.strip():
            self._emit({"type": "transcript", "side": side, "turn_id": turn_id,
                        "text": text.strip(), "final": False})

    def _on_turn_complete(self, side: str) -> None:
        turn = self._groupers[side].turn_complete()
        if turn is not None:
            self._close_turn(turn)

    def _on_live_status(self, side: str, state: str) -> None:
        self._emit({"type": "status", "state": state, "reason": side})

    def _close_turn(self, turn: Turn) -> None:
        self._closed_at[turn.id] = self.clock()
        text, held = turn.text, self._held[turn.side]
        if held is not None and turn.joins > 0 and text.startswith(held.text):
            # the held part was already shown under its own turn id: send only the new words
            text = text[len(held.text):].strip()
            self._held[turn.side] = None
        self._emit({"type": "transcript", "side": turn.side, "turn_id": turn.id,
                    "text": text, "final": True})
        self._emit({"type": "turn_closed", "side": turn.side, "turn_id": turn.id})
        self._turns.put_nowait(turn)

    # ------------------------------------------------------------------ tasks
    async def _send_loop(self) -> None:
        while True:
            await self._safe_send(await self._outbox.get())

    async def _run_transcriber(self, side: str) -> None:
        try:
            await self._transcribers[side].run()
        except LiveFatalError as e:
            log.error("call %s: live transcription failed: %s", self.call_id, e)
            await self.end("live_failed")

    async def _poll_loop(self, side: str) -> None:
        g = self._groupers[side]
        while True:
            try:
                turn = g.poll()
                if turn is not None:
                    self._close_turn(turn)
            except Exception:  # never let a grouper bug end the call
                log.exception("poll failed for %s in call %s", side, self.call_id)
            await self._sleep(self._poll_s)

    async def _tick_loop(self) -> None:
        while True:
            try:
                for ev in self._decider.tick():
                    if ev["type"] == "alert":
                        self._safe_log("log_alert", ev["note"]["id"])
                    self._emit(ev)
            except Exception:
                log.exception("decider tick failed in call %s", self.call_id)
            await self._sleep(self._tick_s)

    async def _cap_timer(self) -> None:
        while self.clock() - self._t0 < self.settings.call_cap_s:
            await self._sleep(self._tick_s)
        await self.end("cap")

    async def _turn_worker(self) -> None:
        while True:
            turn = await self._turns.get()
            try:
                await self._handle_turn(turn)
            except Exception:  # one bad turn must not end the call
                log.exception("turn %s failed in call %s", turn.id, self.call_id)

    async def _handle_turn(self, turn: Turn) -> None:
        if self._customer is not None and turn.side == "customer":
            self.history.append(turn)  # the question is context for the rep's answer; nothing to check in it
            self._safe_log("log_turn", turn)
            self._closed_at.pop(turn.id, None)
            return
        res = await self._spotter.spot(turn, list(self.history), self.customer_id)
        t_spotted = self.clock()
        if res.needs_more_context and not res.statements and turn.joins < self.settings.max_joins:
            self._groupers[turn.side].hold(turn)  # prefixed to this side's next turn
            self._held[turn.side] = turn
            self._closed_at.pop(turn.id, None)
            return
        self.history.append(turn)
        self._safe_log("log_turn", turn)
        t_closed = self._closed_at.pop(turn.id, t_spotted)
        for stmt in res.statements:
            pid = stmt.details.get("product_id")
            if pid:
                self.product_in_focus = pid
            ctx = CallContext(customer_id=self.customer_id,
                              product_in_focus=self.product_in_focus, lang=self.lang,
                              kb=self.kb, pack=self._pack)
            timings = {"turn_closed": t_closed, "spotted": t_spotted}
            self._spawn(self._check(stmt, ctx, timings))

    async def _check(self, stmt, ctx: CallContext, timings: dict[str, float]) -> None:
        async with self._check_slots:
            try:
                result = await self.deps.checker.check(stmt, ctx)
            except Exception:
                log.exception("check %s failed in call %s", stmt.id, self.call_id)
                return
        try:
            self._decide(result, stmt, timings)
        except Exception:  # a decider bug must not end the call
            log.exception("deciding %s failed in call %s", stmt.id, self.call_id)

    def _decide(self, result: CheckResult, stmt, timings: dict[str, float]) -> None:
        timings["spoken_end"] = stmt.t_spoken_end
        timings["checked"] = self.clock()
        events = self._decider.on_result(result, stmt.t_spoken_end)
        rows = self._decider.log_rows[self._logged_rows:]
        self._logged_rows = len(self._decider.log_rows)
        fixed_ids = [e["note_id"] for e in events
                     if e["type"] == "note_update" and e.get("status") == "fixed"]
        if any(ev["type"] == "note" for ev in events):
            timings["pushed"] = self.clock()  # stamped before logging so the row carries it
        for row in rows:
            self._safe_log("log_check", result, row["action"],
                           row["latency_ms"], row["note_color"], stage_ms=dict(timings),
                           fixed_ids=fixed_ids if row["action"] == "fixed" else None)
        for ev in events:
            if ev["type"] == "note":
                stored = self._decider.notes[ev["note"]["id"]]
                stored.timings = dict(timings)
                stored.turn_id = stmt.turn_id  # later alerts reuse the stored note
                ev["note"]["timings"] = dict(timings)
                ev["note"]["turn_id"] = stmt.turn_id
            self._emit(ev)

    # ------------------------------------------------------------------ helpers
    def _spawn(self, coro) -> asyncio.Task | None:
        if self._tg is None or self._ended:
            coro.close()
            return
        task = self._tg.create_task(coro)
        self._tasks.add(task)
        task.add_done_callback(self._tasks.discard)
        return task

    def _outbox_put(self, frame: bytes) -> None:
        self._outbox.put_nowait(frame)

    def _emit(self, event: dict) -> None:
        self._outbox.put_nowait(event)
        if event["type"] in MANAGER_EVENTS:
            self.deps.hub.publish(self.call_id, event)

    async def _safe_send(self, event: dict | bytes) -> None:
        private = isinstance(event, bytes) or event["type"] in ASK_EVENTS
        if private and self._ended:
            return
        try:
            if isinstance(event, bytes):
                await self.send_bytes(event)
            else:
                await self.send_json(event)
        except Exception as e:  # socket already gone: the call still finishes cleanly
            log.debug("send failed for %s (%s)", self.call_id, type(e).__name__)

    async def _send_before(self, event: dict, deadline: float) -> None:
        if asyncio.get_running_loop().time() >= deadline:
            return
        try:
            async with asyncio.timeout_at(deadline):
                await self._safe_send(event)
        except TimeoutError:
            log.debug("sending %s timed out for %s", event["type"], self.call_id)

    def _safe_log(self, method: str, *args, **kwargs) -> Any:
        try:
            return getattr(self.deps.logger, method)(self.record_id, *args, **kwargs)
        except Exception:
            log.exception("logger.%s failed for %s", method, self.call_id)
