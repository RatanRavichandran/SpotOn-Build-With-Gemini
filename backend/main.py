"""FastAPI app for live calls, manager alerts and post-call approvals.

Real dependencies (genai client, Firestore, checker) are built lazily on the first call, so
importing this module needs no credentials or network.
"""
import asyncio
import hmac
import json
import logging
from collections.abc import Callable
from contextlib import asynccontextmanager
from uuid import UUID, uuid4

from fastapi import FastAPI, HTTPException, Request, WebSocket, WebSocketDisconnect
from fastapi.middleware.cors import CORSMiddleware
from pydantic import BaseModel, ConfigDict, Field, UUID4, ValidationError, field_validator

from backend.actions import approve_action
from backend.after_call_client import DRAFT_BODY_LIMIT, AfterCallClient
from backend.analyst_client import (
    REQUEST_WINDOW_S, AnalystAnswer, AnalystBusy, AnalystClient, AnalystRequestBudget, AnalystSessionLimit,
)
from backend.limits import ConcurrencyGate, RateLimiter, client_ip
from backend.call import CallDeps, CallSession, ManagerHub
from backend.models import DraftKind
from config.settings import settings as default_settings

log = logging.getLogger(__name__)

POLICY_VIOLATION = 1008
ANALYST_BODY_LIMIT = 8192
ANALYST_BODY_TIMEOUT_S = 3.0


class AnalystQuestion(BaseModel):
    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)
    session_id: UUID4
    message: str = Field(min_length=1, max_length=1000)


class Approval(BaseModel):
    model_config = ConfigDict(extra="forbid")
    body: str | None = Field(default=None, max_length=DRAFT_BODY_LIMIT)

    @field_validator("body")
    @classmethod
    def nonempty_body(cls, body: str | None) -> str | None:
        if body is not None and not body.strip():
            raise ValueError("Draft body cannot be blank")
        return body.strip() if body is not None else None


def catalog_hint(products: list[dict]) -> str:
    items = ", ".join(f"{p['id']} ({p.get('name', p['id'])})" for p in products)
    return f"Product ids: {items}." if items else ""


def build_deps(settings, hub: ManagerHub) -> CallDeps:
    from agents.checker.agent import Checker
    from agents.checker.search import vais_search
    from agents.checker.store import FirestoreStore
    from agents.checker.tools import make_tools
    from backend.decide import Decider
    from backend.live_session import make_genai_client
    from backend.log import CallLogger, make_bq_insert
    from backend.spotter import Spotter
    from config.pack import load_pack

    pack = load_pack(settings.pack)
    client = make_genai_client(settings)
    store = FirestoreStore(settings.project)
    hint = catalog_hint(store.query("products"))
    after_call = AfterCallClient(settings) if settings.after_call_agent_id else None
    if after_call:
        _background(after_call.warm())  # the managed engine handle is slow when cold
    checker = Checker(make_tools(store, vais_search), pack, settings)  # shared across calls
    return CallDeps(
        spotter=lambda: Spotter(client, pack, settings, catalog_hint=hint),  # one per call
        checker=checker,
        decider_factory=lambda clock: Decider(pack, settings, clock),
        live_factory=lambda side: client.aio.live.connect,
        logger=CallLogger(store, make_bq_insert(settings.project, settings.bq_dataset)),
        after_call=after_call.summarize if after_call else None,
        action_store=store,
        settings=settings, vocab=pack.vocab, hub=hub,
    )


_tasks: set[asyncio.Task] = set()  # strong refs for fire-and-forget cleanup tasks


def _background(coro) -> None:
    task = asyncio.create_task(coro)
    _tasks.add(task)
    task.add_done_callback(_tasks.discard)


async def _run_then_close(ws: WebSocket, session: CallSession) -> None:
    await session.run()
    try:
        await ws.close()  # the call ended by itself (cap): hang up the socket too
    except Exception:
        pass  # already closed


async def _finish_call(session: CallSession, run_task: asyncio.Task, hub: ManagerHub) -> None:
    try:
        await session.end("disconnect")  # waits instead if the call already ended (end msg, cap)
    finally:
        hub.unregister(session.call_id, session)
    await asyncio.gather(run_task, return_exceptions=True)


async def _refuse(ws: WebSocket, extra: dict) -> None:
    """Tell the browser why the call cannot start, then close."""
    try:
        await ws.send_json({"type": "status", "state": "ended", **extra})
        await ws.close(code=1000)
    except Exception as e:  # the client may already be gone
        log.debug("refusal not delivered: %r", e)


