import json
import os
from types import SimpleNamespace

import pytest

from backend.models import Turn
from backend.spotter import Spotter
from config.pack import load_pack
from config.settings import settings

CATALOG_HINT = (
    "Product ids: nova-x-5g (Nova X 5G), nova-lite (Nova Lite), orbit-pro (Orbit Pro), "
    "volt-book-14 (Volt Book 14), volt-book-pro-16 (Volt Book Pro 16), volt-buds (Volt Buds)."
)


class FakeModels:
    def __init__(self, replies):
        self.replies = list(replies)
        self.calls = []

    async def generate_content(self, *, model, contents, config):
        self.calls.append({"model": model, "contents": contents, "config": config})
        return SimpleNamespace(text=json.dumps(self.replies.pop(0)))


class FakeClient:
    def __init__(self, replies):
        self.aio = SimpleNamespace(models=FakeModels(replies))


def turn(side="rep", text="The Nova X 5G is 39,999", tid="rep-t-001"):
    return Turn(id=tid, side=side, text=text, t_start=1.0, t_end=3.5)


def make(replies):
    client = FakeClient(replies)
    return Spotter(client, load_pack("electronics"), settings, CATALOG_HINT), client


async def test_parses_statements_and_sets_ids():
    spotter, client = make([
        {"statements": [
            {"type": "PRICE", "text": "The Nova X 5G is 39,999",
             "details": [{"key": "product_id", "value": "nova-x-5g"}, {"key": "price", "value": "39999"}]},
            {"type": "OFFER", "text": "EMI on every card", "details": [{"key": "product_id", "value": "nova-x-5g"}]},
        ], "needs_more_context": False},
        {"statements": [{"type": "WARRANTY", "text": "two years", "details": []}],
         "needs_more_context": False},
    ])
    res = await spotter.spot(turn(), [], "c-1")
    assert [s.id for s in res.statements] == ["s-0001", "s-0002"]
    assert res.statements[0].type == "PRICE"
    assert res.statements[0].speaker == "rep"
    assert res.statements[0].turn_id == "rep-t-001"
    assert res.statements[0].t_spoken_end == 3.5
    assert res.statements[0].details == {"product_id": "nova-x-5g", "price": 39999}
    assert res.needs_more_context is False
    # ids stay unique across calls on the same Spotter
    res2 = await spotter.spot(turn(tid="rep-t-002"), [], "c-1")
    assert res2.statements[0].id == "s-0003"

    call = client.aio.models.calls[0]
    assert call["model"] == settings.spot_model
    assert call["config"].response_mime_type == "application/json"
    assert call["config"].response_schema is not None
    system = call["config"].system_instruction
    assert "code-mixed Hindi-English in Roman or Devanagari script" in system
    assert load_pack("electronics").domain_prompt in system
    assert "nova-x-5g" in system
    assert "The Nova X 5G is 49,999 rupees." in system
    for t in load_pack("electronics").statement_types:
        assert t in system


async def test_customer_side_drops_non_customer_fact():
    spotter, _ = make([
        {"statements": [
            {"type": "PRICE", "text": "it is 39,999", "details": []},
            {"type": "CUSTOMER_FACT", "text": "I bought the Orbit Pro last month", "details": []},
        ], "needs_more_context": False},
    ])
    res = await spotter.spot(turn("customer", "I bought the Orbit Pro last month", "customer-t-001"),
                             [], "c-1")
    assert [s.type for s in res.statements] == ["CUSTOMER_FACT"]
    assert res.statements[0].speaker == "customer"
    assert res.statements[0].id == "s-0001"


async def test_needs_more_context_flag_and_history_in_prompt():
    spotter, client = make([{"statements": [], "needs_more_context": True}])
    hist = [turn("customer", "Tell me about the Nova X", "customer-t-001")]
    res = await spotter.spot(turn(text="The Nova X is"), hist, "c-1")
    assert res.statements == [] and res.needs_more_context is True
    contents = client.aio.models.calls[0]["contents"]
    assert "Tell me about the Nova X" in contents and "The Nova X is" in contents


# ---- live tests: need real credentials; run with `pytest -m live` ----

def _live_client():
    from google import genai
    if settings.use_vertex:
        if not settings.project:
            pytest.skip("no GCP project configured")
        return genai.Client(vertexai=True, project=settings.project, location=settings.location)
    key = os.environ.get("GOOGLE_API_KEY") or os.environ.get("GEMINI_API_KEY")
    if not key:
        pytest.skip("no API key configured")
    return genai.Client(api_key=key)


def _live_spotter():
    return Spotter(_live_client(), load_pack("electronics"), settings, CATALOG_HINT)


@pytest.mark.live
async def test_spot_price_en():
    res = await _live_spotter().spot(turn(text="The Nova X 5G is 39,999"), [], "c-1")
    assert [s.type for s in res.statements] == ["PRICE"]
    assert res.statements[0].details["product_id"] == "nova-x-5g"


@pytest.mark.live
async def test_spot_hinglish():
    res = await _live_spotter().spot(
        turn(text="Nova X ka price 39,999 hai, aur EMI har card pe milega"), [], "c-1")
    types = {s.type for s in res.statements}
    assert {"PRICE", "OFFER"} <= types


