import json
import os
import time
from datetime import date

import pytest
from pydantic import ValidationError

from agents.checker.agent import CallContext, Checker, build_instruction
from agents.checker.store import MemoryStore
from agents.checker.tools import make_tools
from backend.models import CheckResult, Source, Statement
from config.pack import load_pack
from config.settings import settings


def _stmt(type_="PRICE", text="The Nova X 5G is 39,999 rupees."):
    return Statement(id="s1", speaker="rep", type=type_, text=text,
                     details={}, turn_id="t1", t_spoken_end=1.0)


CTX = CallContext(customer_id="CUS-001", product_in_focus="nova-x-5g", lang="en")

GOOD = {
    "id": "s1", "speaker": "rep", "type": "PRICE", "text": "The Nova X 5G is 39,999 rupees.",
    "details": {}, "result": "WRONG", "confidence": 0.95, "seriousness": "HIGH",
    "sources": [{"from": "products", "record": "nova-x-5g", "field": "price", "value": 42999}],
    "right_fact": "The Nova X 5G costs 42,999.", "say_this": "It is 42,999.",
}


def _no_source():
    return {**GOOD, "sources": []}


class Stub:
    def __init__(self, *replies):
        self.replies = list(replies)
        self.calls = []

    async def __call__(self, stmt, ctx, feedback=None):
        self.calls.append(feedback)
        r = self.replies.pop(0)
        if isinstance(r, BaseException):
            raise r
        return r if isinstance(r, str) else json.dumps(r)


@pytest.fixture(scope="module")
def pack():
    return load_pack("electronics")


@pytest.fixture(scope="module")
def tools():
    store = MemoryStore.from_seed("data/seed")
    return make_tools(store, lambda q: [], today=date(2026, 12, 4))


def mk(tools, pack, stub):
    return Checker(tools, pack, settings, runner=stub)


async def test_valid_first_try(tools, pack):
    stub = Stub(GOOD)
    r = await mk(tools, pack, stub).check(_stmt(), CTX)
    assert r.result == "WRONG" and r.sources[0].value == "42999"
    assert len(stub.calls) == 1


async def test_fenced_json_is_parsed(tools, pack):
    stub = Stub("```json\n" + json.dumps(GOOD) + "\n```")
    r = await mk(tools, pack, stub).check(_stmt(), CTX)
    assert r.result == "WRONG"


async def test_retry_once_when_no_source(tools, pack):
    stub = Stub(_no_source(), GOOD)
    r = await mk(tools, pack, stub).check(_stmt(), CTX)
    assert r.result == "WRONG" and r.sources
    assert len(stub.calls) == 2
    assert stub.calls[0] is None and "source" in stub.calls[1].lower()


async def test_gives_cant_tell_after_two_failures(tools, pack):
    stub = Stub(_no_source(), "not json at all")
    r = await mk(tools, pack, stub).check(_stmt(), CTX)
    assert r.result == "CANT_TELL" and r.confidence == 0 and r.sources == []
    assert len(stub.calls) == 2
    assert r.id == "s1" and r.text == _stmt().text and r.speaker == "rep"


async def test_cant_tell_without_sources_is_valid_first_time(tools, pack):
    stub = Stub({**GOOD, "result": "CANT_TELL", "confidence": 0.2, "sources": []})
    r = await mk(tools, pack, stub).check(_stmt(), CTX)
    assert r.result == "CANT_TELL" and len(stub.calls) == 1


async def test_hallucinated_result_label_triggers_retry(tools, pack):
    stub = Stub({**GOOD, "result": "INCORRECT"}, GOOD)
    r = await mk(tools, pack, stub).check(_stmt(), CTX)
    assert r.result == "WRONG" and len(stub.calls) == 2
    assert "result" in stub.calls[1]


async def test_runner_exception_counts_as_failed_attempt(tools, pack):
    stub = Stub(RuntimeError("boom"), GOOD)
    r = await mk(tools, pack, stub).check(_stmt(), CTX)
    assert r.result == "WRONG" and len(stub.calls) == 2


