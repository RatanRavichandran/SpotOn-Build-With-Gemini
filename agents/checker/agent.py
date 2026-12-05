"""ADK checker: verifies one Statement against store data using tools, returns a CheckResult.

ADK 2.x allows `output_schema` together with `tools`, but the final message is then validated
inside ADK (raising on failure) and the schema would have to include echo fields the model has
no business producing. We instead parse the final text ourselves, which lets us own the retry.
"""
import asyncio
import json
import logging
import re
import threading
import time
import uuid
from dataclasses import dataclass
from datetime import date
from typing import Awaitable, Callable

from google import genai
from google.genai import types
from pydantic import ValidationError

from backend.models import CheckResult, Statement
from agents.checker.kbcheck import build_document_instruction, kb_facts, misread_numbers, quote_is_supported, restates_the_claim, adds_nothing
from agents.checker.prefetch import fetch_facts
from config.pack import Pack

log = logging.getLogger(__name__)

AGENT_NAME = "spot_on_checker"
APP_NAME = "spot_on"
MAX_FEEDBACK_ERR = 500

_RESULTS = ["CORRECT", "PARTLY_RIGHT", "WRONG", "AGAINST_RULES", "CANT_TELL"]
VERDICT_SCHEMA = {
    "type": "object",
    "properties": {
        "result": {"type": "string", "enum": _RESULTS},
        "confidence": {"type": "number"},
        "seriousness": {"type": "string", "enum": ["LOW", "MEDIUM", "HIGH"]},
        "sources": {"type": "array", "items": {
            "type": "object",
            "properties": {"from": {"type": "string"}, "record": {"type": "string"},
                           "field": {"type": "string"}, "value": {"type": "string"}},
            "required": ["from", "record", "field", "value"]}},
        "right_fact": {"type": ["string", "null"]},
        "say_this": {"type": ["string", "null"]},
    },
    "required": ["result", "confidence", "seriousness", "sources", "right_fact", "say_this"],
}

_creds = None
_creds_lock = threading.Lock()


def _load_credentials():
    import google.auth
    import google.auth.transport.requests

    creds, _ = google.auth.default(scopes=["https://www.googleapis.com/auth/cloud-platform"])
    creds.refresh(google.auth.transport.requests.Request())  # the first token costs about 2 s
    return creds


def warm_up(settings):
    """Load Google credentials once for the whole process (None off Vertex). The backend calls
    this at start-up so the first statement of the first call does not pay for it."""
    global _creds
    if not settings.use_vertex:
        return None
    with _creds_lock:
        if _creds is None:
            _creds = _load_credentials()
        return _creds


# runner(statement, ctx, feedback) -> the agent's final message text
Runner = Callable[..., Awaitable[str]]


@dataclass
class CallContext:
    customer_id: str | None
    product_in_focus: str | None
    lang: str  # "en" | "hi-en"
    kb: object | None = None  # the call's uploaded document (backend.kb.KnowledgeBase), else the store
    pack: Pack | None = None  # that document's merged pack; None means the Checker's own pack


