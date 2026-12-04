import asyncio
import json
import time
from types import SimpleNamespace
from uuid import uuid4

from fastapi.testclient import TestClient

from agents.checker.store import MemoryStore
from backend.after_call_client import AfterCallClient
from backend.log import CallLogger
from backend.main import create_app
from tests.test_call import Harness, START, until


async def test_end_summarizes_final_replay_record_and_uses_logged_counts():
    store = MemoryStore()

    class Engine:
        async def async_create_session(self, *, user_id, state):
            assert state == {"call_id": user_id}
            assert store.get("calls", user_id)["status"] == "ended"
            return {"id": "session"}

        async def async_stream_query(self, *, user_id, session_id, message):
            assert session_id == "session" and user_id in message
            yield {"content": {"role": "user", "parts": [{"text": "{ignored tool event}"}]}}
            yield {"partial": True, "content": {"role": "model", "parts": [{"text": "{"}]}}
            output = {"summary": "The rep quoted a price that needs to be checked.",
                      "checked": 500, "fixed": 10, "open": ["Correct the quoted price"],
                      "drafts": [{"kind": "crm_note", "title": "CRM note", "body": "Confirm the current price."}]}
            yield {"content": {"role": "model", "parts": [{"text": json.dumps(output)}]}}

    h = Harness(after_call=AfterCallClient(load_engine=Engine).summarize)
    h.session.deps.logger = CallLogger(store, lambda *_: None)
    await h.start()
    h.live.say("rep", "The Nova X 5G is 39,999")
    await until(lambda: h.events("note"))
    started = time.monotonic()
    await asyncio.wait_for(h.stop(), 1)
    assert time.monotonic() - started < 1
    assert [ev["type"] for ev in h.sent[-2:]] == ["status", "summary"]
    summary = h.events("summary")[0]["summary"]
    assert summary["summary"] == "The rep quoted a price that needs to be checked."
    assert (summary["checked"], summary["fixed"], summary["open"]) == (1, 0, ["Correct the quoted price"])
    assert [draft["kind"] for draft in summary["drafts"]] == ["crm_note", "review_case", "follow_up"]


async def test_end_falls_back_to_logger_counts_when_engine_stalls(monkeypatch):
    monkeypatch.setattr("backend.call.AFTER_CALL_TIMEOUT_S", 0.15, raising=False)
    called = asyncio.Event()

    async def stalled_engine(_):
        called.set()
        await asyncio.sleep(30)

    h = Harness(after_call=stalled_engine, start_msg={**START, "mode": "replay"})
    h.session.deps.logger = CallLogger(MemoryStore(), lambda *_: None)
    await h.start()
    h.live.say("rep", "The Nova X 5G is 39,999")
    await until(lambda: h.events("note"))
    started = time.monotonic()
    await asyncio.wait_for(h.stop(), 0.5)
    assert called.is_set()
    assert time.monotonic() - started < 0.5
    assert [ev["type"] for ev in h.sent[-2:]] == ["status", "summary"]
    summary = h.events("summary")[0]["summary"]
    assert (summary["checked"], summary["fixed"], len(summary["open"])) == (1, 0, 1)
    assert {draft["kind"] for draft in summary["drafts"]} == {"crm_note", "review_case", "follow_up"}


async def test_end_keeps_budget_for_terminal_events_when_outbox_send_stalls(monkeypatch):
    monkeypatch.setattr("backend.call.AFTER_CALL_TIMEOUT_S", 0.2)

    async def send(event):
        if event["type"] == "note":
            await asyncio.Event().wait()
        h.sent.append(event)

    async def unavailable(_):
        return None

    h = Harness(after_call=unavailable)
    h.session.send_json = send
    h.session._outbox.put_nowait({"type": "note"})
    await asyncio.wait_for(h.session.end("user"), 0.45)
    assert [event["type"] for event in h.sent] == ["status", "summary"]


async def test_end_keeps_budget_when_a_cancelled_worker_delays_cleanup(monkeypatch):
    monkeypatch.setattr("backend.call.AFTER_CALL_TIMEOUT_S", 0.2)
    h = Harness(after_call=lambda _: asyncio.sleep(0))
    await h.start()
    running, release = asyncio.Event(), asyncio.Event()

    async def slow_cleanup():
        try:
            running.set()
            await asyncio.Event().wait()
        finally:
            await release.wait()

    h.session._spawn(slow_cleanup())
    await running.wait()
    try:
        await asyncio.wait_for(h.session.end("user"), 0.45)
        assert [event["type"] for event in h.sent[-2:]] == ["status", "summary"]
    finally:
        release.set()
        await h.task


def test_agent_tool_reads_only_its_own_completed_call_and_omits_private_transcript(monkeypatch):
    from agents.after_call import agent

    call_id, other_id = str(uuid4()), str(uuid4())
    store = MemoryStore()
    store.put("calls", call_id, {"status": "ended", "source": "talk", "checked": 3,
                                 "transcript": [{"text": "Private words."}]})
    store.put("calls", other_id, {"status": "ended", "source": "replay", "checked": 8,
                                  "transcript": [{"text": "A different call."}]})
    monkeypatch.setattr(agent, "_store", lambda: store)
    context = SimpleNamespace(state={"call_id": call_id})
    assert agent.get_call(call_id, context) == {"checked": 3}
    assert agent.get_call(other_id, context) == {"status": "unavailable"}


def test_approval_requires_rep_capability_and_persists_edited_body():
    h = Harness(start_msg={**START, "mode": "talk"})
    deps = h.session.deps
    store = MemoryStore()
    deps.logger = CallLogger(store, lambda *_: None)
    deps.action_store = store
    s = deps.settings.model_copy(update={"allowed_origin": "https://spot-on.example"})

    def factory(hub):
        deps.hub = hub
        return deps

    origin = {"Origin": s.allowed_origin}
    with TestClient(create_app(s, factory)) as client:
        with client.websocket_connect("/ws/manager/c1", headers=origin) as manager:
            with client.websocket_connect("/ws/call/c1", headers=origin) as rep:
                rep.send_json(h.session.start_msg)
                assert rep.receive_json()["state"] == "live"
                rep.send_json({"type": "end"})
                assert rep.receive_json()["state"] == "ended"
                event = rep.receive_json()
                manager_event = manager.receive_json()
        assert event["type"] == "summary" and manager_event["type"] == "summary"
        assert "action" not in manager_event
        call_id, token = event["action"]["call_id"], event["action"]["token"]
        assert call_id != "c1"
        path = f"/api/actions/{call_id}/follow_up"
        assert client.post(path, headers=origin, json={}).status_code == 404
        headers = {**origin, "Authorization": f"Bearer {token}"}
        assert client.post(path, headers={**headers, "Origin": "https://other.example"}, json={}).status_code == 403
        response = client.post(path, headers=headers, json={"body": "I will confirm availability tomorrow."})
        assert response.json() == {"status": "approved"}
    record = store.get("actions", f"{call_id}:follow_up")
    assert record["status"] == "approved"
    assert record["body"] == "I will confirm availability tomorrow."
    assert record["edited"] is True


async def test_warm_loads_the_engine_once_and_swallows_failures():
    loads = []

    def load():
        loads.append(1)
        return object()

    client = AfterCallClient(load_engine=load)
    await client.warm()
    await client.warm()
    assert loads == [1] and client.engine is not None

    def broken():
        raise RuntimeError("no engine")

    await AfterCallClient(load_engine=broken).warm()  # must not raise: the summary has a fallback