async def _pump(ws: WebSocket, session: CallSession) -> None:
    """Feed client frames to the session until the socket closes or the call ends."""
    while not session.ended:
        msg = await ws.receive()
        if msg["type"] == "websocket.disconnect":
            return
        data = msg.get("bytes")
        if data:
            await session.on_audio(data[0], data[1:])
            continue
        try:
            obj = json.loads(msg.get("text") or "")
        except ValueError:
            continue
        if isinstance(obj, dict):
            await session.on_control(obj)


def create_app(settings=default_settings,
               deps_factory: Callable[[ManagerHub], CallDeps] | None = None, *,
               analyst: AnalystClient | None = None) -> FastAPI:
    built: list[CallDeps] = []

    @asynccontextmanager
    async def lifespan(_app: FastAPI):
        if deps_factory is None and settings.project:
            from agents.checker.agent import warm_up

            _background(asyncio.to_thread(warm_up, settings))  # credentials cost ~2 s when cold
        yield
        flush = getattr(built[0].logger, "flush", None) if built else None
        if flush is not None:  # let queued log writes finish, bounded
            await asyncio.to_thread(flush, 5.0)

    app = FastAPI(title="Spot On", lifespan=lifespan)
    origins = [settings.allowed_origin] if settings.allowed_origin else []
    app.add_middleware(CORSMiddleware, allow_origins=origins, allow_methods=["*"],
                       allow_headers=["*"])
    hub = ManagerHub()
    app.state.hub = hub
    limiter = RateLimiter(settings.calls_per_ip_hour)
    gate = ConcurrencyGate(settings.max_concurrent)
    factory = deps_factory or (lambda h: build_deps(settings, h))
    analyst_budget = AnalystRequestBudget()
    if analyst is None and settings.analyst_agent_id:
        analyst = AnalystClient(settings)

    def get_deps() -> CallDeps:
        if not built:
            built.append(factory(hub))
        return built[0]

    def origin_ok(conn: Request | WebSocket) -> bool:
        origin = conn.headers.get("origin")
        return origin is None or origin in origins  # non-browser clients send no Origin

    # Cloud Run's front end reserves /healthz on some paths, so /health is the canonical probe.
    @app.get("/health")
    @app.get("/healthz")
    async def health():
        return {"ok": True}

    @app.post("/api/analyst", response_model=AnalystAnswer, response_model_exclude_none=True)
    async def ask_analyst(request: Request):
        if request.headers.get("origin") not in origins:
            raise HTTPException(403, "Origin is not allowed")
        peer = request.client.host if request.client is not None else None
        if not analyst_budget.admit(peer):
            raise HTTPException(429, "The analyst is busy. Try again shortly.",
                                headers={"Retry-After": str(REQUEST_WINDOW_S)})
        if request.headers.get("content-type", "").split(";", 1)[0].strip().lower() != "application/json":
            raise HTTPException(415, "Send an application/json request")
        body = bytearray()
        try:
            async with asyncio.timeout(ANALYST_BODY_TIMEOUT_S):
                async for chunk in request.stream():
                    if len(body) + len(chunk) > ANALYST_BODY_LIMIT:
                        raise HTTPException(413, "Analyst request is too large")
                    body.extend(chunk)
            question = AnalystQuestion.model_validate_json(body)
        except TimeoutError:
            raise HTTPException(408, "Analyst request timed out") from None
        except ValidationError:
            raise HTTPException(422, "A valid conversation ID and question are required") from None
        if analyst is None:
            raise HTTPException(503, "Call analytics is unavailable")
        try:
            return await analyst.ask(str(question.session_id), question.message)
        except AnalystBusy:
            raise HTTPException(429, "The analyst is busy. Try again shortly.") from None
        except AnalystSessionLimit:
            raise HTTPException(409, "Start a new chat to continue.") from None
        except TimeoutError:
            raise HTTPException(504, "The analyst took too long to answer.") from None
        except Exception as error:
            log.warning("call analyst unavailable (%s)", type(error).__name__)
            raise HTTPException(503, "Call analytics is unavailable") from None

    @app.post("/api/actions/{call_id}/{kind}")
    def action(request: Request, call_id: UUID, kind: DraftKind, approval: Approval):
        if not origin_ok(request):
            raise HTTPException(403, "Origin is not allowed")
        scheme, _, token = request.headers.get("authorization", "").partition(" ")
        if scheme.lower() != "bearer" or len(token) != 43:
            raise HTTPException(404, "Draft unavailable")
        try:
            if built or deps_factory is not None:
                store = get_deps().action_store
            else:
                # Cloud Run can route the approval to an instance without a websocket call.
                from agents.checker.store import FirestoreStore

                store = FirestoreStore(settings.project)
            saved = store is not None and approve_action(store, str(call_id), kind, token, approval.body)
        except Exception as error:
            log.warning("action store unavailable (%s)", type(error).__name__)
            raise HTTPException(503, "Could not save the draft") from None
        if not saved:
            raise HTTPException(404, "Draft unavailable")
        return {"status": "approved"}

    @app.websocket("/ws/call/{call_id}")
    async def call_ws(ws: WebSocket, call_id: str):
        if not origin_ok(ws):
            await ws.close(code=POLICY_VIOLATION)
            return
        await ws.accept()
        try:
            start = json.loads(await ws.receive_text())
        except (WebSocketDisconnect, ValueError, KeyError):
            return
        if not isinstance(start, dict) or start.get("type") != "start":
            await ws.close(code=POLICY_VIOLATION)
            return
        # Public call audio cannot opt into the trusted test corpus by declaring its own source.
        # Only the test harness, which knows the shared token, can mark its calls as `test`.
        token = start.pop("source_token", None)
        harness = bool(settings.test_harness_token) and isinstance(token, str) and hmac.compare_digest(
            token.encode(), settings.test_harness_token.encode())
        # A judge link skips the per-client rate limit. It is its own flag: it never sets a source.
        judge_sent = start.pop("judge_token", None)
        judge = bool(settings.judge_token) and isinstance(judge_sent, str) and hmac.compare_digest(
            judge_sent.encode(), settings.judge_token.encode())
        trusted = harness and start.get("source") == "test"
        if not trusted:
            start.pop("source", None)
        # Every mode counts toward the same per-client limit. The harness (valid token) is
        # exempt from it but still takes a concurrency slot. A refused call uses neither.
        ip = client_ip(ws.headers.get("x-forwarded-for"), ws.client.host if ws.client else None,
                       settings.trusted_proxy_hops)
        if not gate.try_enter():
            await _refuse(ws, {"reason": "busy"})
            return
        if not (trusted or judge) and not limiter.allow(ip):
            gate.leave()
            await _refuse(ws, {"reason": "rate_limited",
                               "retry_after_min": limiter.minutes_until_allowed(ip)})
            return
        try:
            await _serve_call(ws, call_id, start)
        finally:
            gate.leave()

    async def _serve_call(ws: WebSocket, call_id: str, start: dict) -> None:
        deps = get_deps()
        # The public WS route identifies the manager channel. Persistent reads and writes use
        # a server-generated ID so reusing a public route cannot expose a prior call's record.
        record_id = str(uuid4()) if deps.action_store is not None else call_id
        session = CallSession(call_id, start, ws.send_json, ws.send_bytes, deps, record_id=record_id)
        if not hub.register(call_id, session):
            await ws.close(code=POLICY_VIOLATION)
            return
        run_task = asyncio.create_task(_run_then_close(ws, session))
        try:
            await _pump(ws, session)  # until the client disconnects or the call has ended
        finally:  # nothing awaited here: the handler may already be cancelled
            _background(_finish_call(session, run_task, hub))

    @app.websocket("/ws/manager/{call_id}")
    async def manager_ws(ws: WebSocket, call_id: str):
        if not origin_ok(ws):
            await ws.close(code=POLICY_VIOLATION)
            return
        await ws.accept()
        q = hub.subscribe(call_id)

        async def writer():
            try:
                while True:
                    await ws.send_json(await q.get())
            except Exception as e:  # socket gone: the reader sees the disconnect
                log.debug("manager send failed for %s: %r", call_id, e)

        writer_task = asyncio.create_task(writer())
        try:
            while True:  # this task reads; ends with WebSocketDisconnect
                frame = await ws.receive()
                if frame["type"] == "websocket.disconnect":
                    break
                try:
                    msg = json.loads(frame.get("text") or "")
                except Exception:  # ValueError, RecursionError (deeply nested), ...
                    continue  # binary or malformed frames are ignored
                if isinstance(msg, dict):
                    await hub.manager_control(call_id, msg)
        except WebSocketDisconnect:
            pass
        finally:  # nothing awaited here: the handler may already be cancelled
            writer_task.cancel()
            hub.unsubscribe(call_id, q)

    return app


app = create_app()
