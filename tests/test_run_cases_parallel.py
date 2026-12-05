"""The live case runner's own machinery, offline: per-case error attribution when cases run at
once, quota backoff, one ingest per document, and the --repeat summary and exit code."""
import asyncio
import json
import logging

import pytest

from scripts import run_cases as rc


class Quota(Exception):
    """Looks like google.genai.errors.ClientError for a 429."""
    code = 429

    def __init__(self):
        super().__init__("429 RESOURCE_EXHAUSTED. Resource exhausted, please try again later.")


class Sleeps:
    def __init__(self):
        self.calls: list[float] = []

    async def __call__(self, s):
        self.calls.append(s)


@pytest.fixture
def handlers():
    rc.install_log_handlers()
    yield
    rc.uninstall_log_handlers()


# ------------------------------------------------------------------ error attribution
async def test_a_pipeline_error_fails_only_the_case_it_happened_in(handlers):
    async def raising_case(case, env):
        async def turn():  # the call's own task, as CallSession spawns them
            await asyncio.sleep(0.01)
            logging.getLogger("backend.call").error("decide failed for s-0001")
        await asyncio.create_task(turn())
        await asyncio.sleep(0.03)
        return True, "quiet", []

    async def clean_case(case, env):
        await asyncio.sleep(0.05)  # still running while the other case logs its error
        return True, "quiet", []

    env = {"gate": rc.ModelGate(sleep=Sleeps())}
    (_, a), (_, b) = await asyncio.gather(
        rc.attempt_case({"id": "a"}, env, run=raising_case, sleep=Sleeps()),
        rc.attempt_case({"id": "b"}, env, run=clean_case, sleep=Sleeps()))
    assert a[0] is False and "pipeline errors: 1" in a[1]
    assert any("decide failed for s-0001" in r for r in a[2])
    assert b[0] is True and b[1] == "quiet"
    assert not any("decide failed" in r for r in b[2])


async def test_a_model_call_with_no_answer_is_counted_for_its_own_case(handlers):
    async def no_answer_case(case, env):
        logging.getLogger("backend.spotter").warning("spotter failed for turn t-1: TimeoutError()")
        return True, "quiet", []

    async def clean_case(case, env):
        await asyncio.sleep(0.01)
        return True, "quiet", []

    env = {"gate": rc.ModelGate(sleep=Sleeps())}
    (_, a), (_, b) = await asyncio.gather(
        rc.attempt_case({"id": "a"}, env, run=no_answer_case, sleep=Sleeps()),
        rc.attempt_case({"id": "b"}, env, run=clean_case, sleep=Sleeps()))
    assert a[0] is False and "model calls failed" in a[1]
    assert b == (True, "quiet", [])


# ------------------------------------------------------------------ quota backoff
async def test_a_429_is_retried_with_backoff_then_succeeds():
    sleeps = Sleeps()
    gate = rc.ModelGate(limit=4, retries=4, sleep=sleeps)
    calls = 0

    async def call():
        nonlocal calls
        calls += 1
        if calls < 3:
            raise Quota()
        return "ok"

    assert await gate.call(call) == "ok"
    assert calls == 3 and len(sleeps.calls) == 2
    assert sleeps.calls[1] > sleeps.calls[0] * 1.2  # exponential, jitter aside


async def test_a_non_quota_error_is_not_retried():
    gate = rc.ModelGate(sleep=Sleeps())
    calls = 0

    async def call():
        nonlocal calls
        calls += 1
        raise ValueError("bad json")

    with pytest.raises(ValueError):
        await gate.call(call)
    assert calls == 1


class Coded(Exception):
    """A google.genai APIError with an HTTP code other than 429 whose message mentions 429 or quota."""

    def __init__(self, code, msg):
        super().__init__(msg)
        self.code = code


async def test_an_error_with_another_code_is_not_retried_even_if_its_text_says_429_or_quota():
    sleeps = Sleeps()
    gate = rc.ModelGate(sleep=sleeps)
    for err in (Coded(400, "request 4291 invalid"), Coded(403, "quota project not set"),
                Coded(500, "internal error, see 429-xyz")):
        calls = 0

        async def call():
            nonlocal calls
            calls += 1
            raise err
        with pytest.raises(Coded):
            await gate.call(call)
        assert calls == 1
    assert sleeps.calls == []


async def test_a_persistent_429_makes_exactly_retries_plus_one_calls():
    sleeps = Sleeps()
    gate = rc.ModelGate(retries=3, sleep=sleeps)
    calls = 0

    async def call():
        nonlocal calls
        calls += 1
        raise Quota()

    with pytest.raises(Quota):
        await gate.call(call)
    assert calls == 4 and len(sleeps.calls) == 3