@pytest.mark.live
async def test_spot_babble_fragment():
    res = await _live_spotter().spot(turn(text="haan haan... woh wala... 500 rupees"), [], "c-1")
    assert res.statements == []


@pytest.mark.live
async def test_spot_needs_more_context():
    res = await _live_spotter().spot(turn(text="The Nova X is"), [], "c-1")
    assert res.needs_more_context is True


def test_detail_coercion_allow_list():
    from backend.spotter import _RawStatement

    def d(k, v):
        return _RawStatement(type="X", text="x", details=[{"key": k, "value": v}]).details_dict()[k]

    assert d("pincode", "560034") == "560034"
    assert d("price", "39,999") == 39999
    assert d("price", "₹ 39,999") == 39999
    assert d("storage", "256") == 256
    assert d("storage", "²") == "²"
    assert d("product_id", "123") == "123"
    # a reply that gave no usable value for what the customer asked (document calls)
    assert d("non_answer", "true") is True
    assert d("non_answer", "True") is True
    assert d("non_answer", "false") is False


async def _coro(v):
    return v


def _client_returning(text):
    return SimpleNamespace(aio=SimpleNamespace(models=SimpleNamespace(
        generate_content=lambda **kw: _coro(SimpleNamespace(text=text)))))


async def _raise(**kw):
    raise RuntimeError("api down")


@pytest.mark.parametrize("client", [
    _client_returning("{not json"),
    _client_returning(None),
    _client_returning('{"statements": 3}'),
    SimpleNamespace(aio=SimpleNamespace(models=SimpleNamespace(generate_content=_raise))),
], ids=["bad_json", "none_text", "schema_error", "client_raises"])
async def test_failures_give_empty_result(client):
    spotter = Spotter(client, load_pack("electronics"), settings, CATALOG_HINT)
    res = await spotter.spot(turn(), [], "c-1")
    assert res.statements == [] and res.needs_more_context is False


async def test_a_statement_in_the_non_answer_form_is_flagged_even_without_the_detail():
    # live: the model wrote `The conditions ... are: "If it doesn't get wet."` but left out
    # non_answer, so the checker judged it as an ordinary claim and called it CORRECT
    replies = [{"statements": [
        {"type": "POLICY", "text": 'The conditions for a warranty claim on the Orelven 14 are: "If it doesn\'t get wet."',
         "details": [{"key": "topic", "value": "warranty claim conditions"}]},
        {"type": "PRICE", "text": "The Serynd 16 costs Rs. 1,04,990.", "details": []},
    ], "needs_more_context": False}]
    doc = Spotter(FakeClient(replies), load_pack("document"), settings)
    res = await doc.spot(turn(text="If it doesn't get wet."), [], "c-1")
    assert res.statements[0].details["non_answer"] is True
    assert "non_answer" not in res.statements[1].details
    # a store call never asks for that form, so it is never flagged there
    store = Spotter(FakeClient([{"statements": [{"type": "PRICE", "text": 'The price is: "Ask me later."',
                                                 "details": []}], "needs_more_context": False}]),
                    load_pack("electronics"), settings)
    assert "non_answer" not in (await store.spot(turn(), [], "c-1")).statements[0].details


async def test_a_document_call_names_the_question_the_rep_is_replying_to():
    replies = [{"statements": [], "needs_more_context": False}] * 2
    doc = Spotter(FakeClient(replies), load_pack("document"), settings)
    history = [turn("customer", "Will warranty cover home pickup?", "c-1"), turn("rep", "Yes, it should.", "r-1"),
               turn("customer", "Um, do I still pay the diagnostic fee?", "c-2")]
    await doc.spot(turn(text="Don't change your mind."), history, "c-1")
    sent = doc.client.aio.models.calls[0]["contents"]
    assert "The rep is replying to the customer's question: Um, do I still pay the diagnostic fee?" in sent
    store = Spotter(FakeClient(replies), load_pack("electronics"), settings, CATALOG_HINT)
    await store.spot(turn(), history, "c-1")
    assert "replying to" not in store.client.aio.models.calls[0]["contents"]  # store prompts unchanged


async def test_a_quoted_concrete_value_is_not_forced_to_a_non_answer():
    # review: `The warranty ... is: "24 months."` is an answer; forcing non_answer made the checker
    # refuse CORRECT and fall back to a yellow "nothing backs this up" note
    replies = [{"statements": [
        {"type": "POLICY", "text": 'The hardware warranty for the Serynd 15 is: "24 months."', "details": []},
        {"type": "AVAILABILITY", "text": 'The answer to whether a savings account is needed is: "No."', "details": []},
        {"type": "PRICE", "text": 'The price of the Serynd 16 is: "It\'s high enough."',
         "details": [{"key": "non_answer", "value": "false"}]},
        {"type": "PRICE", "text": 'The price of the Orelven 15 is: "It\'s a lot."', "details": []},
    ], "needs_more_context": False}]
    doc = Spotter(FakeClient(replies), load_pack("document"), settings)
    res = await doc.spot(turn(text="24 months."), [], "c-1")
    assert "non_answer" not in res.statements[0].details
    assert "non_answer" not in res.statements[1].details
    assert res.statements[2].details["non_answer"] is False  # the model's own false wins
    assert res.statements[3].details["non_answer"] is True  # a missing flag on a vague reply is filled in
