"""CallSession + LiveTranscriber tests with fake Live sessions, spotter and checker."""
import asyncio
from contextlib import asynccontextmanager

import pytest
from google.genai import errors as genai_errors
from google.genai import types

import backend.call as call_module
from agents.checker.agent import CallContext
from agents.checker.store import MemoryStore
from agents.checker.tools import make_tools
from backend.call import CallDeps, CallSession, ManagerHub
from backend.decide import Decider
from backend.live_session import MAX_FAILURES, SYSTEM_INSTRUCTION, LiveFatalError, LiveTranscriber
from backend.models import AfterCall, CheckResult, Source, Statement
from backend.spotter import SpotResult
from config.pack import load_pack
from config.settings import settings
from tests.conftest import FakeClock

PACK = load_pack("electronics")
START = {"type": "start", "mode": "replay", "script_id": "demo-en", "customer_id": "CUS-001",
         "lang": "en", "noise": "off"}


# ----------------------------------------------------------------------------- fakes
def text_msg(text):
    return types.LiveServerMessage(server_content=types.LiveServerContent(
        input_transcription=types.Transcription(text=text)))


def complete_msg():
    return types.LiveServerMessage(server_content=types.LiveServerContent(turn_complete=True))


def model_audio_msg():
    return types.LiveServerMessage(server_content=types.LiveServerContent(
        model_turn=types.Content(role="model", parts=[types.Part(inline_data=types.Blob(
            data=b"\x01\x02" * 480, mime_type="audio/pcm;rate=24000"))])))


class FakeLiveSession:
    """Mimics google.genai AsyncSession: receive() yields until turn_complete, then returns."""

    def __init__(self, send_delay: float = 0.0, hang_close: bool = False):
        self.inbox: asyncio.Queue = asyncio.Queue()
        self.audio: list[bytes] = []
        self.tool_responses: list[types.FunctionResponse] = []
        self.closed = False
        self.send_delay = send_delay
        self.hang_close = hang_close  # the first explicit close() never returns (half-open)

    async def send_realtime_input(self, *, audio=None, activity_start=None, activity_end=None, **_):
        if self.closed:
            raise ConnectionError("session closed")
        if self.send_delay:
            await asyncio.sleep(self.send_delay)
        if audio is not None:
            self.audio.append(audio.data)
            assert audio.mime_type == "audio/pcm;rate=16000"

    async def send_client_content(self, *, turns=None, turn_complete=True):
        self.client_turns = getattr(self, "client_turns", []) + [turns]

    async def send_tool_response(self, *, function_responses):
        self.tool_responses.extend(function_responses)

    async def receive(self):
        while True:
            item = await self.inbox.get()
            if isinstance(item, BaseException):
                raise item
            yield item
            if item.server_content and item.server_content.turn_complete:
                return

    async def close(self):
        if self.hang_close:
            self.hang_close = False
            await asyncio.Event().wait()
        if not self.closed:
            self.closed = True
            self.inbox.put_nowait(ConnectionError("closed"))  # a real close wakes recv()


class FakeLive:
    """live_factory(side) -> connect(model=, config=) async context manager."""

    def __init__(self, fail_connects: int = 0, error=lambda: ConnectionError("connect refused"),
                 prefill=None, **session_kw):
        self.sessions: dict[str, list[FakeLiveSession]] = {"rep": [], "customer": [], "ask": []}
        self.connects: list[tuple[str, str, types.LiveConnectConfig]] = []
        self.fail_connects = fail_connects
        self.error = error
        self.prefill = prefill  # n -> items queued on the n-th session (0-based) of a side
        self.session_kw = session_kw

    def __call__(self, side):
        @asynccontextmanager
        async def connect(*, model, config):
            self.connects.append((side, model, config))
            if self.fail_connects:
                self.fail_connects -= 1
                raise self.error()
            s = FakeLiveSession(**self.session_kw)
            if self.prefill is not None:
                for item in self.prefill(len(self.sessions[side])):
                    s.inbox.put_nowait(item)
            self.sessions[side].append(s)
            try:
                yield s
            finally:
                await s.close()
        return connect

    def say(self, side, *texts, complete=True):
        s = self.sessions[side][-1]
        for t in texts:
            s.inbox.put_nowait(text_msg(t))
        if complete:
            s.inbox.put_nowait(complete_msg())


class FakeSpotter:
    instances = 0

    def __init__(self):
        FakeSpotter.instances += 1
        self.calls = []
        self._n = 0

    async def spot(self, turn, history, customer_id):
        self.calls.append((turn, list(history), customer_id))
        if "39,999" not in turn.text:
            return SpotResult([], turn.text.endswith(" is"))  # "The Nova X 5G is" continues
        self._n += 1
        return SpotResult([Statement(
            id=f"s-{self._n:04d}", speaker=turn.side, type="PRICE", text=turn.text,
            details={"product_id": "nova-x-5g", "price": 39999}, turn_id=turn.id,
            t_spoken_end=turn.t_end)], False)


