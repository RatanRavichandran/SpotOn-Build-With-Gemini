"""CallSession + LiveTranscriber tests with fake Live sessions, spotter and checker."""
import asyncio
from contextlib import asynccontextmanager

from google.genai import types

from agents.checker.agent import CallContext
from backend.call import CallDeps, CallSession, ManagerHub
from backend.decide import Decider
from backend.live_session import LiveTranscriber, SYSTEM_INSTRUCTION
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

    def __init__(self):
        self.inbox: asyncio.Queue = asyncio.Queue()
        self.audio: list[bytes] = []
        self.closed = False

    async def send_realtime_input(self, *, audio=None, **_):
        if self.closed:
            raise ConnectionError("session closed")
        self.audio.append(audio.data)
        assert audio.mime_type == "audio/pcm;rate=16000"

    async def receive(self):
        while True:
            item = await self.inbox.get()
            if isinstance(item, BaseException):
                raise item
            yield item
            if item.server_content and item.server_content.turn_complete:
                return

    async def close(self):
        if not self.closed:
            self.closed = True
            self.inbox.put_nowait(ConnectionError("closed"))  # a real close wakes recv()


class FakeLive:
    """live_factory(side) -> connect(model=, config=) async context manager."""

    def __init__(self, fail_connects: int = 0):
        self.sessions: dict[str, list[FakeLiveSession]] = {"rep": [], "customer": []}
        self.connects: list[tuple[str, str, types.LiveConnectConfig]] = []
        self.fail_connects = fail_connects

    def __call__(self, side):
        @asynccontextmanager
        async def connect(*, model, config):
            self.connects.append((side, model, config))
            if self.fail_connects:
                self.fail_connects -= 1
                raise ConnectionError("connect refused")
            s = FakeLiveSession()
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

    def start_call(self, call_id, start_msg):
        self.started.append((call_id, start_msg))

    def log_turn(self, call_id, turn):
        self.turns.append((call_id, turn))

    def log_check(self, call_id, check, action, latency_ms, note_color):
        self.checks.append((call_id, check.id, action, note_color))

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
    def __init__(self, *, checker=None, after_call=None, hub=None, live=None):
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
            decider_factory=lambda clock: Decider(PACK, settings, clock),
            logger=self.logger, after_call=after_call, live_factory=self.live,
            settings=settings, vocab=PACK.vocab, hub=self.hub)
        self.session = CallSession("call-1", START, self.send_json, self.send_bytes, deps,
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
    assert set(note["timings"]) == {"turn_closed", "spotted", "checked", "pushed"}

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
    await h.session.on_control({"type": "ask_start"})  # ask is not implemented yet: no crash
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