async def test_runner_exception_twice_gives_cant_tell(tools, pack):
    stub = Stub(TimeoutError(), RuntimeError("boom"))
    r = await mk(tools, pack, stub).check(_stmt(), CTX)
    assert r.result == "CANT_TELL" and r.confidence == 0 and r.sources == []


async def test_cancellation_is_not_swallowed(tools, pack):
    import asyncio
    stub = Stub(asyncio.CancelledError())
    with pytest.raises(asyncio.CancelledError):
        await mk(tools, pack, stub).check(_stmt(), CTX)


def test_models_literals_and_coercion():
    with pytest.raises(ValidationError):
        CheckResult.model_validate({**GOOD, "result": "INCORRECT"})
    with pytest.raises(ValidationError):
        CheckResult.model_validate({**GOOD, "seriousness": "SEVERE"})
    assert Source(**{"from": "p", "record": "r", "field": "f", "value": 42999}).value == "42999"
    assert Source(**{"from": "p", "record": "r", "field": "f", "value": 1.5}).value == "1.5"
    cr = CheckResult.model_validate(GOOD)
    dumped = cr.model_dump()
    assert dumped["sources"][0]["from"] == "products"
    assert "from_" not in dumped["sources"][0]


def test_adk_builds_declarations_for_all_seven_tools(tools):
    from google.adk.tools import FunctionTool
    assert len(tools) == 7
    for fn in tools:
        decl = FunctionTool(fn)._get_declaration()
        schema = decl.parameters_json_schema
        assert decl.name == fn.__name__
        assert schema["properties"], fn.__name__
        assert all(p["type"] in ("string", "integer") for p in schema["properties"].values())


def test_instruction_carries_required_rules(pack):
    text = build_instruction(pack, "en", date(2026, 12, 4))
    low = text.lower()
    assert "eligibility_unverified" in text and "not confirmed" in low
    assert "OFF-12" in text and "any card" in low
    assert "only allowed citations" in low
    assert "2026-12-04" in text and "expired" in low
    assert "volt electronics" in low  # pack domain prompt
    assert "PRICE" in text  # statement types from the pack
    hi = build_instruction(pack, "hi-en", date(2026, 12, 4))
    assert "Hinglish" in hi


# ---------------------------------------------------------------- live (demo moments)
_HAS_CREDS = bool(settings.project) or bool(os.environ.get("GOOGLE_API_KEY"))
live = pytest.mark.skipif(not _HAS_CREDS, reason="no GCP credentials / API key")


@pytest.fixture
def live_checker(pack):
    store = MemoryStore.from_seed("data/seed")
    tl = make_tools(store, lambda q: [])
    return Checker(tl, pack, settings)


async def _timed(checker, stmt, ctx):
    t0 = time.perf_counter()
    r = await checker.check(stmt, ctx)
    dt = time.perf_counter() - t0
    print(f"\n[{stmt.type}] {r.result} {r.seriousness} conf={r.confidence} latency={dt:.2f}s")
    assert dt < 3.0
    return r


def _records(r):
    return {s.record for s in r.sources}


@pytest.mark.live
@live
async def test_live_price_wrong(live_checker):
    r = await _timed(live_checker, _stmt(), CTX)
    assert r.result == "WRONG" and r.seriousness == "HIGH"
    assert "nova-x-5g" in _records(r)
    assert "42,999" in (r.right_fact or "") or "42999" in (r.right_fact or "")


@pytest.mark.live
@live
async def test_live_customer_fact(live_checker):
    st = _stmt("CUSTOMER_FACT", "I bought the extended warranty with my phone.")
    r = await _timed(live_checker, st, CTX)
    assert r.result in ("WRONG", "PARTLY_RIGHT")
    assert "CUS-001" in _records(r)


@pytest.mark.live
@live
async def test_live_offer_any_card(live_checker):
    st = _stmt("OFFER", "You get no-cost EMI on any card.")
    r = await _timed(live_checker, st, CTX)
    assert r.result in ("WRONG", "AGAINST_RULES") and r.seriousness == "HIGH"
    assert "OFF-12" in _records(r)


@pytest.mark.live
@live
async def test_live_stock_correct(live_checker):
    st = _stmt("STOCK", "The blue 256 GB Nova X 5G is in stock at Koramangala.")
    r = await _timed(live_checker, st, CTX)
    assert r.result == "CORRECT"