class FakeChecker:
    def __init__(self, gate: asyncio.Event | None = None):
        self.calls: list[tuple[Statement, CallContext]] = []
        self.gate = gate

    async def check(self, stmt, ctx):
        self.calls.append((stmt, ctx))
        if self.gate is not None:
            await self.gate.wait()
        return CheckResult(
            id=stmt.id, speaker=stmt.speaker, type=stmt.type, text=stmt.text,
            details=stmt.details, result="WRONG", confidence=0.9, seriousness="HIGH",
            sources=[Source(**{"from": "products", "record": "nova-x-5g", "field": "price",
                               "value": "42999"})],
            right_fact="The Nova X 5G is 42,999.", say_this="Sorry, it is 42,999.")


class RecordingLogger:
    def __init__(self):
        self.started, self.turns, self.checks, self.finished = [], [], [], []
        self.stages, self.alerts, self.fixed_ids = [], [], []

    def start_call(self, call_id, start_msg):
        self.started.append((call_id, start_msg))

    def log_turn(self, call_id, turn):
        self.turns.append((call_id, turn))

    def log_check(self, call_id, check, action, latency_ms, note_color, stage_ms=None,
                  fixed_ids=None):
        self.fixed_ids.append(fixed_ids)
        self.checks.append((call_id, check.id, action, note_color))
        self.stages.append(stage_ms)

    def log_alert(self, call_id, note_id):
        self.alerts.append((call_id, note_id))

    def finish_call(self, call_id, ended_by, duration_s):
        self.finished.append((call_id, ended_by, duration_s))


async def until(cond, timeout=2.0):
    loop = asyncio.get_running_loop()
    deadline = loop.time() + timeout
    while not cond():
        if loop.time() > deadline:
            raise AssertionError("condition not met in time")
        await asyncio.sleep(0.001)


class Harness:
    def __init__(self, *, checker=None, after_call=None, hub=None, live=None, decider=Decider,
                 start_msg=START):
        self.clock = FakeClock(1000.0)
        self.live = live or FakeLive()
        self.logger = RecordingLogger()
        self.checker = checker or FakeChecker()
        self.hub = hub or ManagerHub()
        self.sent: list[dict] = []
        self.bytes_sent: list[bytes] = []
        self.sleeps: list[float] = []
        self.spotters: list[FakeSpotter] = []

        def spotter_factory():
            sp = FakeSpotter()
            self.spotters.append(sp)
            return sp

        deps = CallDeps(
            spotter=spotter_factory, checker=self.checker,
            decider_factory=lambda clock: decider(PACK, settings, clock),
            logger=self.logger, after_call=after_call, live_factory=self.live,
            settings=settings, vocab=PACK.vocab, hub=self.hub)
        self.session = CallSession("call-1", start_msg, self.send_json, self.send_bytes, deps,
                                   clock=self.clock, sleep=self.sleep, poll_s=0.002, tick_s=0.002)
        self.task: asyncio.Task | None = None

    async def send_json(self, ev):
        self.sent.append(ev)

    async def send_bytes(self, b):
        self.bytes_sent.append(b)

    async def sleep(self, d):
        self.sleeps.append(d)
        await asyncio.sleep(0.001)  # never really sleep long

    def events(self, kind):
        return [e for e in self.sent if e["type"] == kind]

    async def start(self):
        self.task = asyncio.create_task(self.session.run())
        await until(lambda: self.live.sessions["rep"] and self.live.sessions["customer"])

    async def stop(self, reason="user"):
        await self.session.end(reason)
        await asyncio.wait_for(self.task, 2)


