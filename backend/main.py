"""FastAPI app for live calls, manager alerts and post-call approvals.

Real dependencies (genai client, Firestore, checker) are built lazily on the first call, so
importing this module needs no credentials or network.
"""
import asyncio
import json
import logging
from collections.abc import Callable
from contextlib import asynccontextmanager
from uuid import UUID, uuid4

from fastapi import FastAPI, HTTPException, Request, WebSocket, WebSocketDisconnect
from fastapi.middleware.cors import CORSMiddleware
from pydantic import BaseModel, ConfigDict, Field, field_validator

from backend.actions import approve_action
from backend.after_call_client import DRAFT_BODY_LIMIT, AfterCallClient
from backend.call import CallDeps, CallSession, ManagerHub
from backend.models import DraftKind
from config.settings import settings as default_settings

log = logging.getLogger(__name__)

POLICY_VIOLATION = 1008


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
    checker = Checker(make_tools(store, vais_search), pack, settings)  # shared across calls
    return CallDeps(
        spotter=lambda: Spotter(client, pack, settings, catalog_hint=hint),  # one per call
        checker=checker,
        decider_factory=lambda clock: Decider(pack, settings, clock),
        live_factory=lambda side: client.aio.live.connect,
        logger=CallLogger(store, make_bq_insert(settings.project, settings.bq_dataset)),
        after_call=AfterCallClient(settings).summarize if settings.after_call_agent_id else None,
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
               deps_factory: Callable[[ManagerHub], CallDeps] | None = None) -> FastAPI:
    built: list[CallDeps] = []

    @asynccontextmanager
    async def lifespan(_app: FastAPI):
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
    factory = deps_factory or (lambda h: build_deps(settings, h))

    def get_deps() -> CallDeps:
        if not built:
            built.append(factory(hub))
        return built[0]

    def origin_ok(conn: Request | WebSocket) -> bool:
        origin = conn.headers.get("origin")
        return origin is None or origin in origins  # non-browser clients send no Origin

    @app.get("/healthz")
    async def healthz():
        return {"ok": True}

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
