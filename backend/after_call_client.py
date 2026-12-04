"""Agent Engine client and deterministic summary for private calls and offline use."""
import asyncio
import logging
from collections.abc import Callable
from contextlib import aclosing
from functools import cached_property
from typing import Any

from backend.log import CallRecord
from backend.models import AfterCall, Draft
from config.settings import settings as default_settings

log = logging.getLogger(__name__)

AFTER_CALL_TIMEOUT_S = 30.0
DRAFT_BODY_LIMIT = 4_000
DRAFT_TITLES = {"crm_note": "CRM note", "review_case": "Review case", "follow_up": "Follow-up message"}


def fallback_summary(record: CallRecord | None) -> AfterCall:
    checked, fixed, notes = (record.checked, record.fixed, record.notes) if record else (0, 0, 0)
    still_open = max(0, notes - fixed)
    counts = f"Spot On checked {checked} statements. {fixed} flags fixed and {still_open} still open."
    return AfterCall(
        summary=counts, checked=checked, fixed=fixed,
        open=[f"Review flag {i + 1}" for i in range(still_open)],
        drafts=[
            Draft(kind="crm_note", title=DRAFT_TITLES["crm_note"], body=counts),
            Draft(kind="review_case", title=DRAFT_TITLES["review_case"],
                  body="Review the remaining flags before closing the case." if still_open
                  else "No flags remain open for review."),
            Draft(kind="follow_up", title=DRAFT_TITLES["follow_up"],
                  body="Thanks for speaking with us. We'll follow up on any outstanding questions."),
        ],
    )


def with_logged_counts(result: AfterCall, fallback: AfterCall) -> AfterCall:
    bodies = {draft.kind: draft.body.strip() for draft in result.drafts}
    drafts = [draft.model_copy(update={"body": bodies[draft.kind]})
              if draft.kind in bodies and 0 < len(bodies[draft.kind]) <= DRAFT_BODY_LIMIT else draft
              for draft in fallback.drafts]
    opened = result.open if len(result.open) == len(fallback.open) else fallback.open
    return fallback.model_copy(update={"summary": result.summary.strip() or fallback.summary,
                                       "open": opened, "drafts": drafts})


class AfterCallClient:
    def __init__(self, settings=default_settings, load_engine: Callable[[], Any] | None = None):
        self.settings = settings
        self._load_engine = load_engine or self._configured_engine
        # Managed Vertex sessions support TTL. A local AdkApp uses InMemorySessionService.
        self._session_options = {"ttl": "86400s"} if load_engine is None else {}

    def _configured_engine(self):
        from vertexai import Client

        name = self.settings.after_call_agent_id
        if not name:
            raise RuntimeError("AFTER_CALL_AGENT_ID is unset")
        # The resource may live in a different region from the Live or model endpoints.
        project, location = self.settings.project, self.settings.location
        if name.startswith("projects/"):
            _, project, _, location, _, _ = name.split("/")
        else:
            name = f"projects/{project}/locations/{location}/reasoningEngines/{name}"
        return Client(project=project, location=location).agent_engines.get(name=name)

    @cached_property
    def engine(self):
        return self._load_engine()

    async def warm(self) -> None:
        """Load the managed engine handle ahead of the first summary (it costs seconds when cold)."""
        try:
            await asyncio.to_thread(lambda: self.engine)
        except Exception as error:
            log.warning("after-call engine warm-up failed (%s)", type(error).__name__)

    async def summarize(self, call_id: str) -> AfterCall:
        async with asyncio.timeout(AFTER_CALL_TIMEOUT_S):
            engine = await asyncio.to_thread(lambda: self.engine)
            session = await engine.async_create_session(
                user_id=call_id, state={"call_id": call_id}, **self._session_options,
            )
            # ADK emits tool events followed by a final model text event. Consume only model text.
            stream = engine.async_stream_query(
                user_id=call_id, session_id=session["id"],
                message=f"Summarize the completed call {call_id} with get_call.",
            )
            result = None
            async with aclosing(stream):
                async for event in stream:
                    content = event.get("content") or {}
                    if content.get("role") != "model" or event.get("partial"):
                        continue
                    text = "".join(part.get("text", "") for part in content.get("parts", ())
                                   if not part.get("thought")).strip()
                    if text.startswith("```json") and text.endswith("```"):
                        text = text[len("```json"):-len("```")].strip()
                    if text.startswith("{"):
                        result = AfterCall.model_validate_json(text)
            if result is not None:
                return result
        raise ValueError("Agent Engine did not return an after-call summary")


_client = AfterCallClient()


async def summarize(call_id: str) -> AfterCall:
    return await _client.summarize(call_id)