async def test_the_gate_bounds_concurrent_model_calls():
    gate = rc.ModelGate(limit=2, sleep=Sleeps())
    now = peak = 0

    async def call():
        nonlocal now, peak
        now += 1
        peak = max(peak, now)
        await asyncio.sleep(0.01)
        now -= 1

    await asyncio.gather(*(gate.call(call) for _ in range(6)))
    assert peak == 2


async def test_a_persistent_429_ends_fail_with_a_quota_message(handlers):
    gate = rc.ModelGate(retries=3, sleep=Sleeps())
    runs = 0

    async def always_429():
        raise Quota()

    async def case_hitting_quota(case, env):  # the spotter swallows the error and logs it
        nonlocal runs
        runs += 1
        try:
            await env["gate"].call(always_429)
        except Exception as e:
            logging.getLogger("backend.spotter").warning("spotter failed for turn t-1: %r", e)
        return True, "quiet", []

    sleeps = Sleeps()
    _, (ok, got, rows) = await rc.attempt_case({"id": "q"}, {"gate": gate}, run=case_hitting_quota, sleep=sleeps)
    assert ok is False
    assert "quota" in got
    assert runs == rc.RETRIES + 1
    assert any("quota" in r for r in rows)
    assert len(sleeps.calls) == rc.RETRIES  # the case waits before each new attempt


def test_quota_errors_are_recognised():
    assert rc.is_quota_error(Quota())
    assert rc.is_quota_error(Coded(429, "anything"))
    assert rc.is_quota_error(RuntimeError("RESOURCE_EXHAUSTED: try later"))
    assert rc.is_quota_error(RuntimeError("Quota exceeded for aiplatform.googleapis.com"))
    assert not rc.is_quota_error(TimeoutError())
    assert not rc.is_quota_error(ValueError("bad json"))
    # a code decides: other codes are never quota, whatever the message says
    assert not rc.is_quota_error(Coded(400, "RESOURCE_EXHAUSTED 429 Quota exceeded"))
    assert not rc.is_quota_error(Coded(403, "the quota project is not set"))
    # without a code, only the quota wordings count, not any "429" or "quota" in the text
    assert not rc.is_quota_error(RuntimeError("request id 4291"))
    assert not rc.is_quota_error(RuntimeError("set a quota project"))


async def test_the_gated_models_proxy_routes_generate_and_embed_through_the_gate():
    class Models:
        async def generate_content(self, **kw):
            return ("gen", kw)

        async def embed_content(self, **kw):
            return ("emb", kw)

    gate = rc.ModelGate(sleep=Sleeps())
    seen = []
    real = gate.call

    async def spy(fn, *a, **kw):
        seen.append(fn)
        return await real(fn, *a, **kw)
    gate.call = spy
    m = rc.GatedModels(Models(), gate)
    assert (await m.generate_content(model="x"))[0] == "gen"
    assert (await m.embed_content(model="y"))[0] == "emb"
    assert len(seen) == 2


# ------------------------------------------------------------------ ingest once
class FakeKBService:
    def __init__(self):
        self.ingests: list[str] = []
        self.loads: list[str] = []

    async def ingest_sample(self, kb_id, data):
        self.ingests.append(kb_id)
        await asyncio.sleep(0.01)  # others ask for the same document meanwhile
        return {"kb_id": kb_id}

    async def load(self, kb_id):
        self.loads.append(kb_id)
        return f"KB<{kb_id}>"


async def test_each_document_is_ingested_once_per_run():
    svc = FakeKBService()
    kbs = rc.KBCache(svc, read=lambda doc: b"%PDF")
    got = await asyncio.gather(*(kbs.get("tervelune-laptops") for _ in range(5)))
    assert got == ["KB<sample-tervelune-laptops>"] * 5
    assert svc.ingests == ["sample-tervelune-laptops"] and len(svc.loads) == 1
    await kbs.get("tervelune-laptops")  # a later repeat reuses it
    assert len(svc.ingests) == 1


async def test_two_documents_are_ingested_once_each():
    svc = FakeKBService()
    kbs = rc.KBCache(svc, read=lambda doc: b"%PDF")
    await asyncio.gather(*(kbs.get(d) for d in ["a-doc", "b-doc", "a-doc", "b-doc", "a-doc"]))
    assert sorted(svc.ingests) == ["sample-a-doc", "sample-b-doc"]