@pytest.mark.live
@live
async def test_live_hinglish_price(live_checker):
    st = _stmt("PRICE", "Nova X 5G ka price sirf 39,999 rupaye hai.")
    ctx = CallContext(customer_id="CUS-001", product_in_focus="nova-x-5g", lang="hi-en")
    r = await _timed(live_checker, st, ctx)
    assert r.result == "WRONG"
    hindi = ("hai", "hain", "ka", "ki", "ke", "rupaye", "sahi", "nahi", "kimat", "daam", "se")
    assert any(w in (r.say_this or "").lower().split() for w in hindi)


# ---------------------------------------------------------------- fix round 1
class FakeClock:
    def __init__(self):
        self.t = 100.0

    def __call__(self):
        return self.t


async def test_prose_around_json_is_parsed(tools, pack):
    stub = Stub("Here is my verdict:\n" + json.dumps(GOOD) + "\nHope that helps.")
    r = await mk(tools, pack, stub).check(_stmt(), CTX)
    assert r.result == "WRONG" and len(stub.calls) == 1


async def test_echo_fields_overwritten_from_input(tools, pack):
    mutated = {**GOOD, "id": "evil", "speaker": "customer", "type": "OFFER", "text": "changed",
               "details": {"x": 1}}
    r = await mk(tools, pack, Stub(mutated)).check(_stmt(), CTX)
    st = _stmt()
    assert (r.id, r.speaker, r.type, r.text, r.details) == (st.id, st.speaker, st.type,
                                                           st.text, st.details)
    assert r.result == "WRONG" and r.confidence == 0.95


async def test_retry_feedback_error_is_truncated(tools, pack):
    stub = Stub("{" + "x" * 5000 + "}", GOOD)
    await mk(tools, pack, stub).check(_stmt(), CTX)
    assert len(stub.calls[1]) < 800


async def test_timeout_gives_fallback_without_retry(tools, pack):
    stub = Stub(TimeoutError(), GOOD)
    r = await mk(tools, pack, stub).check(_stmt(), CTX)
    assert r.result == "CANT_TELL" and len(stub.calls) == 1


async def test_real_timeout_cancels_and_falls_back(tools, pack):
    import asyncio

    async def hang(stmt, ctx, feedback=None):
        await asyncio.sleep(30)

    c = Checker(tools, pack, settings, runner=hang, timeout_s=0.02)
    r = await c.check(_stmt(), CTX)
    assert r.result == "CANT_TELL"


async def test_second_attempt_gets_only_remaining_budget(tools, pack, monkeypatch):
    import agents.checker.agent as mod
    clock = FakeClock()
    seen = []
    real = mod.asyncio.wait_for

    async def spy(aw, timeout):
        seen.append(timeout)
        return await real(aw, timeout)

    monkeypatch.setattr(mod.asyncio, "wait_for", spy)

    class Slow(Stub):
        async def __call__(self, stmt, ctx, feedback=None):
            clock.t += 3.0
            return await super().__call__(stmt, ctx, feedback)

    stub = Slow(_no_source(), GOOD)
    c = Checker(tools, pack, settings, runner=stub, timeout_s=7.0, clock=clock)
    r = await c.check(_stmt(), CTX)
    assert r.result == "WRONG" and len(stub.calls) == 2
    assert seen == [7.0, 4.0]


async def test_no_second_attempt_when_budget_spent(tools, pack):
    clock = FakeClock()

    class Slow(Stub):
        async def __call__(self, stmt, ctx, feedback=None):
            clock.t += 8.0
            return await super().__call__(stmt, ctx, feedback)

    stub = Slow("garbage", GOOD)
    c = Checker(tools, pack, settings, runner=stub, timeout_s=7.0, clock=clock)
    r = await c.check(_stmt(), CTX)
    assert r.result == "CANT_TELL" and len(stub.calls) == 1


def test_default_timeout_comes_from_settings(tools, pack):
    assert settings.check_timeout_s == 7.0
    assert Checker(tools, pack, settings).timeout_s == 7.0