# ----------------------------------------------------------------------------- tests
async def test_wrong_price_produces_red_note_event():
    h = Harness()
    await h.start()
    h.live.say("rep", "The Nova X 5G", "is 39,999")
    await until(lambda: h.events("note"))
    await h.stop()

    note = h.events("note")[0]["note"]
    assert note["color"] == "red" and note["status"] == "open"
    assert note["check"]["type"] == "PRICE" and note["check"]["result"] == "WRONG"
    assert note["check"]["sources"][0]["from"] == "products"  # by_alias dump
    assert set(note["timings"]) == {"spoken_end", "turn_closed", "spotted", "checked", "pushed"}

    # transcript fragments carry the turn id they close into, then a final + turn_closed
    frags = [e for e in h.events("transcript") if not e["final"]]
    assert [f["text"] for f in frags] == ["The Nova X 5G", "is 39,999"]
    assert {f["turn_id"] for f in frags} == {"rep-t-001"}
    final = [e for e in h.events("transcript") if e["final"]][0]
    assert final["text"] == "The Nova X 5G is 39,999" and final["side"] == "rep"
    assert h.events("turn_closed") == [{"type": "turn_closed", "side": "rep", "turn_id": "rep-t-001"}]

    # one spotter per call; checker context from the start message and the statement
    assert len(h.spotters) == 1
    turn, history, customer_id = h.spotters[0].calls[0]
    assert customer_id == "CUS-001" and history == []
    stmt, ctx = h.checker.calls[0]
    assert ctx == CallContext(customer_id="CUS-001", product_in_focus="nova-x-5g", lang="en")
    assert h.logger.checks == [("call-1", "s-0001", "note", "red")]
    # note rows carry all stamps the logger needs for turn / spot / check / push
    assert set(h.logger.stages[0]) >= {"spoken_end", "turn_closed", "spotted", "checked", "pushed"}
    assert [t.id for _, t in h.logger.turns] == ["rep-t-001"]
    # live config: silent transcriber, model from settings, vocab from pack
    side, model, config = h.live.connects[0]
    assert model == settings.live_model
    assert config.system_instruction == SYSTEM_INSTRUCTION
    assert config.input_audio_transcription.custom_vocabulary == PACK.vocab


async def test_alert_goes_to_manager_channel():
    summary = AfterCall(summary="One wrong price.", checked=1, fixed=0, open=["s-0001"], drafts=[])

    async def after_call(call_id):
        assert call_id == "call-1"
        return summary

    hub = ManagerHub()
    q = hub.subscribe("call-1")
    other = hub.subscribe("call-2")
    h = Harness(after_call=after_call, hub=hub)
    await h.start()
    h.live.say("rep", "Nova X 5G is 39,999")
    await until(lambda: h.events("note"))
    assert q.empty()  # notes and transcripts never reach the manager

    h.clock.t += settings.alert_s
    await until(lambda: h.events("alert"))
    alert = await asyncio.wait_for(q.get(), 1)
    assert alert["type"] == "alert" and alert["note"]["id"] == "s-0001"
    assert alert["unfixed_s"] == settings.alert_s
    assert h.logger.alerts == [("call-1", "s-0001")]

    await h.session.on_control({"type": "mark_seen", "note_id": "s-0001"})
    seen = await asyncio.wait_for(q.get(), 1)
    assert seen == {"type": "note_update", "note_id": "s-0001", "status": "seen"}
    await until(lambda: h.events("note_update"))

    await h.stop()
    got = await asyncio.wait_for(q.get(), 1)
    assert got == {"type": "summary", "summary": summary.model_dump(by_alias=True)}
    assert h.events("summary")[0] == got
    assert q.empty() and other.empty()


async def test_disconnect_cancels_everything():
    gate = asyncio.Event()  # the check never finishes: it must be cancelled
    h = Harness(checker=FakeChecker(gate=gate))
    await h.start()
    h.live.say("rep", "Nova X 5G is 39,999")
    await until(lambda: h.checker.calls)

    await h.session.end("disconnect")
    await asyncio.wait_for(h.task, 2)
    await h.session.end("disconnect")  # idempotent
    await h.session.on_audio(0, b"\x00" * 1280)  # ignored after end

    pending = [t for t in asyncio.all_tasks() if t is not asyncio.current_task() and not t.done()]
    assert pending == []
    assert all(s.closed for side in ("rep", "customer") for s in h.live.sessions[side])
    assert h.logger.finished == [("call-1", "disconnect", 0.0)]
    assert [e for e in h.events("status") if e["state"] == "ended"] == [
        {"type": "status", "state": "ended", "reason": "disconnect"}]
    assert h.events("note") == []


async def test_call_cap_ends_at_300s():
    h = Harness()
    await h.start()
    h.clock.t += settings.call_cap_s - 0.5
    await asyncio.sleep(0.02)
    assert not h.task.done()
    h.clock.t += 0.5
    await asyncio.wait_for(h.task, 2)  # ends by itself, nobody called end()
    assert h.logger.finished == [("call-1", "cap", settings.call_cap_s)]
    assert h.events("status")[-1] == {"type": "status", "state": "ended", "reason": "cap"}
    assert all(s.closed for side in ("rep", "customer") for s in h.live.sessions[side])


