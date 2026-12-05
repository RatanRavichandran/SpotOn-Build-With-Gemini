"""WebSocket API tests: TestClient with fake deps (no network, no credentials)."""
import asyncio
import time

import pytest
from fastapi.testclient import TestClient
from starlette.websockets import WebSocketDisconnect

from backend.call import CallDeps
from backend.decide import Decider
from backend.main import catalog_hint, create_app
from backend.models import AfterCall
from config.settings import settings
from tests.test_call import PACK, START, FakeChecker, FakeLive, FakeSpotter, RecordingLogger

ORIGIN = "https://spot-on.example"


def _hang_up_when_handler_returns(app):
    """Like uvicorn: once a WebSocket handler returns, the connection is gone and later sends fail.
    (TestClient keeps the streams open after the handler returns, which hides that.)"""
    async def asgi(scope, receive, send):
        if scope["type"] != "websocket":
            return await app(scope, receive, send)
        gone = False

        async def guarded_send(message):
            if gone:
                raise RuntimeError("the connection was closed when the handler returned")
            await send(message)

        try:
            await app(scope, receive, guarded_send)
        finally:
            gone = True
            await send({"type": "websocket.close", "code": 1006})
    return asgi


class App:
    def __init__(self, after_call_delay_s: float = 0.0, hang_up_on_return: bool = False, **settings_update):
        self.live = FakeLive()
        self.logger = RecordingLogger()
        self.summary = AfterCall(summary="ok", checked=0, fixed=0, open=[], drafts=[])
        s = settings.model_copy(update={"allowed_origin": ORIGIN, "alert_s": 1, **settings_update})

        async def after_call(call_id):
            if after_call_delay_s:
                await asyncio.sleep(after_call_delay_s)
            return self.summary

        def deps(hub):
            return CallDeps(spotter=FakeSpotter, checker=FakeChecker(),
                            decider_factory=lambda clock: Decider(PACK, s, clock),
                            logger=self.logger, after_call=after_call, live_factory=self.live,
                            settings=s, vocab=PACK.vocab, hub=hub)

        app = create_app(s, deps)
        self.client = TestClient(_hang_up_when_handler_returns(app) if hang_up_on_return else app)

    def wait_finished(self):
        deadline = time.monotonic() + 2
        while not self.logger.finished and time.monotonic() < deadline:
            time.sleep(0.01)
        return self.logger.finished


@pytest.fixture
def a():
    app = App()
    with app.client:  # one event loop (portal) shared by every socket, as in production
        yield app


def test_importing_main_is_offline():
    import backend.main

    assert backend.main.app is not None  # real deps are only built on the first call


def test_health_is_the_probe_and_healthz_stays_as_an_alias(a):
    assert a.client.get("/health").json() == {"ok": True}
    assert a.client.get("/healthz").json() == {"ok": True}


def test_healthz_and_cors(a):
    r = a.client.get("/healthz", headers={"origin": ORIGIN})
    assert r.json() == {"ok": True}
    assert r.headers["access-control-allow-origin"] == ORIGIN
    r = a.client.get("/healthz", headers={"origin": "https://evil.example"})
    assert "access-control-allow-origin" not in r.headers


@pytest.mark.parametrize("path", ["/ws/call/c1", "/ws/manager/c1"])
def test_websocket_rejects_foreign_origin(a, path):
    with pytest.raises(WebSocketDisconnect) as e:
        with a.client.websocket_connect(path, headers={"origin": "https://evil.example"}):
            pass
    assert e.value.code == 1008


def test_public_audio_cannot_set_a_curated_source(a):
    with a.client.websocket_connect("/ws/call/c1") as ws:
        ws.send_json({**START, "source": "test"})
        assert ws.receive_json()["state"] == "live"
        ws.send_json({"type": "end"})
        assert ws.receive_json()["state"] == "ended"
    assert a.logger.started[0][1]["mode"] == "replay"
    assert "source" not in a.logger.started[0][1]


def _source_after_start(token_on_server, sent_token):
    app = App(test_harness_token=token_on_server)
    with app.client:
        with app.client.websocket_connect("/ws/call/c1") as ws:
            ws.send_json({**START, "source": "test", "source_token": sent_token})
            assert ws.receive_json()["state"] == "live"
            ws.send_json({"type": "end"})
            assert ws.receive_json()["state"] == "ended"
    return app.logger.started[0][1]


def test_the_test_harness_can_set_the_test_source_with_the_shared_token():
    start = _source_after_start("harness-secret-value", "harness-secret-value")
    assert start["source"] == "test" and "source_token" not in start


@pytest.mark.parametrize("server,sent", [("", ""), ("", "x"), ("harness-secret-value", "wrong"), ("harness-secret-value", "")])
def test_a_wrong_or_missing_harness_token_never_sets_a_source(server, sent):
    start = _source_after_start(server, sent)
    assert "source" not in start and "source_token" not in start


def test_call_end_message_ends_call_and_summary_reaches_manager(a):
    with a.client.websocket_connect("/ws/manager/c1", headers={"origin": ORIGIN}) as mgr:
        with a.client.websocket_connect("/ws/call/c1", headers={"origin": ORIGIN}) as ws:
            ws.send_json(START)
            assert ws.receive_json() == {"type": "status", "state": "live", "reason": None}
            ws.send_bytes(b"\x00" + b"\x01" * 1280)
            ws.send_bytes(b"\x01" + b"\x02" * 1280)
            deadline = time.monotonic() + 2
            while time.monotonic() < deadline and not (
                    a.live.sessions["rep"] and a.live.sessions["rep"][0].audio
                    and a.live.sessions["customer"] and a.live.sessions["customer"][0].audio):
                time.sleep(0.01)
            ws.send_json({"type": "end"})
            assert ws.receive_json() == {"type": "status", "state": "ended", "reason": "user"}
            assert ws.receive_json()["type"] == "summary"
        assert mgr.receive_json() == {"type": "summary",
                                      "summary": a.summary.model_dump(by_alias=True)}
    assert a.live.sessions["rep"][0].audio == [b"\x01" * 1280]
    assert a.live.sessions["customer"][0].audio == [b"\x02" * 1280]
    assert [(c, r) for c, r, _ in a.logger.finished] == [("c1", "user")]


