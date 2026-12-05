"""Upload endpoints, the per-IP limit, and a document call with the AI customer (all fakes)."""
import asyncio
import logging
import time
from contextlib import asynccontextmanager

import pytest
from fastapi.testclient import TestClient
from google.genai import types

from backend.call import CallDeps
from backend.customer import Customer
from backend.decide import Decider
from backend.main import create_app
from config.pack import load_pack
from config.settings import settings
from tests.kb_helpers import UNIQUE, make_pdf, make_service
from tests.test_call import FakeChecker, FakeLive, FakeSpotter, RecordingLogger, complete_msg, model_audio_msg

ORIGIN = "https://spot-on.example"
HEAD = {"origin": ORIGIN, "content-type": "application/pdf"}


class KBApp:
    def __init__(self, **upd):
        self.kb = make_service()
        self.live = FakeLive()
        self.logger = RecordingLogger()
        self.checker = FakeChecker()
        s = settings.model_copy(update={"allowed_origin": ORIGIN, "kb_uploads_per_ip_day": 5, **upd})
        self.customers: list = []

        def make_customer(kb, lang, cb):
            c = Customer(s, kb, lang, connect=self.live("customer"), on_audio=cb["audio"], on_text=cb["text"],
                         on_turn_done=cb["turn_done"], on_event=cb["event"])
            self.customers.append(c)
            return c

        def deps(hub):
            return CallDeps(spotter=FakeSpotter, spotter_for=lambda pack, hint: FakeSpotter(),
                            checker=self.checker, kb=self.kb, customer_factory=make_customer,
                            decider_factory=lambda clock: Decider(load_pack("electronics"), s, clock),
                            logger=self.logger, live_factory=self.live, settings=s, hub=hub)

        self.client = TestClient(create_app(s, deps))


@pytest.fixture
def a():
    app = KBApp()
    with app.client:
        yield app


def upload(a, data=None, **headers):
    return a.client.post("/api/kb", content=make_pdf() if data is None else data, headers={**HEAD, **headers})


def test_upload_returns_a_summary_and_the_key_once(a):
    r = upload(a)
    assert r.status_code == 200
    body = r.json()
    assert len(body["kb_id"]) == 22 and body["pages"] == 3 and body["sample_questions"]
    assert "chunks" not in body and "questions" not in body


@pytest.mark.parametrize("kwargs,status,code", [
    ({"data": b"GIF89a" + b"x" * 500}, 400, None),
    ({"content-type": "text/html"}, 415, "not_pdf"),
    ({"origin": "https://evil.example"}, 403, None),
])
def test_upload_refusals(a, kwargs, status, code):
    r = upload(a, **kwargs)
    assert r.status_code in (status, 415)
    if code:
        assert r.json()["detail"]["code"] == code


def test_a_pdf_that_is_not_a_pdf_is_refused_by_its_bytes(a):
    r = upload(a, data=b"<html>" + b"x" * 400)
    assert r.status_code == 415 and r.json()["detail"]["code"] == "not_pdf"


def test_fifth_upload_works_and_the_sixth_is_refused(a):
    for _ in range(5):
        assert upload(a).status_code == 200
    r = upload(a)
    assert r.status_code == 429 and r.json()["detail"]["code"] == "rate_limited"


def test_upload_limit_is_per_address(a):
    for _ in range(5):
        upload(a, **{"x-forwarded-for": "1.1.1.1"})
    assert upload(a, **{"x-forwarded-for": "1.1.1.1"}).status_code == 429
    assert upload(a, **{"x-forwarded-for": "2.2.2.2"}).status_code == 200


def test_oversize_body_is_refused():
    app = KBApp(kb_max_bytes=2000)
    with app.client:
        assert upload(app, data=make_pdf() + b"0" * 3000).status_code == 413


def test_forget_needs_the_key_in_the_header_and_deletes(a):
    kb_id = upload(a).json()["kb_id"]
    assert a.client.post("/api/kb/forget", headers={"origin": ORIGIN}).status_code == 404
    assert a.client.post("/api/kb/forget", headers={"origin": ORIGIN, "authorization": "Bearer " + "A" * 22}).status_code == 404
    assert a.client.post("/api/kb/forget", headers={"origin": ORIGIN, "authorization": f"Bearer {kb_id}"}).status_code == 200
    assert a.client.post("/api/kb/forget", headers={"origin": ORIGIN, "authorization": f"Bearer {kb_id}"}).status_code == 404
    assert a.kb.store.query("kb_chunks") == []


def test_samples_list_is_public_but_uploads_are_never_listed(a):
    asyncio.run(a.kb.ingest_sample("sample-guide", make_pdf()))
    upload(a)
    rows = a.client.get("/api/kb/samples", headers={"origin": ORIGIN}).json()["samples"]
    assert [r["kb_id"] for r in rows] == ["sample-guide"]