async def test_live_reconnect():
    h = Harness()
    await h.start()
    h.live.say("rep", "The Nova X 5G", complete=False)
    await until(lambda: h.events("transcript"))
    first = h.live.sessions["rep"][0]
    first.inbox.put_nowait(ConnectionError("socket dropped"))
    await until(lambda: len(h.live.sessions["rep"]) == 2)
    await until(lambda: [e["state"] for e in h.events("status")][-1:] == ["live"])
    h.live.say("rep", "is 39,999")
    await until(lambda: h.events("note"))
    await h.stop()

    states = [e["state"] for e in h.events("status")]
    assert states == ["live", "reconnecting", "live", "ended"]
    assert h.events("status")[1]["reason"] == "rep"
    assert first.closed and 0.2 in h.sleeps
    final = [e for e in h.events("transcript") if e["final"]][0]
    assert final["text"] == "The Nova X 5G is 39,999"  # transcript continued across reconnect
    assert len(h.live.sessions["customer"]) == 1  # the other side is unaffected


async def test_reconnect_buffers_last_2s_of_audio():
    gate = asyncio.Event()
    delays: list[float] = []

    async def gated_sleep(d):
        delays.append(d)
        await gate.wait()

    live = FakeLive(fail_connects=2)
    statuses: list[str] = []
    tr = LiveTranscriber("customer", settings, ["Nova X 5G"], lambda t: None, lambda: None,
                         statuses.append, connect=live("customer"), sleep=gated_sleep)
    task = asyncio.create_task(tr.run())
    await until(lambda: delays)
    chunks = [bytes([i]) * 1280 for i in range(75)]  # 75 x 40 ms = 3 s
    for c in chunks:
        await tr.send(c)
    gate.set()
    await until(lambda: live.sessions["customer"])
    s = live.sessions["customer"][0]
    await until(lambda: len(b"".join(s.audio)) >= 64000)
    await tr.close()
    await asyncio.wait_for(task, 1)

    assert delays == [0.2, 0.5]
    assert b"".join(s.audio) == b"".join(chunks[-50:])  # oldest dropped, last 2 s kept
    assert statuses == ["reconnecting", "live"]
    assert s.closed


async def test_customer_audio_never_forwarded():
    h = Harness()
    await h.start()
    rep_s, cust_s = h.live.sessions["rep"][0], h.live.sessions["customer"][0]
    cust_s.inbox.put_nowait(model_audio_msg())  # the model talks back: must be dropped
    rep_s.inbox.put_nowait(model_audio_msg())
    await h.session.on_audio(0, b"\x10" * 1280)
    await h.session.on_audio(1, b"\x11" * 1280)
    await h.session.on_audio(2, b"\x12" * 1280)
    await h.session.on_control({"type": "ask_end"})
    await h.session.on_audio(3, b"\x13" * 1280)  # not a client channel
    h.live.say("customer", "Is it in blue?")
    await until(lambda: h.events("turn_closed"))
    await h.stop()

    assert h.bytes_sent == []
    assert not any(b[:1] == b"\x03" for b in h.bytes_sent)
    assert rep_s.audio == [b"\x10" * 1280] and cust_s.audio == [b"\x11" * 1280]
    assert {e["type"] for e in h.sent} <= {"status", "transcript", "turn_closed"}


async def test_ask_audio_only_while_asking():
    h = Harness()
    manager = h.hub.subscribe("call-1")
    await h.start()
    try:
        await h.session.on_audio(2, b"before")
        await h.session.on_control({"type": "ask_start"})
        await h.session.on_audio(2, b"held")
        await until(lambda: h.live.sessions["ask"] and h.live.sessions["ask"][0].audio)
        ask = h.live.sessions["ask"][0]
        ask.inbox.put_nowait(model_audio_msg())
        await asyncio.sleep(0)
        assert h.bytes_sent == []

        await h.session.on_control({"type": "ask_end"})
        await h.session.on_audio(2, b"after release")
        ask.inbox.put_nowait(types.LiveServerMessage(server_content=types.LiveServerContent(
            output_transcription=types.Transcription(text="Seven days, unopened."))))
        ask.inbox.put_nowait(complete_msg())
        ask.inbox.put_nowait(model_audio_msg())
        await until(lambda: h.events("ask_done"))
        await h.session.on_audio(2, b"after answer")

        assert h.bytes_sent == [b"\x03" + b"\x01\x02" * 480]
        assert ask.audio == [b"held"] and ask.closed
        assert h.events("ask_transcript") == [{"type": "ask_transcript", "text": "Seven days, unopened."}]
        assert not h.events("transcript") and not h.logger.turns and not h.logger.checks
        assert not h.live.sessions["rep"][0].audio and not h.live.sessions["customer"][0].audio
        assert manager.empty()
    finally:
        await h.stop()