def build_instruction(pack: Pack, lang: str, today: date, direct: bool = False) -> str:
    """The checker's system prompt. `direct` is the one-call engine: the records come with the
    statement instead of being fetched through tools."""
    types = "\n".join(
        f"- {name} (seriousness {spec.seriousness}): checked against {', '.join(spec.checked_against)}"
        for name, spec in pack.statement_types.items())
    say_lang = ("Hinglish (Hindi written in Latin script mixed with English, as the rep speaks)"
                if lang == "hi-en" else "English")
    if direct:
        intro = ("You get one statement spoken by the rep (or customer) together with the store records "
                 "already looked up for it. Verify the statement against those records only.")
        step1 = ("1. Read the records provided. Never answer from memory; if the records do not "
                 "settle it, the result is CANT_TELL.")
        offers_from = "an offer in the records"
        cite_from = "inside the records"
        reply = """Reply with ONLY one JSON object with exactly these keys: result, confidence,
seriousness, sources, right_fact, say_this (the other fields are filled in for you).
Each source is {"from": <collection>, "record": <record id>, "field": <field>, "value": <value>}.
Keep right_fact and say_this short (one sentence each, under 25 words) so the reply is fast."""
    else:
        intro = "You get one statement spoken by the rep (or customer) and must verify it with your tools."
        step1 = ("1. Call the relevant tools (several at once if useful) to find the real facts. "
                 "Never answer from memory.")
        offers_from = "get_price_and_offers returns an offer"
        cite_from = "returned by tool results"
        reply = """Reply with ONLY one JSON object, no prose, no code fences, with exactly these keys:
{"id": <statement id>, "speaker": ..., "type": ..., "text": ..., "details": {},
 "result": "CORRECT|PARTLY_RIGHT|WRONG|AGAINST_RULES|CANT_TELL", "confidence": 0.0-1.0,
 "seriousness": "LOW|MEDIUM|HIGH",
 "sources": [{"from": <collection>, "record": <record id>, "field": <field>, "value": <value>}],
 "right_fact": <string|null>, "say_this": <string|null>}
Copy id, speaker, type, text and details unchanged from the statement."""
    return f"""You are a silent fact-checker listening to a live retail call. {intro}

{pack.domain_prompt}

Today is {today.isoformat()}. Offers whose valid_until is before today are expired and not valid.

Statement types and seriousness:
{types}

How to work:
{step1}
2. Decide result: CORRECT, PARTLY_RIGHT, WRONG, AGAINST_RULES (breaks a store rule or offer
   restriction), or CANT_TELL (the data does not settle it).
3. Offers: when {offers_from} with eligibility_unverified: true, the
   customer's card or bank is NOT CONFIRMED. That does not mean the offer is unavailable. But a claim
   such as "no-cost EMI on any card" is WRONG or AGAINST_RULES because the offer is restricted:
   cite the offer record (e.g. OFF-12 and its eligible_cards).
4. Citations: the `source` objects (from, record) {cite_from} are the ONLY allowed citations.
   Every result other than CANT_TELL needs at least one source. For each, give field
   (the field you relied on) and value (the real stored value, as text).
5. right_fact states the correct fact concisely (null if the statement is CORRECT). say_this is one
   short sentence the rep can say aloud to correct themselves, written in {say_lang}. Every other
   field is in English.
6. seriousness: use the statement type's seriousness above unless the data clearly warrants other.

{reply}"""


def _extract_json(text: str) -> str:
    t = text.strip()
    m = re.match(r"^```(?:json)?\s*(.*?)\s*```$", t, flags=re.S | re.I)
    if m:
        return m.group(1)
    if not t.startswith("{") and "{" in t and "}" in t:
        return t[t.index("{"):t.rindex("}") + 1]  # prose around the JSON
    return t


def _parse(text: str, stmt: Statement) -> CheckResult:
    """Parse and validate; raise ValueError/ValidationError on any problem, including no sources."""
    result = CheckResult.model_validate_json(_extract_json(text))
    if result.result != "CANT_TELL" and not result.sources:
        raise ValueError("sources is empty: every result other than CANT_TELL needs at least one "
                         "source taken from a tool result's `source` object")
    # the echo fields come from the input, never from the model
    return result.model_copy(update={"id": stmt.id, "speaker": stmt.speaker, "type": stmt.type,
                                     "text": stmt.text, "details": stmt.details})


def _cant_tell(stmt: Statement) -> CheckResult:
    return CheckResult(id=stmt.id, speaker=stmt.speaker, type=stmt.type, text=stmt.text,
                       details=stmt.details, result="CANT_TELL", confidence=0.0,
                       seriousness="LOW", sources=[], right_fact=None, say_this=None)


