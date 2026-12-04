"""Bounded public chat access to the call analyst's Agent Engine sessions."""
import asyncio
from collections import OrderedDict, deque
from collections.abc import Callable
from contextlib import aclosing
from dataclasses import dataclass
from time import monotonic
from typing import Any

from pydantic import BaseModel

from config.settings import ANALYST_MAX_TURNS, settings as default_settings

ANALYST_TIMEOUT_S = 32.0
REQUEST_WINDOW_S = 60
REQUESTS_PER_PEER = 8
REQUESTS_PER_INSTANCE = 40
SESSION_TTL_S = 1_800
ENGINE_SESSION_TTL_S = 86_400
MAX_SESSIONS = 128
MAX_CONCURRENT = 4
MAX_EVENTS = 64
MAX_ANSWER_CHARS = 6_000
MAX_SQL_CHARS = 24_000


class AnalystBusy(Exception):
    """The analyst or this conversation has reached its concurrent capacity."""


class AnalystSessionLimit(Exception):
    """Start a new conversation to continue."""


class AnalystAnswer(BaseModel):
    answer: str
    sql: str | None = None


class AnalystRequestBudget:
    """Roll per-peer and aggregate counters forward using the same bounded queue."""

    def __init__(self):
        self._requests: deque[tuple[float, str | None]] = deque()
        self._by_peer: dict[str | None, int] = {}

    def admit(self, peer: str | None) -> bool:
        now = monotonic()
        while self._requests and self._requests[0][0] <= now - REQUEST_WINDOW_S:
            _, old_peer = self._requests.popleft()
            self._by_peer[old_peer] -= 1
            if self._by_peer[old_peer] == 0:
                del self._by_peer[old_peer]
        count = self._by_peer.get(peer, 0)
        if len(self._requests) >= REQUESTS_PER_INSTANCE or count >= REQUESTS_PER_PEER:
            return False
        self._requests.append((now, peer))
        self._by_peer[peer] = count + 1
        return True


@dataclass
class _Conversation:
    expires_at: float
    active: bool = False
    turns: int = 0
    upstream_id: str | None = None


class AnalystClient:
    def __init__(self, settings=default_settings, load_engine: Callable[[], Any] | None = None):
        self.settings = settings
        self._load_engine = load_engine or self._configured_engine
        self._session_options = {"ttl": f"{ENGINE_SESSION_TTL_S}s"} if load_engine is None else {}
        self._engine_task: asyncio.Task | None = None
        self._conversations: OrderedDict[str, _Conversation] = OrderedDict()
        self._active = 0

    def _configured_engine(self):
        from vertexai import Client

        name = self.settings.analyst_agent_id
        if not name:
            raise RuntimeError("ANALYST_AGENT_ID is unset")
        project, location = self.settings.project, self.settings.location
        if name.startswith("projects/"):
            _, project, _, location, _, _ = name.split("/")
        else:
            name = f"projects/{project}/locations/{location}/reasoningEngines/{name}"
        return Client(project=project, location=location).agent_engines.get(name=name)

    async def _get_engine(self):
        task = self._engine_task
        if task is None or (task.done() and (task.cancelled() or task.exception() is not None)):
            task = self._engine_task = asyncio.create_task(asyncio.to_thread(self._load_engine))
        return await asyncio.shield(task)

    async def _get_session(self, engine, user_id: str, session_id: str) -> str:
        # The same browser capability works after a Cloud Run instance changes. Existing
        # sessions are resolved under the corresponding user ID, never chosen by the message.
        listed = await engine.async_list_sessions(user_id=user_id)
        sessions = listed.get("sessions", ()) if isinstance(listed, dict) else listed.sessions
        if not sessions:
            session = await engine.async_create_session(
                user_id=user_id, session_id=session_id, **self._session_options,
            )
        else:
            session = sessions[0]
        upstream_id = session["id"] if isinstance(session, dict) else session.id
        if upstream_id != session_id:
            raise RuntimeError("Unexpected Agent Engine session ID")
        return upstream_id

    async def ask(self, session_id: str, message: str) -> AnalystAnswer:
        now = monotonic()
        for key, conversation in list(self._conversations.items()):
            if not conversation.active and conversation.expires_at <= now:
                del self._conversations[key]
        conversation = self._conversations.get(session_id)
        if self._active >= MAX_CONCURRENT or (conversation is not None and conversation.active):
            raise AnalystBusy
        if conversation is None:
            if len(self._conversations) >= MAX_SESSIONS:
                idle = next((key for key, item in self._conversations.items() if not item.active), None)
                if idle is None:
                    raise AnalystBusy
                del self._conversations[idle]
            conversation = self._conversations[session_id] = _Conversation(now + SESSION_TTL_S)
        if conversation.turns >= ANALYST_MAX_TURNS:
            raise AnalystSessionLimit

        self._active += 1
        conversation.active = True
        self._conversations.move_to_end(session_id)
        try:
            async with asyncio.timeout(ANALYST_TIMEOUT_S):
                engine = await self._get_engine()
                user_id = f"public-{session_id}"
                if conversation.upstream_id is None:
                    conversation.upstream_id = await self._get_session(engine, user_id, session_id)
                stream = engine.async_stream_query(
                    user_id=user_id, session_id=conversation.upstream_id, message=message,
                    run_config={"max_llm_calls": 8},
                )
                conversation.turns += 1
                return await _read_answer(stream)
        finally:
            conversation.active = False
            self._active -= 1
            if conversation.turns == 0:
                del self._conversations[session_id]


async def _read_answer(stream) -> AnalystAnswer:
    answer = ""
    queries: list[str] = []
    count = 0
    async with aclosing(stream):
        async for event in stream:
            count += 1
            if count > MAX_EVENTS or event.get("error_code"):
                raise RuntimeError("Agent Engine could not complete the turn")
            if event.get("partial"):
                continue
            content = event.get("content") or {}
            parts = content.get("parts") or ()
            for part in parts:
                response = part.get("function_response") or {}
                if response.get("name") == "run_query":
                    tool_result = response.get("response") or {}
                    sql = tool_result.get("sql")
                    if isinstance(tool_result.get("result"), list) and isinstance(sql, str):
                        queries.append(sql[:MAX_SQL_CHARS])
            if content.get("role") == "model":
                text = "".join(
                    part.get("text", "") for part in parts if not part.get("thought")
                ).strip()
                if text:
                    answer = text[:MAX_ANSWER_CHARS]
    if not answer:
        raise RuntimeError("Agent Engine returned no analyst answer")
    return AnalystAnswer(answer=answer, sql=";\n\n".join(queries)[:MAX_SQL_CHARS] or None)