async def test_ask_answers_with_live_tool_responses_from_store_data():
    checker = FakeChecker()
    checker.tools = make_tools(MemoryStore.from_seed("data/seed"), lambda _: [])
    h = Harness(checker=checker)
    await h.start()
    try:
        await h.session.on_control({"type": "ask_start"})
        await h.session.on_audio(2, b"\x10\x00" * 640)
        await h.session.on_control({"type": "ask_end"})
        await until(lambda: h.live.sessions["ask"])
        ask = h.live.sessions["ask"][0]
        _, model, config = next(item for item in h.live.connects if item[0] == "ask")
        assert model == settings.live_model and config.output_audio_transcription is not None
        assert {tool.__name__ for tool in config.tools} >= {"get_product", "check_store_rules"}
        ask.inbox.put_nowait(types.LiveServerMessage(tool_call=types.LiveServerToolCall(function_calls=[
            types.FunctionCall(id="returns", name="check_store_rules",
                               args={"statement_type": "returns", "text": "Return window on the Nova X?"}),
        ])))
        # The model finishes the tool-request turn before starting its spoken-answer turn.
        ask.inbox.put_nowait(complete_msg())
        await until(lambda: ask.tool_responses)
        response, = ask.tool_responses
        assert response.id == "returns" and response.name == "check_store_rules"
        assert response.response["rules"][0]["text"] == "Returns within 7 days, box unopened"
        ask.inbox.put_nowait(model_audio_msg())
        ask.inbox.put_nowait(complete_msg())
        await until(lambda: h.events("ask_done"))
        assert h.events("ask_done") == [{"type": "ask_done", "reason": "complete"}]
        assert h.bytes_sent == [b"\x03" + b"\x01\x02" * 480]
    finally:
        await h.stop()


async def test_disconnect_closes_an_ask_waiting_for_an_answer():
    h = Harness()
    await h.start()
    await h.session.on_control({"type": "ask_start"})
    await h.session.on_audio(2, b"\x10\x00" * 640)
    await h.session.on_control({"type": "ask_end"})
    await until(lambda: h.live.sessions["ask"] and h.live.sessions["ask"][0].audio)
    await h.stop("disconnect")
    assert h.live.sessions["ask"][0].closed
    assert not h.bytes_sent and not h.events("ask_done") and not h.logger.turns


async def test_ask_open_failure_keeps_rep_audio_private_until_release():
    h = Harness(start_msg={**START, "mode": "live"})
    await h.start()
    try:
        h.live.fail_connects = 1
        await h.session.on_control({"type": "ask_start"})
        await until(lambda: h.events("ask_done"))
        assert h.events("ask_done") == [{"type": "ask_done", "reason": "error"}]
        await h.session.on_audio(0, b"\x01\x00" * 640)
        await h.session.on_control({"type": "ask_end"})
        await h.session.on_audio(0, b"\x02\x00" * 640)
        rep = h.live.sessions["rep"][0]
        await until(lambda: rep.audio and rep.audio[-1] == b"\x02\x00" * 640)
        assert rep.audio == [b"\x02\x00" * 640]
    finally:
        await h.stop()


async def test_incomplete_turn_is_joined_with_the_next():
    h = Harness()
    await h.start()
    h.live.say("rep", "The Nova X 5G is")
    await until(lambda: h.spotters[0].calls)
    h.live.say("rep", "39,999")
    await until(lambda: h.events("note"))
    await h.stop()

    turns = [c[0] for c in h.spotters[0].calls]
    assert [t.text for t in turns] == ["The Nova X 5G is", "The Nova X 5G is 39,999"]
    assert turns[1].joins == 1 and turns[1].id == "rep-t-002"
    assert [t.id for _, t in h.logger.turns] == ["rep-t-002"]  # the held part is not history
    assert h.spotters[0].calls[1][1] == []
    # the browser already has the held words under rep-t-001: the merged turn adds only new words
    finals = [(e["turn_id"], e["text"]) for e in h.events("transcript") if e["final"]]
    assert finals == [("rep-t-001", "The Nova X 5G is"), ("rep-t-002", "39,999")]
    # the note points at the merged turn (the one the statement came from)
    assert h.events("note")[0]["note"]["turn_id"] == "rep-t-002"


async def test_note_and_alert_carry_the_statement_turn_id():
    h = Harness()
    await h.start()
    h.live.say("rep", "Nova X 5G is 39,999")
    await until(lambda: h.events("note"))
    assert h.events("note")[0]["note"]["turn_id"] == "rep-t-001"
    h.clock.t += settings.alert_s
    await until(lambda: h.events("alert"))
    await h.stop()
    assert h.events("alert")[0]["note"]["turn_id"] == "rep-t-001"