# ------------------------------------------------------------------ --repeat summary
def test_the_summary_counts_passes_and_flags_flaky_cases():
    results = {"steady": [(True, 2.0), (True, 4.0), (True, 3.0)],
               "flaky": [(True, 1.0), (False, 1.0), (True, 1.0)],
               "broken": [(False, 5.0), (False, 5.0), (False, 5.0)]}
    lines, code = rc.summarize(results, repeat=3, wall_s=42.0)
    text = "\n".join(lines)
    assert "3/3" in text and "steady" in text
    flaky = next(line for line in lines if "flaky" in line and "/3" in line)
    assert "FLAKY" in flaky and "2/3" in flaky
    broken = next(line for line in lines if "broken" in line and "/3" in line)
    assert "FAIL" in broken and "0/3" in broken and "FLAKY" not in broken
    steady = next(line for line in lines if "steady" in line)
    assert "3.0s" in steady  # mean seconds per run
    assert "42" in text  # total wall time
    assert code != 0


def test_the_summary_exits_zero_only_when_every_case_passed_every_time():
    assert rc.summarize({"a": [(True, 1.0)], "b": [(True, 1.0)]}, repeat=1, wall_s=1.0)[1] == 0
    assert rc.summarize({"a": [(True, 1.0)], "b": [(False, 1.0)]}, repeat=1, wall_s=1.0)[1] != 0
    assert rc.summarize({"a": [(True, 1.0), (False, 1.0)]}, repeat=2, wall_s=1.0)[1] != 0


def test_the_defaults_are_three_jobs_four_model_calls_one_repeat():
    args = rc.parse_args([])
    assert (args.jobs, args.model_concurrency, args.repeat) == (3, 4, 1)


# ------------------------------------------------------------------ a case that raises
async def test_a_case_that_raises_is_recorded_as_fail_and_the_run_goes_on(handlers, monkeypatch, capsys):
    cases = [{"id": "boom", "doc": "d", "expect": "quiet"}, {"id": "fine", "doc": "d", "expect": "quiet"},
             {"id": "quota", "doc": "d", "expect": "quiet"}]

    async def fake_attempt(case, env, run=None, sleep=None):
        if case["id"] == "boom":
            raise RuntimeError("CallSession crashed")
        if case["id"] == "quota":
            raise Quota()  # e.g. an ingest that outlasted the gate's retries
        return case, (True, "quiet", [])

    async def fake_env(model_concurrency, profile_mode="pinned"):
        return {"gate": rc.ModelGate(sleep=Sleeps())}
    monkeypatch.setattr(rc, "load_cases", lambda: cases)
    monkeypatch.setattr(rc, "attempt_case", fake_attempt)
    monkeypatch.setattr(rc, "build_env", fake_env)
    monkeypatch.setattr(rc, "check_gate_used", lambda env: [])
    code = await rc.main(["--repeat", "2"])
    out = capsys.readouterr().out
    assert code != 0
    assert "FAIL boom [run 1]: expected quiet, got runner error: RuntimeError" in out
    assert "CallSession crashed" in out
    quota_line = next(line for line in out.splitlines() if line.startswith("FAIL quota [run 1]"))
    assert "runner error" in quota_line and "(quota)" in quota_line
    assert "PASS  2/2  fine" in out and "FAIL  0/2  boom" in out  # the summary was printed
    assert "FAIL  0/2  quota" in out


# ------------------------------------------------------------------ the gate is engaged
class FakeModels:
    def __init__(self):
        self.calls = 0

    async def generate_content(self, **kw):
        self.calls += 1
        return "gen"

    async def embed_content(self, **kw):
        self.calls += 1
        return "emb"


class FakeChecker:
    def __init__(self):
        self.models = {"fast": FakeModels(), "slow": FakeModels()}

    def _get_models(self, kind):
        return self.models[kind]

    async def hedged(self, kind):  # as Checker._hedged reaches its models
        return await self._get_models(kind).generate_content(model="m", contents="c")


class FakeWithModels:
    def __init__(self):
        self._models = FakeModels()


class FakeClient:
    def __init__(self):
        self.aio = type("Aio", (), {"models": FakeModels()})()


async def test_gate_checker_routes_both_checker_models_through_the_gate():
    gate = rc.ModelGate(sleep=Sleeps())
    checker = rc.gate_checker(FakeChecker(), gate)
    assert await checker.hedged("fast") == "gen" and await checker.hedged("slow") == "gen"
    assert gate.used == {"checker": 2}