def test_a_call_with_an_unknown_document_is_refused_like_an_expired_one(a):
    with a.client.websocket_connect("/ws/call/c1") as ws:
        ws.send_json({"type": "start", "mode": "kb", "kb_id": "A" * 22, "lang": "en"})
        assert ws.receive_json() == {"type": "status", "state": "ended", "reason": "kb_unavailable"}


def test_a_document_call_checks_with_the_document_and_the_ai_customer_speaks(a, caplog):
    kb_id = upload(a).json()["kb_id"]
    with caplog.at_level(logging.DEBUG), a.client.websocket_connect("/ws/call/c2") as ws:
        ws.send_json({"type": "start", "mode": "kb", "kb_id": kb_id, "lang": "en"})
        assert ws.receive_json()["state"] == "live"
        deadline = time.monotonic() + 2
        while not a.live.sessions["customer"] and time.monotonic() < deadline:
            time.sleep(0.01)
        cust = a.live.sessions["customer"][0]
        cfg = a.live.connects[-1][2]
        assert "What is the Cove premium?" in cfg.system_instruction and "Acme Health" in cfg.system_instruction
        assert UNIQUE not in str(cfg.system_instruction)  # the customer never sees the document text
        # a one-word answer ("Yeah.") must be heard and accepted, not asked for again
        assert "NEXT question" in str(cfg.system_instruction)
        vad = cfg.realtime_input_config.automatic_activity_detection
        assert vad.start_of_speech_sensitivity == types.StartSensitivity.START_SENSITIVITY_HIGH
        assert vad.prefix_padding_ms == 300
        cust.inbox.put_nowait(model_audio_msg())
        cust.inbox.put_nowait(_out("What is the Cove premium?"))
        cust.inbox.put_nowait(complete_msg())
        seen = []
        while time.monotonic() < deadline + 2:
            msg = ws.receive()
            if msg.get("bytes"):
                seen.append(("audio", msg["bytes"][0]))
            elif msg.get("text") and '"customer"' in msg["text"] and "Cove premium" in msg["text"]:
                seen.append(("text", None))
            if len(seen) >= 2:
                break
        assert ("audio", 4) in seen and ("text", None) in seen
        ws.send_bytes(b"\x00" + b"\x01\x02" * 100)  # the rep speaks: both the transcriber and the customer hear it
        time.sleep(0.2)
        assert cust.audio and a.live.sessions["rep"][0].audio
        assert not a.live.sessions["customer"][1:]  # the customer side runs no transcriber
        ws.send_json({"type": "end"})
    assert kb_id not in caplog.text and UNIQUE not in caplog.text
    assert a.logger.started[-1][1].get("kb_id") is None  # the key never reaches the logger


def _out(text):
    from google.genai import types
    return types.LiveServerMessage(server_content=types.LiveServerContent(
        output_transcription=types.Transcription(text=text)))


def test_the_customer_failing_to_start_hands_the_questions_to_the_page():
    app = KBApp()
    app.live = FakeLive(fail_connects=5)
    with app.client:
        kb_id = upload(app).json()["kb_id"]
        with app.client.websocket_connect("/ws/call/c3") as ws:
            ws.send_json({"type": "start", "mode": "kb", "kb_id": kb_id, "lang": "en"})
            events = []
            for _ in range(10):
                ev = ws.receive_json()
                events.append(ev)
                if ev.get("type") == "customer" and ev.get("state") == "unavailable":
                    break
            assert events[-1]["questions"][0] == "What is the Cove premium?"


def test_a_sentence_spoken_in_bursts_stays_in_one_customer_turn(a):
    """Gaps between transcription bursts must not split the AI customer's sentence into several turns."""
    kb_id = upload(a).json()["kb_id"]
    with a.client.websocket_connect("/ws/call/c4") as ws:
        ws.send_json({"type": "start", "mode": "kb", "kb_id": kb_id, "lang": "en"})
        assert ws.receive_json()["state"] == "live"
        deadline = time.monotonic() + 2
        while not a.live.sessions["customer"] and time.monotonic() < deadline:
            time.sleep(0.01)
        cust = a.live.sessions["customer"][0]
        cust.inbox.put_nowait(_out("Hi, I wanted to ask"))
        time.sleep(settings.turn_silence_ms / 1000 + 0.4)  # longer than the rep-side silence rule
        cust.inbox.put_nowait(_out("about the Cove premium."))
        cust.inbox.put_nowait(complete_msg())
        events = []
        while time.monotonic() < deadline + 5:
            ev = ws.receive_json()
            if ev.get("type") == "transcript":
                events.append(ev)
                if ev["final"]:
                    break
        assert len({e["turn_id"] for e in events}) == 1
        assert events[-1]["text"] == "Hi, I wanted to ask about the Cove premium."
        ws.send_json({"type": "end"})