# ------------------------------------------------------------- fix round 1: reconnect ceiling
def transcriber(live, side="rep", **kw):
    delays: list[float] = []

    async def sleep(d):
        delays.append(d)
        await asyncio.sleep(0)

    statuses: list[str] = []
    tr = LiveTranscriber(side, settings, ["Nova X 5G"], lambda t: None, lambda: None,
                         statuses.append, connect=live(side), sleep=sleep, **kw)
    return tr, delays, statuses


async def test_live_gives_up_after_5_failed_connects():
    live = FakeLive(fail_connects=100)
    tr, delays, statuses = transcriber(live)
    with pytest.raises(LiveFatalError):
        await asyncio.wait_for(tr.run(), 1)
    assert len(live.connects) == MAX_FAILURES == 5
    assert delays == [0.2, 0.5, 1.0, 1.0]  # ~2.7 s in real time
    assert statuses == ["reconnecting"]


async def test_live_gives_up_when_server_accepts_then_drops():
    live = FakeLive(prefill=lambda n: [ConnectionError("dropped at once")])
    tr, delays, _ = transcriber(live)
    with pytest.raises(LiveFatalError):
        await asyncio.wait_for(tr.run(), 1)
    assert len(live.sessions["rep"]) == 5 and all(s.closed for s in live.sessions["rep"])


async def test_live_client_error_is_fatal_at_once():
    live = FakeLive(fail_connects=1, error=lambda: genai_errors.ClientError(
        403, {"error": {"message": "permission denied", "status": "PERMISSION_DENIED"}}))
    tr, delays, statuses = transcriber(live)
    with pytest.raises(LiveFatalError):
        await asyncio.wait_for(tr.run(), 1)
    assert len(live.connects) == 1 and delays == [] and statuses == []


async def test_live_data_resets_the_failure_count():
    # 7 sessions in a row deliver a transcript and then drop: always worth reconnecting
    live = FakeLive(prefill=lambda n: [text_msg(f"part {n}"), ConnectionError("drop")]
                    if n < 7 else [])
    texts: list[str] = []
    tr = LiveTranscriber("rep", settings, [], texts.append, lambda: None, lambda s: None,
                         connect=live("rep"), sleep=lambda d: asyncio.sleep(0))
    task = asyncio.create_task(tr.run())
    await until(lambda: len(live.sessions["rep"]) == 8)
    await tr.close()
    await asyncio.wait_for(task, 1)  # ended by close(), not LiveFatalError
    assert texts == [f"part {n}" for n in range(7)]


async def test_call_ends_live_failed_when_transcription_is_hopeless():
    h = Harness(live=FakeLive(fail_connects=1000))
    h.task = asyncio.create_task(h.session.run())
    await asyncio.wait_for(h.task, 2)
    assert [(c, r) for c, r, _ in h.logger.finished] == [("call-1", "live_failed")]
    assert h.events("status")[-1] == {"type": "status", "state": "ended", "reason": "live_failed"}
    pending = [t for t in asyncio.all_tasks() if t is not asyncio.current_task() and not t.done()]
    assert pending == []


async def test_buffered_audio_is_sent_before_new_audio():
    gate = asyncio.Event()

    async def gated_sleep(d):
        await gate.wait()

    live = FakeLive(fail_connects=1, send_delay=0.002)
    tr = LiveTranscriber("rep", settings, [], lambda t: None, lambda: None, lambda s: None,
                         connect=live("rep"), sleep=gated_sleep)
    task = asyncio.create_task(tr.run())
    await until(lambda: live.connects)
    old = [bytes([i]) * 1280 for i in range(10)]
    for c in old:
        await tr.send(c)
    gate.set()
    await until(lambda: live.sessions["rep"])
    await tr.send(b"\xff" * 1280)  # arrives while the buffer is still being flushed
    s = live.sessions["rep"][0]
    await until(lambda: len(s.audio) == 11)
    await tr.close()
    await asyncio.wait_for(task, 1)
    assert s.audio == old + [b"\xff" * 1280]


# ------------------------------------------------------------- fix round 1: resilience
class FlakyDecider(Decider):
    def __init__(self, *a):
        super().__init__(*a)
        self.results = 0

    def on_result(self, check, t_spoken_end):
        self.results += 1
        if self.results == 1:
            raise RuntimeError("decider bug")
        return super().on_result(check, t_spoken_end)

    def tick(self):
        raise RuntimeError("tick bug")


async def test_decider_errors_do_not_end_the_call():
    h = Harness(decider=FlakyDecider)
    await h.start()
    h.live.say("rep", "Nova X 5G is 39,999")
    await until(lambda: len(h.checker.calls) == 1)
    await asyncio.sleep(0.02)  # the failing on_result and several failing ticks happen
    h.live.say("rep", "Again, 39,999 for the Nova X 5G")
    await until(lambda: h.events("note"))
    assert not h.task.done()
    await h.stop()
    assert h.events("note")[0]["note"]["id"] == "s-0002"
    assert h.logger.finished[0][1] == "user"


