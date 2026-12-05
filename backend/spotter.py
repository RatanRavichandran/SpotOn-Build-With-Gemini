"""Flash-lite spotter: turns a closed Turn into checkable Statements.

`client` is any object exposing `await client.aio.models.generate_content(
model=..., contents=..., config=...)` returning an object with `.text`
(a google.genai Client, or a fake in tests). `catalog_hint` is caller-supplied
text (e.g. product ids) so this module stays domain-agnostic.
"""
import json
import logging
import re
from dataclasses import dataclass, field

from google.genai import types
from pydantic import BaseModel

from backend.models import Statement, Turn


log = logging.getLogger(__name__)

# Only these detail keys are coerced to int; every other key stays a string verbatim.
NUMERIC_KEYS = frozenset({"storage", "price", "amount", "months", "count",
                          "battery_mah", "return_days", "warranty_months"})
# Yes/no detail keys. non_answer: on a document call, the rep's reply gave no usable value for
# what the customer asked (see config/packs/document.yaml).
BOOL_KEYS = frozenset({"non_answer"})
# The written form of a non-answer: `The <thing asked about> is: "<rep's words>"`. A statement in
# that form whose flag the model left out is a non-answer (live: it then came back CORRECT), unless
# the quoted words give a concrete value: a number or a yes or no is an answer, quoted or not.
NON_ANSWER_FORM = re.compile(r"\b(?:is|are):\s*[\"“](?P<words>.*)[\"”]\s*\.?\s*$", re.S)
CONCRETE_VALUE = re.compile(
    r"\d|\b(?:yes|yeah|yep|yup|no|nope|nah|haan|han|ji|nahi|nahin|free|zero|none|one|two|three|four|"
    r"five|six|seven|eight|nine|ten|eleven|twelve|fifteen|twenty|thirty|forty|fifty|sixty|ninety|"
    r"hundred|thousand|lakh|crore)\b", re.I)


def looks_like_non_answer(text: str) -> bool:
    """True for a statement written in the non-answer form whose quoted words give no value."""
    m = NON_ANSWER_FORM.search(text)
    return bool(m) and not CONCRETE_VALUE.search(m.group("words"))


def _coerce(key: str, value: str):
    if key in BOOL_KEYS:
        return value.strip().lower() in ("true", "yes", "1")
    if key not in NUMERIC_KEYS:
        return value
    cleaned = re.sub(r"[,\s₹$]|rs\.?|inr", "", value.strip(), flags=re.I)
    try:
        return int(cleaned)
    except ValueError:
        return value


class _Detail(BaseModel):
    # key/value pairs rather than a dict: the response schema forbids open-ended objects
    key: str
    value: str


class _RawStatement(BaseModel):
    type: str
    text: str
    details: list[_Detail] = []

    def details_dict(self) -> dict:
        out: dict = {}
        for d in self.details:
            out[d.key] = _coerce(d.key, d.value)
        return out


class _RawResult(BaseModel):
    statements: list[_RawStatement]
    needs_more_context: bool


@dataclass
class SpotResult:
    statements: list[Statement] = field(default_factory=list)
    needs_more_context: bool = False


class Spotter:
    def __init__(self, client, pack, settings, catalog_hint: str = ""):
        self.client = client
        self.pack = pack
        self.settings = settings
        self.catalog_hint = catalog_hint
        self._n = 0  # statement counter: ids unique across the whole call
        self._non_answers = "non_answer" in pack.domain_prompt  # the pack asks for the non-answer form
        self._system = self._build_system()

    def _build_system(self) -> str:
        types_block = "\n".join(
            f'- {name}: e.g. "{spec.example}" (key fields: {", ".join(spec.key_fields)})'
            for name, spec in self.pack.statement_types.items()
        )
        customer = ", ".join(self.pack.customer_side_types)
        return (
            f"You listen to {self.pack.call_intro} and extract statements that can be fact-checked.\n"
            f"{self.pack.domain_prompt}\n\n"
            "The input may be code-mixed Hindi-English in Roman or Devanagari script.\n\n"
            f"Statement types:\n{types_block}\n\n"
            f"{self.catalog_hint}\n\n"
            "Rules:\n"
            "- Extract only checkable factual claims, one statement per claim, quoting or closely "
            "paraphrasing the speaker in `text`.\n"
            "- Put every identifiable field into `details` (use the key fields above); always set "
            "`details.product_id` when the product can be determined, using the ids above.\n"
            + (f"- Turns by the customer yield only {customer}; never emit other types for them.\n"
               if customer else "- Turns by the customer never yield statements: return an empty list for them.\n") +
            "- Opinions, questions, greetings and chit-chat are not claims.\n"
            "- For a fragment with no product and no claim by the rep (e.g. babble), return an "
            "empty statements list.\n"
            "- If the turn is an incomplete sentence that likely continues (e.g. \"The phone is\"), "
            "return no statements and set needs_more_context to true; otherwise false.\n"
            "- Use earlier turns only as context to resolve what is being talked about."
        )

    def _contents(self, turn: Turn, history: list[Turn], customer_id: str) -> str:
        recent = history[-self.settings.context_turns:]
        hist = "\n".join(f"[{t.side}] {t.text}" for t in recent) or "(none)"
        replying_to = ""
        if self._non_answers and turn.side == "rep" and recent and recent[-1].side == "customer":
            # name the question the rep is replying to, so a reply that does not answer it (a
            # non-answer) is judged against that question, not against earlier talk
            replying_to = f"The rep is replying to the customer's question: {recent[-1].text}\n\n"
        return (
            f"Customer id: {customer_id}\n"
            f"Earlier turns:\n{hist}\n\n"
            f"{replying_to}"
            f"Turn to analyse (speaker: {turn.side}):\n{turn.text}"
        )

    async def spot(self, turn: Turn, history: list[Turn], customer_id: str) -> SpotResult:
        config = types.GenerateContentConfig(
            system_instruction=self._system,
            response_mime_type="application/json",
            response_schema=_RawResult,
            temperature=0.0,
        )
        try:
            resp = await self.client.aio.models.generate_content(
                model=self.settings.spot_model,
                contents=self._contents(turn, history, customer_id),
                config=config,
            )
            raw = _RawResult.model_validate(json.loads(resp.text))
        except Exception as e:  # CancelledError is a BaseException and still propagates
            log.warning("spotter failed for turn %s: %r", turn.id, e)
            return SpotResult(statements=[], needs_more_context=False)
        customer_side = turn.side != "rep"
        out: list[Statement] = []
        for r in raw.statements:
            if customer_side and r.type not in self.pack.customer_side_types:
                continue
            if r.type not in self.pack.statement_types:
                continue
            self._n += 1
            details = r.details_dict()
            # the model's own non_answer (true or false) wins; the form only fills in a missing flag
            if self._non_answers and "non_answer" not in details and looks_like_non_answer(r.text):
                details["non_answer"] = True
            out.append(Statement(id=f"s-{self._n:04d}", speaker=turn.side, type=r.type,
                                 text=r.text, details=details, turn_id=turn.id,
                                 t_spoken_end=turn.t_end))
        return SpotResult(out, raw.needs_more_context)
