import asyncio
import re
from datetime import UTC, datetime
from types import SimpleNamespace
from uuid import uuid4

import pytest
from fastapi.testclient import TestClient

ORIGIN = "https://spot-on.example"


@pytest.fixture
def analyst(monkeypatch):
    from agents.call_analyst import agent

    monkeypatch.setattr(agent.settings, "project", "trusted-project")
    return agent


@pytest.mark.parametrize("sql", [
    "DELETE FROM spot_on.statements WHERE TRUE",
    "DROP TABLE spot_on.calls",
    "SELECT call_id FROM spot_on.calls; SELECT call_id FROM spot_on.statements",
])
def test_rejects_non_select(analyst, sql):
    with pytest.raises(ValueError):
        analyst.prepare_query(sql)


@pytest.mark.parametrize("table", [
    "other.calls", "other_project.spot_on.calls", "spot_on.unknown", "calls",
])
def test_rejects_other_dataset(analyst, table):
    with pytest.raises(ValueError):
        analyst.prepare_query(f"SELECT call_id FROM {table}")


def test_masks_talk_text_before_aggregation_and_filtering(analyst):
    query = analyst.prepare_query(
        "SELECT MAX(s.text) FROM spot_on.statements s WHERE s.text IS NOT NULL"
    )
    assert re.search(
        r"FROM \(SELECT .*CASE WHEN source = 'test' THEN .*text.* ELSE CAST\(NULL AS STRING\) END AS text",
        " ".join(query.split()),
    )
    assert "`trusted-project.spot_on.statements`" in query
    assert re.search(r"\) AS s WHERE NOT s.text IS NULL LIMIT 200$", " ".join(query.split()))


def test_wildcard_expands_only_the_safe_projection(analyst):
    query = analyst.prepare_query("SELECT s.* FROM `spot_on.statements` s LIMIT 500")
    assert query.startswith("SELECT s.* FROM (SELECT call_id,")
    assert "source_record" not in query
    assert query.endswith("LIMIT 200")


def test_keeps_a_tighter_limit_and_runs_bounded_bigquery_job(analyst, monkeypatch):
    def query(sql, **kwargs):
        assert sql.endswith("LIMIT 12")
        assert 0 < kwargs["job_config"].maximum_bytes_billed <= 100 * 1024**2
        assert int(kwargs["job_config"].job_timeout_ms) > 0
        assert kwargs["job_config"].use_legacy_sql is False
        return SimpleNamespace(result=lambda **opts: [
            {"call_id": "test-en-01", "ts": datetime(2026, 12, 4, tzinfo=UTC)}
        ])

    monkeypatch.setattr(analyst, "_client", lambda: SimpleNamespace(query=query))
    assert analyst.run_query("SELECT call_id, ts FROM spot_on.calls LIMIT 12") == [
        {"call_id": "test-en-01", "ts": "2026-12-04T00:00:00+00:00"}
    ]


@pytest.mark.parametrize("sql", [
    "SELECT * FROM `spot_on.calls*`",
    "SELECT * FROM `spot_on.calls$20261204`",
    "SELECT * FROM spot_on.calls FOR SYSTEM_TIME AS OF CURRENT_TIMESTAMP()",
    "SELECT (SELECT COUNT(*) FROM spot_on.calls) FROM spot_on.statements",
    "SELECT * FROM UNNEST([1, 2, 3])",
    "SELECT * REPLACE ('other' AS source) FROM spot_on.calls",
])
def test_accepts_only_the_supported_query_grammar(analyst, sql):
    with pytest.raises(ValueError):
        analyst.prepare_query(sql)


def test_statements_support_linking_a_fix_to_each_note(analyst):
    sql = (
        "SELECT COUNT(DISTINCT n.statement_id) FROM spot_on.statements n "
        "JOIN spot_on.statements f ON n.call_id = f.call_id "
        "AND INSTR(TO_JSON_STRING(f.fixed_ids), TO_JSON_STRING(n.statement_id)) > 0 "
        "WHERE TIMESTAMP_DIFF(f.fixed_at, n.note_created_at, MILLISECOND) BETWEEN 0 AND 20000"
    )
    assert analyst.prepare_query(sql).count("`trusted-project.spot_on.statements`") == 2