def test_call_that_hits_the_cap_still_sends_status_and_summary_while_audio_flows():
    # Found in e2e testing: at the time limit the rep's page said "Lost the connection" and got no
    # summary, because the socket handler stopped as soon as the call was marked ended (on the next
    # audio frame) and the socket was torn down while the session was still sending its last events.
    app = App(call_cap_s=0.3, after_call_delay_s=0.3, hang_up_on_return=True)  # the summary takes a moment, as the agent does
    with app.client:
        with app.client.websocket_connect("/ws/call/cap1", headers={"origin": ORIGIN}) as ws:
            ws.send_json(START)
            assert ws.receive_json()["state"] == "live"
            events = []
            deadline = time.monotonic() + 5
            while time.monotonic() < deadline and not any(e.get("type") == "summary" for e in events):
                ws.send_bytes(b"\x00" + b"\x01" * 1280)  # the mic keeps streaming, as in the browser
                try:
                    events.append(ws.receive_json())
                except WebSocketDisconnect:
                    break
    assert {"type": "status", "state": "ended", "reason": "cap"} in events
    assert any(e.get("type") == "summary" for e in events), events


def test_socket_close_ends_call_as_disconnect(a):
    with a.client.websocket_connect("/ws/call/c2") as ws:  # no Origin header: allowed
        ws.send_json(START)
        assert ws.receive_json()["state"] == "live"
    assert [(c, r) for c, r, _ in a.wait_finished()] == [("c2", "disconnect")]
    assert all(s.closed for side in ("rep", "customer") for s in a.live.sessions[side])


def test_duplicate_rep_socket_leaves_the_incumbent_registered(a):
    with a.client.websocket_connect("/ws/call/same") as original:
        original.send_json(START)
        assert original.receive_json()["state"] == "live"
        incumbent = a.client.app.state.hub.session("same")
        with a.client.websocket_connect("/ws/call/same") as duplicate:
            duplicate.send_json(START)
            with pytest.raises(WebSocketDisconnect) as err:
                duplicate.receive_json()
            assert err.value.code == 1008
        assert a.client.app.state.hub.session("same") is incumbent
        original.send_json({"type": "end"})
        assert original.receive_json()["state"] == "ended"
        assert original.receive_json()["type"] == "summary"


def test_catalog_hint_lists_store_products():
    products = [{"id": "p-1", "name": "Phone One"}, {"id": "p-2", "name": "Tab Two"}]
    assert catalog_hint(products) == "Product ids: p-1 (Phone One), p-2 (Tab Two)."


def test_shutdown_flushes_logger():
    app = App()
    flushed = []
    app.logger.flush = lambda timeout=10.0: flushed.append(timeout)
    with app.client as c:
        with c.websocket_connect("/ws/call/c1", headers={"origin": ORIGIN}) as ws:
            ws.send_text('{"type": "start"}')
            ws.send_text('{"type": "end"}')
            app.wait_finished()
    assert flushed == [5.0]


def test_mark_seen_on_manager_socket_reaches_rep_and_manager(a):
    with a.client.websocket_connect("/ws/manager/c3", headers={"origin": ORIGIN}) as mgr:
        with a.client.websocket_connect("/ws/call/c3", headers={"origin": ORIGIN}) as ws:
            ws.send_json(START)
            assert ws.receive_json()["state"] == "live"
            deadline = time.monotonic() + 2
            while time.monotonic() < deadline and not (
                    a.live.sessions["rep"] and a.live.sessions["customer"]):
                time.sleep(0.01)
            a.live.say("rep", "Nova X 5G is 39,999")
            kinds = []
            while "alert" not in kinds:  # alert_s is 1 s in this app
                ev = ws.receive_json()
                kinds.append(ev["type"])
            assert mgr.receive_json()["type"] == "alert"
            mgr.send_bytes(b"\x00junk")  # ignored, does not break the socket
            mgr.send_text("not json")
            mgr.send_json({"type": "end"})  # a manager cannot end the call
            mgr.send_json({"type": "mark_seen", "note_id": "unknown"})
            mgr.send_json({"type": "mark_seen", "note_id": "s-0001"})
            seen = {"type": "note_update", "note_id": "s-0001", "status": "seen"}
            assert ws.receive_json() == seen  # the end and unknown id did nothing before this
            assert mgr.receive_json() == seen


def test_manager_socket_survives_a_deeply_nested_frame(a):
    with a.client.websocket_connect("/ws/manager/c4", headers={"origin": ORIGIN}) as mgr:
        mgr.send_text("[" * 100000)  # json raises RecursionError, which is not a ValueError
        mgr.send_json({"type": "mark_seen", "note_id": "x"})
        with a.client.websocket_connect("/ws/call/c4", headers={"origin": ORIGIN}) as ws:
            ws.send_json(START)
            assert ws.receive_json()["state"] == "live"
            ws.send_json({"type": "end"})
            assert ws.receive_json()["state"] == "ended"
            assert ws.receive_json()["type"] == "summary"
        assert mgr.receive_json()["type"] == "summary"  # still subscribed and writing