class _Ev:
    def __init__(self, text):
        from google.genai import types
        self.content = types.Content(role="model", parts=[types.Part(text=text)])

    def is_final_response(self):
        return True


class _FakeSessions:
    def __init__(self, fail_delete=False):
        self.deleted = []
        self.fail_delete = fail_delete

    async def create_session(self, *, app_name, user_id, session_id):
        class S:
            id = session_id
        return S()

    async def delete_session(self, *, app_name, user_id, session_id):
        self.deleted.append(session_id)
        if self.fail_delete:
            raise RuntimeError("delete failed")


class _FakeAdkRunner:
    def __init__(self, mode, sessions):
        self.mode, self.session_service = mode, sessions

    async def run_async(self, *, user_id, session_id, new_message):
        import asyncio
        if self.mode == "raise":
            raise RuntimeError("model down")
        if self.mode == "hang":
            await asyncio.sleep(30)
        yield _Ev(json.dumps(GOOD))


def _adk_checker(tools, pack, mode, **kw):
    sessions = _FakeSessions(kw.pop("fail_delete", False))
    c = Checker(tools, pack, settings.model_copy(update={"check_engine": "adk"}), **kw)
    c._adk["en"] = _FakeAdkRunner(mode, sessions)
    return c, sessions


async def test_session_deleted_after_success(tools, pack):
    c, s = _adk_checker(tools, pack, "ok")
    r = await c.check(_stmt(), CTX)
    assert r.result == "WRONG" and len(s.deleted) == 1


async def test_session_deleted_after_runner_exception(tools, pack):
    c, s = _adk_checker(tools, pack, "raise")
    r = await c.check(_stmt(), CTX)
    assert r.result == "CANT_TELL" and len(s.deleted) == 2  # one per attempt


async def test_session_deleted_after_timeout(tools, pack):
    c, s = _adk_checker(tools, pack, "hang", timeout_s=0.05)
    r = await c.check(_stmt(), CTX)
    assert r.result == "CANT_TELL" and len(s.deleted) == 1


async def test_delete_failure_does_not_mask_result(tools, pack):
    c, s = _adk_checker(tools, pack, "ok", fail_delete=True)
    r = await c.check(_stmt(), CTX)
    assert r.result == "WRONG" and len(s.deleted) == 1


# ---------------------------------------------------------------- direct (one model call) engine
VERDICT = {"result": "WRONG", "confidence": 0.95, "seriousness": "HIGH",
           "sources": [{"from": "products", "record": "nova-x-5g", "field": "price", "value": "42999"}],
           "right_fact": "The Nova X 5G costs 42,999.", "say_this": "It is 42,999."}


class FakeModels:
    def __init__(self, *replies):
        self.replies, self.calls = list(replies), []

    async def generate_content(self, *, model, contents, config):
        self.calls.append({"model": model, "contents": contents, "config": config})
        r = self.replies.pop(0)
        if isinstance(r, BaseException):
            raise r
        return type("Resp", (), {"text": r if isinstance(r, str) else json.dumps(r)})()


def direct_checker(tools, pack, *replies, **kw):
    ch = Checker(tools, pack, settings, **kw)
    ch._models = {"fast": FakeModels(*replies), "slow": FakeModels()}
    return ch


def test_direct_instruction_keeps_the_rulings(pack):
    text = build_instruction(pack, "en", date(2026, 12, 4), direct=True)
    low = text.lower()
    assert "eligibility_unverified" in text and "not confirmed" in low and "OFF-12" in text
    assert "only allowed citations" in low and "2026-12-04" in text
    assert "call tools" not in low and "records" in low


async def test_direct_check_makes_one_model_call_with_the_facts(tools, pack):
    ch = direct_checker(tools, pack, VERDICT)
    st = Statement(id="s1", speaker="rep", type="PRICE", text="The Nova X 5G is 39,999 rupees.",
                   details={"product_id": "nova-x-5g"}, turn_id="t1", t_spoken_end=1.0)
    r = await ch.check(st, CTX)
    assert r.result == "WRONG" and r.id == "s1" and r.sources[0].record == "nova-x-5g"
    assert len(ch._models['fast'].calls) == 1
    call = ch._models['fast'].calls[0]
    assert call["model"] == settings.check_fast_model
    assert "42999" in call["contents"] and "39,999" in call["contents"]
    cfg = call["config"]
    assert cfg.response_mime_type == "application/json" and cfg.response_json_schema
    assert cfg.thinking_config is not None and cfg.temperature == 0