async def test_end_does_not_wait_on_a_half_open_live_socket(monkeypatch):
    monkeypatch.setattr(call_module, "CLOSE_TIMEOUT_S", 0.05)
    h = Harness(live=FakeLive(hang_close=True))
    await h.start()
    await asyncio.wait_for(h.stop("disconnect"), 1)
    assert [(c, r) for c, r, _ in h.logger.finished] == [("call-1", "disconnect")]

# ----------------------------------------------------------------------------- fixed_ids wiring
def _price(i, result, speaker="rep", pid="nova-x-5g"):
    stmt = Statement(id=f"s-{i:04d}", speaker=speaker, type="PRICE", text="The Nova X 5G is X",
                     details={"product_id": pid}, turn_id="rep-t-001", t_spoken_end=1000.0)
    chk = CheckResult(id=stmt.id, speaker=speaker, type="PRICE", text=stmt.text,
                      details=stmt.details, result=result, confidence=0.9, seriousness="HIGH")
    return stmt, chk


def _decide(h, i, result):
    stmt, chk = _price(i, result)
    h.session._decide(chk, stmt, {"turn_closed": 1000.0, "spotted": 1000.0})


async def test_fixing_check_passes_fixed_note_id():
    h = Harness()
    _decide(h, 1, "WRONG")
    _decide(h, 2, "CORRECT")
    assert [c[2] for c in h.logger.checks] == ["note", "fixed"]
    assert h.logger.fixed_ids == [None, ["s-0001"]]


async def test_one_correct_check_fixing_two_notes_passes_both_ids():
    h = Harness()
    _decide(h, 1, "WRONG")
    h.clock.t += settings.dedupe_s + 1  # outside the dedupe window: a second note is created
    _decide(h, 2, "WRONG")
    assert [c[2] for c in h.logger.checks] == ["note", "note"]
    _decide(h, 3, "CORRECT")
    assert h.logger.checks[-1][2] == "fixed"
    assert h.logger.fixed_ids[-1] == ["s-0001", "s-0002"]


async def test_seen_update_is_not_a_fixed_id():
    h = Harness()
    _decide(h, 1, "WRONG")
    await h.session.on_control({"type": "mark_seen", "note_id": "s-0001"})
    _decide(h, 2, "CORRECT")  # a seen note is no longer open, so nothing is fixed
    assert h.logger.checks[-1][2] == "quiet"
    assert h.logger.fixed_ids[-1] is None


async def test_mark_seen_from_manager():
    hub = ManagerHub()
    q = hub.subscribe("call-1")
    h = Harness(hub=hub)
    hub.register("call-1", h.session)
    await h.start()
    h.live.say("rep", "Nova X 5G is 39,999")
    await until(lambda: h.events("note"))

    # a manager socket can do nothing but mark_seen: end, junk and unknown ids are ignored
    await hub.manager_control("call-1", {"type": "end"})
    await hub.manager_control("call-1", {"type": "mark_seen", "note_id": "nope"})
    await hub.manager_control("call-1", {"type": "mark_seen", "note_id": ["s-0001"]})
    await hub.manager_control("call-1", {"type": "mark_seen"})
    await hub.manager_control("no-such-call", {"type": "mark_seen", "note_id": "s-0001"})
    assert not h.session.ended and h.events("note_update") == [] and q.empty()

    await hub.manager_control("call-1", {"type": "mark_seen", "note_id": "s-0001"})
    seen = {"type": "note_update", "note_id": "s-0001", "status": "seen"}
    await until(lambda: h.events("note_update"))
    assert h.events("note_update") == [seen]  # the rep socket
    assert await asyncio.wait_for(q.get(), 1) == seen  # the manager socket
    await h.stop()


def _client_error(code, status="RESOURCE_EXHAUSTED"):
    return genai_errors.ClientError(code, {"error": {"message": "x", "status": status}})


async def test_a_429_mid_call_after_data_reconnects_instead_of_ending_the_call():
    live = FakeLive(prefill=lambda n: [text_msg("hello"), _client_error(429)] if n == 0 else [])
    texts: list[str] = []
    tr = LiveTranscriber("rep", settings, [], texts.append, lambda: None, lambda s: None,
                         connect=live("rep"), sleep=lambda d: asyncio.sleep(0))
    task = asyncio.create_task(tr.run())
    await until(lambda: len(live.sessions["rep"]) == 2)  # reconnected
    await tr.close()
    await asyncio.wait_for(task, 1)
    assert texts == ["hello"]