async def test_suggested_emi_query_preserves_disclosure_for_empty_results(analyst, monkeypatch):
    def empty_query(sql):
        assert "FROM `trusted-project.spot_on.statements`" in sql
        assert "source = 'test'" in sql
        assert "type = 'OFFER'" in sql
        assert "'%any%card%'" in sql and "'%all%card%'" in sql
        assert sql.endswith("LIMIT 50")
        return []

    monkeypatch.setattr(analyst, "_query_rows", empty_query)
    result = await analyst._query_tool_result(
        SimpleNamespace(name="run_query"), {"sql": analyst.EMI_PROMISE_QUERY}, SimpleNamespace(),
    )
    assert result["result"] == []
    assert result["sql"] == analyst.prepare_query(analyst.EMI_PROMISE_QUERY)


def test_query_budget_counts_parallel_tool_calls(analyst):
    from google.adk.models.llm_response import LlmResponse
    from google.genai.types import Content, FunctionCall, Part

    context = SimpleNamespace(state={})
    query = Part(function_call=FunctionCall(name="run_query", args={"sql": "SELECT * FROM spot_on.calls"}))
    first_batch = LlmResponse(content=Content(role="model", parts=[query, query]))
    assert analyst._bound_tool_calls(context, first_batch) is None
    second_batch = LlmResponse(content=Content(role="model", parts=[query, query]))
    response = analyst._bound_tool_calls(context, second_batch)
    assert response.content.parts[0].function_call is None


class FakeEngine:
    def __init__(self):
        self.sessions = {}
        self.queries = []

    async def async_list_sessions(self, *, user_id):
        return {"sessions": [{"id": item} for item in self.sessions.get(user_id, ())]}

    async def async_create_session(self, *, user_id, session_id):
        self.sessions.setdefault(user_id, []).append(session_id)
        return {"id": session_id}

    async def async_stream_query(self, *, user_id, session_id, message, **kwargs):
        assert session_id in self.sessions[user_id]
        self.queries.append((session_id, message))
        yield {"content": {"role": "user", "parts": [{"function_response": {
            "name": "run_query", "response": {"result": [], "sql": "SELECT safe"}
        }}]}}
        yield {"content": {"role": "model", "parts": [
            {"text": "internal reasoning", "thought": True}, {"text": "No calls matched."}
        ]}}


def test_analyst_reuses_engine_sessions_and_reports_executed_sql():
    from backend.analyst_client import AnalystClient
    from backend.main import create_app
    from config.settings import Settings

    engine = FakeEngine()
    settings = Settings(allowed_origin=ORIGIN)
    with TestClient(create_app(settings, analyst=AnalystClient(settings, lambda: engine))) as client:
        browser_session = str(uuid4())
        for message in ("Which calls?", "Any in Hinglish?"):
            response = client.post("/api/analyst", json={
                "session_id": browser_session, "message": message,
            }, headers={"Origin": ORIGIN})
            assert response.json() == {"answer": "No calls matched.", "sql": "SELECT safe"}
        client.post("/api/analyst", json={"session_id": str(uuid4()), "message": "Other chat"},
                    headers={"Origin": ORIGIN})
    assert len(engine.sessions) == 2
    assert engine.queries[0][0] == engine.queries[1][0] != engine.queries[2][0]


def test_analyst_rejects_foreign_origin_and_oversize_or_invalid_messages():
    from backend.analyst_client import AnalystClient
    from backend.main import create_app
    from config.settings import Settings

    engine = FakeEngine()
    settings = Settings(allowed_origin=ORIGIN)
    with TestClient(create_app(settings, analyst=AnalystClient(settings, lambda: engine))) as client:
        request = {"session_id": str(uuid4()), "message": "What changed?"}
        assert client.post("/api/analyst", json=request, headers={"Origin": "https://other.example"}).status_code == 403
        assert client.post("/api/analyst", json=request).status_code == 403
        headers = {"Origin": ORIGIN}
        assert client.post("/api/analyst", json=dict(request, message=" "), headers=headers).status_code == 422
        assert client.post("/api/analyst", json=dict(request, session_id="invalid"), headers=headers).status_code == 422
        assert client.post("/api/analyst", json=dict(request, message="x" * 9000), headers=headers).status_code == 413
    assert not engine.sessions