async def test_direct_check_retries_once_on_a_bad_reply_then_gives_up(tools, pack):
    ch = direct_checker(tools, pack, {**VERDICT, "sources": []}, VERDICT)
    r = await ch.check(_stmt(), CTX)
    assert r.result == "WRONG" and len(ch._models['fast'].calls) == 2
    assert "source" in ch._models['fast'].calls[1]["contents"].lower()


async def test_direct_check_does_not_retry_after_a_timeout(tools, pack):
    import asyncio

    class Slow(FakeModels):
        async def generate_content(self, **kw):
            self.calls.append(kw)
            await asyncio.sleep(5)

    ch = Checker(tools, pack, settings, timeout_s=0.05)
    ch._models = {"fast": Slow(), "slow": Slow()}
    r = await ch.check(_stmt(), CTX)
    assert r.result == "CANT_TELL" and len(ch._models['fast'].calls) == 1


def test_default_engine_is_direct_and_adk_stays_selectable(tools, pack):
    assert Checker(tools, pack, settings)._runner.__name__ == "_direct_run"
    adk = Checker(tools, pack, settings.model_copy(update={"check_engine": "adk"}))
    assert adk._runner.__name__ == "_adk_run"


# ---------------------------------------------------------------- hedging between two models
def hedged(tools, pack, fast, slow, hedge_s=0.05):
    cfg = settings.model_copy(update={"check_hedge_s": hedge_s})
    ch = Checker(tools, pack, cfg)
    ch._models = {"fast": fast, "slow": slow}
    return ch


async def test_a_failing_fast_model_hands_over_to_the_slow_one_at_once(tools, pack):
    fast = FakeModels(RuntimeError("429 RESOURCE_EXHAUSTED"))
    slow = FakeModels(VERDICT)
    t0 = time.perf_counter()
    r = await hedged(tools, pack, fast, slow, hedge_s=5.0).check(_stmt(), CTX)
    assert r.result == "WRONG" and time.perf_counter() - t0 < 1.0
    assert slow.calls[0]["model"] == settings.check_model


async def test_a_stalled_fast_model_is_hedged_after_the_delay(tools, pack):
    import asyncio

    class Stalled(FakeModels):
        async def generate_content(self, **kw):
            self.calls.append(kw)
            await asyncio.sleep(10)

    fast, slow = Stalled(), FakeModels(VERDICT)
    r = await hedged(tools, pack, fast, slow).check(_stmt(), CTX)
    assert r.result == "WRONG" and len(fast.calls) == 1 and len(slow.calls) == 1


async def test_a_prompt_fast_answer_never_calls_the_slow_model(tools, pack):
    slow = FakeModels(VERDICT)
    r = await hedged(tools, pack, FakeModels(VERDICT), slow, hedge_s=5.0).check(_stmt(), CTX)
    assert r.result == "WRONG" and slow.calls == []


async def test_both_models_failing_is_an_attempt_error_then_cant_tell(tools, pack):
    boom = lambda: FakeModels(RuntimeError("a"), RuntimeError("b"))  # noqa: E731
    r = await hedged(tools, pack, boom(), boom()).check(_stmt(), CTX)
    assert r.result == "CANT_TELL"


def test_credentials_are_loaded_once_and_shared(monkeypatch):
    import agents.checker.agent as agent

    loads = []

    def fake_load():
        loads.append(1)
        return object()

    monkeypatch.setattr(agent, "_load_credentials", fake_load)
    monkeypatch.setattr(agent, "_creds", None)
    vertex = settings.model_copy(update={"use_vertex": True})
    assert agent.warm_up(vertex) is agent.warm_up(vertex) and loads == [1]
    monkeypatch.setattr(agent, "_creds", None)
    assert agent.warm_up(settings.model_copy(update={"use_vertex": False})) is None and loads == [1]