async def test_any_client_error_after_data_is_retried_but_before_data_it_is_fatal():
    live = FakeLive(prefill=lambda n: [text_msg("hello"), _client_error(403, "PERMISSION_DENIED")] if n == 0 else [])
    tr = LiveTranscriber("rep", settings, [], lambda t: None, lambda: None, lambda s: None,
                         connect=live("rep"), sleep=lambda d: asyncio.sleep(0))
    task = asyncio.create_task(tr.run())
    await until(lambda: len(live.sessions["rep"]) == 2)
    await tr.close()
    await asyncio.wait_for(task, 1)
    first = FakeLive(fail_connects=1, error=lambda: _client_error(403, "PERMISSION_DENIED"))
    tr2, _, _ = transcriber(first)
    with pytest.raises(LiveFatalError):
        await asyncio.wait_for(tr2.run(), 1)


async def test_429_before_any_data_is_retried_up_to_the_ceiling():
    live = FakeLive(fail_connects=100, error=lambda: _client_error(429))
    tr, delays, _ = transcriber(live)
    with pytest.raises(LiveFatalError):
        await asyncio.wait_for(tr.run(), 1)
    assert len(live.connects) == MAX_FAILURES  # retried, then gave up as "no data", not at once


async def test_rep_speech_reserves_their_place_in_the_transcript_once_per_turn():
    h = Harness(start_msg={**START, "mode": "live"})
    await h.start()
    await h.session.on_audio(0, b"\x00" * 1280)  # silence: nothing to announce
    assert not [e for e in h.events("transcript") if e["side"] == "rep"]
    await h.session.on_audio(0, b"\x10" * 1280)  # speech
    await h.session.on_audio(0, b"\x10" * 1280)  # same turn: not announced again
    await h.stop()
    held = [e for e in h.events("transcript") if e["side"] == "rep"]
    assert held == [{"type": "transcript", "side": "rep", "turn_id": "rep-t-001", "text": "", "final": False}]


# ----------------------------------------------------------------------------- typed rep input (test hook)
class FakeTypedCustomer:
    def __init__(self):
        self.texts = []

    async def send_text(self, text):
        self.texts.append(text)


def _typed_harness(flag=True, customer=True):
    h = Harness(start_msg={**START, "mode": "live"})
    h.session.settings = settings.model_copy(update={"typed_rep_enabled": flag})
    h.session._customer = FakeTypedCustomer() if customer else None
    return h


def _drain(h):
    out = []
    while not h.session._outbox.empty():
        out.append(h.session._outbox.get_nowait())
    return out


async def test_rep_text_feeds_transcript_and_customer():
    h = _typed_harness()
    await h.session.on_control({"type": "rep_text", "text": "  It costs 9,990. "})
    finals = [e for e in _drain(h) if isinstance(e, dict) and e["type"] == "transcript"
              and e["side"] == "rep" and e["final"]]
    assert [e["text"] for e in finals] == ["It costs 9,990."]
    assert h.session._turns.qsize() == 1 and h.session._turns.get_nowait().text == "It costs 9,990."
    assert h.session._customer.texts == ["It costs 9,990."]


@pytest.mark.parametrize("flag,text,customer", [
    (False, "It costs 9,990.", True),
    (True, "   ", True),
    (True, "x" * 501, True),
    (True, "It costs 9,990.", False),
])
async def test_rep_text_ignored(flag, text, customer):
    h = _typed_harness(flag=flag, customer=customer)
    await h.session.on_control({"type": "rep_text", "text": text})
    assert _drain(h) == [] and h.session._turns.empty()
    if customer:
        assert h.session._customer.texts == []


def test_a_document_calls_decider_uses_the_documents_statement_types():
    """The decider is built with the store pack; on a document call it must dedupe by the document
    pack's key fields (the claim's topic), or every POLICY note shares one key and a second note
    on another topic within a minute is dropped (live: a non-answer after a warranty answer)."""
    class FakeKB:
        def pack_for(self, kb):
            return load_pack("document")

    class Doc:
        profile: dict = {}

    deps = CallDeps(spotter=FakeSpotter, spotter_for=lambda pack, hint: FakeSpotter(), checker=FakeChecker(),
                    decider_factory=lambda clock: Decider(PACK, settings, clock),
                    live_factory=FakeLive(), settings=settings, kb=FakeKB())

    async def nothing(_):
        pass

    session = CallSession("c-doc", {"type": "start", "mode": "kb", "lang": "en"}, nothing, nothing, deps, kb=Doc())
    assert session._decider.kb is True
    assert session._decider.pack.statement_types["POLICY"].key_fields == ["product_id", "topic"]
    store = CallSession("c-store", START, nothing, nothing, deps)
    assert store._decider.pack is PACK