async def test_engage_gate_wraps_every_model_handle_and_counts_its_use():
    gate = rc.ModelGate(sleep=Sleeps())
    client, embedder, profiler, checker = FakeClient(), FakeWithModels(), FakeWithModels(), FakeChecker()
    client = rc.engage_gate(gate, client=client, embedder=embedder, profiler=profiler, checker=checker)
    await client.aio.models.generate_content(model="m")
    await embedder._models.embed_content(model="e")
    await profiler._models.generate_content(model="p")
    await checker.hedged("fast")
    assert gate.used == {"spotter": 1, "embedder": 1, "profiler": 1, "checker": 1}


def test_engage_gate_fails_loudly_when_a_handle_is_not_where_it_is_expected():
    gate = rc.ModelGate(sleep=Sleeps())
    with pytest.raises(RuntimeError, match="embedder"):
        rc.engage_gate(gate, client=FakeClient(), embedder=object(), profiler=FakeWithModels(),
                       checker=FakeChecker())
    with pytest.raises(RuntimeError, match="checker"):
        rc.engage_gate(gate, client=FakeClient(), embedder=FakeWithModels(), profiler=FakeWithModels(),
                       checker=object())


def test_a_run_whose_model_calls_bypassed_the_gate_is_flagged():
    gate = rc.ModelGate(sleep=Sleeps())
    gate.used.update({"spotter": 3, "embedder": 2, "profiler": 1})
    assert rc.check_gate_used({"gate": gate, "checks": 0}) == []  # no check ran: none expected
    missing = rc.check_gate_used({"gate": gate, "checks": 2})
    assert missing == ["checker"]


# ------------------------------------------------------------------ pinned profiles
class LiveProfiler:
    def __init__(self):
        self.calls = 0

    async def profile(self, pages):
        self.calls += 1
        return {"title": "live", "domain_prompt": "live sentence"}


class ProfilingKBService(FakeKBService):
    def __init__(self, profiler):
        super().__init__()
        self.profiler, self.profiles = profiler, []

    async def ingest_sample(self, kb_id, data):
        self.profiles.append(await self.profiler.profile(["page"]))
        return await super().ingest_sample(kb_id, data)


async def test_pinned_profiles_are_read_from_the_fixture_and_ask_no_model(tmp_path):
    (tmp_path / "a-doc.json").write_text('{"title": "pinned", "domain_prompt": "fixed"}', encoding="utf-8")
    live = LiveProfiler()
    svc = ProfilingKBService(rc.ProfileSource(live, "pinned", tmp_path))
    await rc.KBCache(svc, read=lambda doc: b"%PDF").get("a-doc")
    assert svc.profiles == [{"title": "pinned", "domain_prompt": "fixed"}] and live.calls == 0


async def test_a_missing_pinned_profile_fails_loudly(tmp_path):
    svc = ProfilingKBService(rc.ProfileSource(LiveProfiler(), "pinned", tmp_path))
    with pytest.raises(RuntimeError, match="--save-profiles"):
        await rc.KBCache(svc, read=lambda doc: b"%PDF").get("b-doc")


async def test_fresh_profile_asks_the_live_profiler_and_save_writes_the_fixture(tmp_path):
    live = LiveProfiler()
    svc = ProfilingKBService(rc.ProfileSource(live, "fresh", tmp_path))
    await rc.KBCache(svc, read=lambda doc: b"%PDF").get("a-doc")
    assert live.calls == 1 and svc.profiles[0]["title"] == "live" and not (tmp_path / "a-doc.json").exists()
    svc = ProfilingKBService(rc.ProfileSource(live, "save", tmp_path))
    await rc.KBCache(svc, read=lambda doc: b"%PDF").get("a-doc")
    assert json.loads((tmp_path / "a-doc.json").read_text(encoding="utf-8"))["title"] == "live"


def test_the_flags_choose_the_profile_mode_and_the_gate_check_follows_it():
    assert not rc.parse_args([]).fresh_profile
    assert rc.parse_args(["--fresh-profile"]).fresh_profile and rc.parse_args(["--save-profiles"]).save_profiles
    gate = rc.ModelGate(limit=1)
    gate.used.update({"spotter": 1, "embedder": 1})
    assert rc.check_gate_used({"gate": gate, "checks": 0, "profile_mode": "pinned"}) == []
    assert rc.check_gate_used({"gate": gate, "checks": 0, "profile_mode": "fresh"}) == ["profiler"]


def test_every_sample_with_cases_has_a_pinned_profile():
    docs = {c["doc"] for c in rc.load_cases()}
    assert docs and all((rc.PROFILES / f"{d}.json").exists() for d in docs)