def test_analyst_limits_peer_bursts_and_rotation_until_window_expires(monkeypatch):
    from backend import analyst_client
    from backend.main import create_app
    from config.settings import Settings

    settings = Settings(allowed_origin=ORIGIN)
    engine = FakeEngine()
    now = 0.0
    monkeypatch.setattr(analyst_client, "monotonic", lambda: now)
    monkeypatch.setattr(analyst_client, "REQUESTS_PER_PEER", 2, raising=False)
    monkeypatch.setattr(analyst_client, "REQUESTS_PER_INSTANCE", 3, raising=False)
    app = create_app(settings, analyst=analyst_client.AnalystClient(settings, lambda: engine))

    def send(peer):
        with TestClient(app, client=(peer, 12345)) as client:
            return client.post("/api/analyst", headers={"Origin": ORIGIN},
                               json={"session_id": str(uuid4()), "message": "How many calls?"})

    assert send("192.0.2.1").status_code == 200
    assert send("192.0.2.1").status_code == 200
    assert send("192.0.2.1").status_code == 429
    assert send("192.0.2.2").status_code == 200
    assert send("192.0.2.3").status_code == 429
    assert len(engine.queries) == 3
    now = 60.0
    assert send("192.0.2.1").status_code == 200


async def test_analyst_releases_failed_session_starts_and_reloads_evicted_chats(monkeypatch):
    from backend import analyst_client

    monkeypatch.setattr(analyst_client, "MAX_SESSIONS", 1)
    engine = FakeEngine()
    browser_session = str(uuid4())
    failing_session = str(uuid4())
    original_create = engine.async_create_session

    async def create_session(*, user_id, session_id):
        if session_id == failing_session:
            raise RuntimeError("Session unavailable")
        return await original_create(user_id=user_id, session_id=session_id)

    engine.async_create_session = create_session
    client = analyst_client.AnalystClient(load_engine=lambda: engine)
    with pytest.raises(RuntimeError, match="Session unavailable"):
        await client.ask(failing_session, "First attempt")
    assert not client._conversations
    assert (await client.ask(browser_session, "Question")).answer
    assert (await client.ask(str(uuid4()), "Another chat")).answer
    assert (await client.ask(browser_session, "Follow up")).answer
    assert sum(map(len, engine.sessions.values())) == 2


async def test_analyst_preserves_active_chats_at_cache_capacity(monkeypatch):
    from backend import analyst_client

    monkeypatch.setattr(analyst_client, "MAX_SESSIONS", 1)
    engine = FakeEngine()
    started = asyncio.Event()
    unblock = asyncio.Event()
    original_stream = engine.async_stream_query

    async def wait_for_test(**kwargs):
        started.set()
        await unblock.wait()
        async for event in original_stream(**kwargs):
            yield event

    engine.async_stream_query = wait_for_test
    session_id = str(uuid4())
    client = analyst_client.AnalystClient(load_engine=lambda: engine)
    inflight = asyncio.create_task(client.ask(session_id, "Question"))
    await asyncio.wait_for(started.wait(), 1)
    try:
        with pytest.raises(analyst_client.AnalystBusy):
            await client.ask(str(uuid4()), "Another chat")
    finally:
        unblock.set()
        assert (await inflight).answer
async def test_analyst_deadline_releases_the_conversation(monkeypatch):
    from backend import analyst_client

    monkeypatch.setattr(analyst_client, "ANALYST_TIMEOUT_S", 0.05)
    engine = FakeEngine()
    stream = engine.async_stream_query

    async def stalled(**kwargs):
        await asyncio.sleep(10)
        async for event in stream(**kwargs):
            yield event

    engine.async_stream_query = stalled
    analyst = analyst_client.AnalystClient(load_engine=lambda: engine)
    session_id = str(uuid4())
    with pytest.raises(TimeoutError):
        await analyst.ask(session_id, "Question")
    engine.async_stream_query = stream
    assert (await analyst.ask(session_id, "Retry")).answer == "No calls matched."


def test_public_conversation_budget_is_persisted_in_agent_session(analyst):
    session = SimpleNamespace(user_id=f"public-{uuid4()}", state={"analyst_turns": 11})
    assert analyst._bound_public_conversation(session) is None
    assert session.state["analyst_turns"] == 12
    assert "new chat" in analyst._bound_public_conversation(session).parts[0].text