class Checker:
    def __init__(self, tools: list[Callable], pack: Pack, settings, runner: Runner | None = None,
                 timeout_s: float | None = None, clock: Callable[[], float] = time.monotonic,
                 embedder=None):
        self.tools = tools
        self.embedder = embedder  # query embeddings for document calls (backend.kb.GenaiEmbedder)
        self.pack = pack
        self.settings = settings
        self.timeout_s = settings.check_timeout_s if timeout_s is None else timeout_s
        self._clock = clock
        engine = getattr(settings, "check_engine", "direct")
        self._runner = runner or (self._adk_run if engine == "adk" else self._direct_run)
        self._adk: dict[str, object] = {}  # lang -> InMemoryRunner
        self._clients: dict[str, object] = {}
        self._models: dict[str, object] = {}  # kind -> genai async models, built on first use

    async def check(self, stmt: Statement, ctx: CallContext) -> CheckResult:
        feedback: str | None = None
        deadline = self._clock() + self.timeout_s  # one budget shared by both attempts
        for attempt in range(2):
            remaining = deadline - self._clock()
            if remaining <= 0:
                break
            try:
                text = await asyncio.wait_for(self._runner(stmt, ctx, feedback), remaining)
                return _parse(text, stmt)
            except asyncio.CancelledError:
                raise
            except TimeoutError:
                log.warning("checker timed out for %s", stmt.id)
                break  # no retry: the budget is spent
            except (ValidationError, ValueError) as e:
                feedback = ("Your previous reply was rejected: "
                            f"{str(e)[:MAX_FEEDBACK_ERR]}. Reply again with valid JSON.")
                log.warning("checker attempt %d invalid for %s: %s", attempt + 1, stmt.id, e)
            except Exception as e:  # runner failure: same as a bad attempt
                feedback = ("Your previous attempt failed "
                            f"({type(e).__name__}). Reply again with valid JSON.")
                log.warning("checker attempt %d errored for %s: %r", attempt + 1, stmt.id, e)
        return _cant_tell(stmt)

    # ------------------------------------------------------------------ direct (one model call)
    def _get_models(self, kind: str):
        """Async `models` handle: "fast" (regional flash-lite) or "slow" (check_model, global)."""
        if kind not in self._models:
            s = self.settings
            # No SDK-side retries: a 429 must fail fast so the other model can answer.
            options = types.HttpOptions(retry_options=types.HttpRetryOptions(attempts=1))
            if s.use_vertex:
                location = s.check_fast_location if kind == "fast" else s.check_location
                client = genai.Client(vertexai=True, project=s.project or None, location=location,
                                      http_options=options, credentials=warm_up(s))
            else:
                client = genai.Client(http_options=options)
            self._clients[kind] = client  # keep it: a collected Client closes its HTTP session
            self._models[kind] = client.aio.models
        return self._models[kind]

    async def _hedged(self, msg: str, config) -> str:
        """The fast model answers; if it fails, or takes over check_hedge_s, the slow model is
        asked as well and the first valid reply wins (the loser is cancelled)."""
        s = self.settings

        async def ask(kind: str, model: str) -> str:
            resp = await self._get_models(kind).generate_content(model=model, contents=msg, config=config)
            return resp.text or ""

        tasks = [asyncio.ensure_future(ask("fast", s.check_fast_model))]
        try:
            done, _ = await asyncio.wait(tasks, timeout=s.check_hedge_s)
            if not done or tasks[0].exception() is not None:
                tasks.append(asyncio.ensure_future(ask("slow", s.check_model)))
            pending = set(tasks)
            last: BaseException | None = None
            while pending:
                done, pending = await asyncio.wait(pending, return_when=asyncio.FIRST_COMPLETED)
                for t in done:
                    if t.exception() is None:
                        return t.result()
                    last = t.exception()
                    log.warning("checker model call failed: %s", type(last).__name__, exc_info=last)
            raise last  # type: ignore[misc]
        finally:
            for t in tasks:
                t.cancel()

    async def _direct_run(self, stmt: Statement, ctx: CallContext, feedback: str | None = None) -> str:
        """Look the records up in code, then ask the model once for the verdict."""
        if ctx.kb is not None:
            return await self._document_run(stmt, ctx, feedback)
        facts = await fetch_facts(stmt, ctx.customer_id, ctx.product_in_focus, self.tools)
        payload = {"statement": {"type": stmt.type, "speaker": stmt.speaker, "text": stmt.text,
                                 "details": stmt.details},
                   "call": {"customer_id": ctx.customer_id, "product_in_focus": ctx.product_in_focus},
                   "records": facts}
        msg = json.dumps(payload, ensure_ascii=False, default=str)
        if feedback:
            msg += "\n\n" + feedback
        config = types.GenerateContentConfig(
            system_instruction=build_instruction(self.pack, ctx.lang, date.today(), direct=True),
            temperature=0.0,
            response_mime_type="application/json",
            response_json_schema=VERDICT_SCHEMA,
            thinking_config=types.ThinkingConfig(thinking_budget=0),
        )
        verdict = json.loads(_extract_json(await self._hedged(msg, config)))
        if not isinstance(verdict, dict):
            raise ValueError("the reply is not a JSON object")
        echo = {"id": stmt.id, "speaker": stmt.speaker, "type": stmt.type, "text": stmt.text,
                "details": stmt.details}
        return json.dumps({**verdict, **echo}, ensure_ascii=False)

    async def _document_run(self, stmt: Statement, ctx: CallContext, feedback: str | None = None) -> str:
        """Passages of the call's own document instead of store records; quotes are verified."""
        facts = await kb_facts(stmt, ctx.kb, self.embedder)
        payload = {"statement": {"type": stmt.type, "speaker": stmt.speaker, "text": stmt.text,
                                 "details": stmt.details}, "passages": facts["passages"]}
        msg = json.dumps(payload, ensure_ascii=False)
        if feedback:
            msg += "\n\n" + feedback
        config = types.GenerateContentConfig(
            system_instruction=build_document_instruction(ctx.pack or self.pack, ctx.lang, date.today(),
                                                          non_answer=stmt.details.get("non_answer") is True),
            temperature=0.0,
            response_mime_type="application/json",
            response_json_schema=VERDICT_SCHEMA,
            thinking_config=types.ThinkingConfig(thinking_budget=0),
        )
        verdict = json.loads(_extract_json(await self._hedged(msg, config)))
        if not isinstance(verdict, dict):
            raise ValueError("the reply is not a JSON object")
        echo = {"id": stmt.id, "speaker": stmt.speaker, "type": stmt.type, "text": stmt.text,
                "details": stmt.details}
        merged = CheckResult.model_validate({**verdict, **echo})
        if merged.result == "CORRECT" and stmt.details.get("non_answer") is True:
            # the passages answering the customer's question does not make the rep's words an answer
            raise ValueError("this statement is a non-answer: the rep's words gave no answer, so the "
                             "result is never CORRECT; use PARTLY_RIGHT with the document's real answer "
                             "in right_fact and say_this, or CANT_TELL")
        if merged.result != "CANT_TELL" and not quote_is_supported(merged.sources, facts["passages"]):
            raise ValueError("every source must quote text copied exactly from one of the passages")
        if merged.result in ("WRONG", "AGAINST_RULES") and (
                adds_nothing(merged.right_fact, stmt.text)
                or (feedback is None and restates_the_claim(merged.right_fact, stmt.text))):
            # the same numbers alone is asked about once (a WRONG can rest on something other than
            # the number); a right_fact that says nothing the statement did not is never a correction
            raise ValueError(
                "right_fact gives the same numbers as the statement. Compare the statement with the "
                "row or sentence you quote once more: if it states the same value the result is "
                "CORRECT; if something else differs, say in right_fact what the document says instead")
        if feedback is None and merged.result in ("PARTLY_RIGHT", "WRONG", "AGAINST_RULES"):
            # asked once only: a second reply is kept, so this check never turns a verdict into
            # CANT_TELL on its own
            stray = misread_numbers(merged.right_fact, stmt.text, merged.sources, facts["passages"],
                                    stmt.details)
            if stray:
                raise ValueError(
                    f"right_fact gives {', '.join(stray)}, which is not in any text you quoted but is "
                    "elsewhere in the passages, so it was read from another row, column or sentence. "
                    "Read the value from the row or sentence you quote (a table value from the column "
                    "named for it on the `Columns:` line), compare the statement with that value again, "
                    "and quote the text right_fact comes from")
        return json.dumps({**verdict, **echo}, ensure_ascii=False)

    # ------------------------------------------------------------------ ADK
    def _get_adk(self, lang: str):
        if lang in self._adk:
            return self._adk[lang]
        from google.adk.agents import LlmAgent
        from google.adk.models.google_llm import Gemini
        from google.adk.runners import InMemoryRunner
        from google.genai import types

        s = self.settings
        client_kwargs: dict[str, bool | str] = {"enterprise": s.use_vertex}
        if s.use_vertex:
            client_kwargs["location"] = s.check_location
            if s.project:
                client_kwargs["project"] = s.project

        agent = LlmAgent(
            name=AGENT_NAME,
            model=Gemini(model=s.check_model, client_kwargs=client_kwargs),
            # callable so "today" is evaluated per call, not at process start
            instruction=lambda _ctx: build_instruction(self.pack, lang, date.today()),
            tools=list(self.tools),
            generate_content_config=types.GenerateContentConfig(temperature=0.0),
        )
        runner = InMemoryRunner(agent=agent, app_name=APP_NAME)
        self._adk[lang] = runner
        return runner

    async def _adk_run(self, stmt: Statement, ctx: CallContext, feedback: str | None = None) -> str:
        from google.genai import types

        runner = self._get_adk(ctx.lang)
        payload = {"statement": stmt.model_dump(),
                   "call": {"customer_id": ctx.customer_id,
                            "product_in_focus": ctx.product_in_focus, "lang": ctx.lang}}
        msg = json.dumps(payload, ensure_ascii=False)
        if feedback:
            msg += "\n\n" + feedback
        session = await runner.session_service.create_session(
            app_name=APP_NAME, user_id="call", session_id=uuid.uuid4().hex)
        final = ""
        try:
            async for event in runner.run_async(
                    user_id="call", session_id=session.id,
                    new_message=types.Content(role="user", parts=[types.Part(text=msg)])):
                if event.is_final_response() and event.content and event.content.parts:
                    final = "".join(p.text for p in event.content.parts
                                    if p.text and not getattr(p, "thought", False))
        finally:
            # also runs when wait_for cancels us on timeout; never let cleanup mask the result
            try:
                await runner.session_service.delete_session(
                    app_name=APP_NAME, user_id="call", session_id=session.id)
            except Exception as e:
                log.warning("session delete failed: %r", e)
        return final
