"""Rate limit, concurrency gate and their wiring into /ws/call."""
import pytest
from starlette.websockets import WebSocketDisconnect

from backend.limits import ConcurrencyGate, GateFull, RateLimiter, client_ip
from tests.test_call import START
from tests.test_main import ORIGIN, App


class Clock:
    def __init__(self):
        self.t = 1000.0

    def __call__(self):
        return self.t


def test_fourth_call_in_hour_refused():
    clock = Clock()
    rl = RateLimiter(3, clock)
    assert [rl.allow("1.2.3.4") for _ in range(4)] == [True, True, True, False]
    assert rl.allow("5.6.7.8")  # another client is unaffected


def test_window_slides():
    clock = Clock()
    rl = RateLimiter(3, clock)
    for _ in range(3):
        assert rl.allow("ip")
        clock.t += 600  # calls at 0, 10 and 20 minutes
    assert not rl.allow("ip")
    assert rl.minutes_until_allowed("ip") == 30  # the first call leaves the window at 60 minutes, now 30
    clock.t += 1800 - 1  # 59 min 59 s after the first call: still refused
    assert not rl.allow("ip")
    clock.t += 1
    assert rl.allow("ip") and not rl.allow("ip")  # one slot came back, not three


def test_refusals_are_not_counted_and_minutes_round_up():
    clock = Clock()
    rl = RateLimiter(1, clock)
    assert rl.allow("ip")
    clock.t += 30
    assert not rl.allow("ip") and not rl.allow("ip")
    assert rl.minutes_until_allowed("ip") == 60  # 59.5 minutes left, rounded up
    assert rl.minutes_until_allowed("other") == 0


def test_memory_is_bounded(monkeypatch):
    import backend.limits as limits

    monkeypatch.setattr(limits, "MAX_KEYS", 3)
    rl = RateLimiter(1, Clock())
    for i in range(10):
        rl.allow(f"ip{i}")
    assert len(rl._hits) <= 3


async def test_sixth_concurrent_refused():
    gate = ConcurrencyGate(5)
    async with gate, gate, gate, gate, gate:
        assert gate.active == 5
        with pytest.raises(GateFull):
            async with gate:
                pass
        assert gate.active == 5  # the refused entry did not leak a slot
    assert gate.active == 0
    async with gate:
        assert gate.active == 1


def test_client_ip_uses_the_hop_our_infrastructure_appended():
    assert client_ip("203.0.113.9", "10.0.0.1") == "203.0.113.9"
    # a client that forges X-Forwarded-For only controls the entries before the appended one
    assert client_ip("6.6.6.6, 203.0.113.9", "10.0.0.1") == "203.0.113.9"
    assert client_ip("6.6.6.6, 203.0.113.9, 130.211.0.1", "10.0.0.1", trusted_hops=2) == "203.0.113.9"
    assert client_ip(None, "10.0.0.1") == "10.0.0.1"
    assert client_ip("", None) == "unknown"
    assert client_ip("203.0.113.9", "10.0.0.1", trusted_hops=2) == "10.0.0.1"  # chain too short: peer


# ---------------------------------------------------------------- wiring
def _call(app, ip="203.0.113.9", **start):
    """One WebSocket call that is ended at once. Returns the first status event received."""
    with app.client.websocket_connect("/ws/call/c1", headers={"x-forwarded-for": ip}) as ws:
        ws.send_json({**START, **start})
        first = ws.receive_json()
        if first.get("state") == "live":
            ws.send_json({"type": "end"})
            assert ws.receive_json()["state"] == "ended"
        return first


def test_fourth_call_from_one_client_is_refused_with_the_wait():
    app = App()
    with app.client:
        assert [_call(app)["state"] for _ in range(3)] == ["live"] * 3
        refused = _call(app)
        assert refused["state"] == "ended" and refused["reason"] == "rate_limited"
        assert 1 <= refused["retry_after_min"] <= 60
        assert _call(app, ip="198.51.100.7")["state"] == "live"


def test_a_forged_first_hop_does_not_dodge_the_limit():
    app = App()
    with app.client:
        for i in range(3):
            assert _call(app, ip=f"10.0.0.{i}, 203.0.113.9")["state"] == "live"
        assert _call(app, ip="10.9.9.9, 203.0.113.9")["reason"] == "rate_limited"


def test_all_modes_share_the_same_three_calls():
    app = App()
    with app.client:
        for mode in ("replay", "talk", "live"):
            assert _call(app, mode=mode)["state"] == "live"
        assert _call(app, mode="talk")["reason"] == "rate_limited"


def test_a_valid_test_token_skips_the_per_client_limit():
    app = App(test_harness_token="harness-secret-value")
    with app.client:
        for _ in range(5):
            first = _call(app, source="test", source_token="harness-secret-value")
            assert first["state"] == "live"
        assert _call(app, source="test", source_token="wrong")["state"] == "live"  # counts: 1st of 3
        assert _call(app)["state"] == "live" and _call(app)["state"] == "live"
        assert _call(app)["reason"] == "rate_limited"


def test_sixth_concurrent_call_gets_busy_and_the_socket_closes():
    app = App(max_concurrent=2, calls_per_ip_hour=100)
    with app.client:
        with app.client.websocket_connect("/ws/call/a") as one, app.client.websocket_connect("/ws/call/b") as two:
            for ws in (one, two):
                ws.send_json(START)
                assert ws.receive_json()["state"] == "live"
            with app.client.websocket_connect("/ws/call/c") as three:
                three.send_json(START)
                assert three.receive_json() == {"type": "status", "state": "ended", "reason": "busy"}
                with pytest.raises(WebSocketDisconnect):
                    three.receive_json()
            one.send_json({"type": "end"})
            assert one.receive_json()["state"] == "ended"
        with app.client.websocket_connect("/ws/call/d") as four:  # a slot is free again
            four.send_json(START)
            assert four.receive_json()["state"] == "live"


def test_a_busy_refusal_does_not_use_up_a_rate_limit_slot():
    app = App(max_concurrent=1, calls_per_ip_hour=1)
    with app.client:
        with app.client.websocket_connect("/ws/call/a") as one:
            one.send_json(START)
            assert one.receive_json()["state"] == "live"
            with app.client.websocket_connect("/ws/call/b", headers={"x-forwarded-for": "198.51.100.1"}) as two:
                two.send_json(START)
                assert two.receive_json()["reason"] == "busy"
        assert _call(app, ip="198.51.100.1")["state"] == "live"


def test_disallowed_origin_rejected():
    app = App()
    with app.client:
        with pytest.raises(WebSocketDisconnect) as e:
            with app.client.websocket_connect("/ws/call/c1", headers={"origin": "https://evil.example"}):
                pass
        assert e.value.code == 1008
        with app.client.websocket_connect("/ws/call/c1", headers={"origin": ORIGIN}) as ws:
            ws.send_json(START)
            assert ws.receive_json()["state"] == "live"


# ---------------------------------------------------------------- judge token
def test_a_valid_judge_token_skips_the_per_client_limit_but_not_the_source_rule():
    app = App(judge_token="judge-secret-value", test_harness_token="harness-secret-value")
    with app.client:
        for _ in range(5):
            assert _call(app, judge_token="judge-secret-value", source="test")["state"] == "live"
    for _, start in app.logger.started:
        assert "source" not in start  # a judge token never makes a call a test call
        assert "judge_token" not in start and "source_token" not in start


@pytest.mark.parametrize("sent", ["wrong", "", None, 5])
def test_a_wrong_or_empty_judge_token_does_not_skip_the_limit(sent):
    app = App(judge_token="judge-secret-value")
    with app.client:
        for _ in range(3):
            assert _call(app, judge_token=sent)["state"] == "live"
        assert _call(app, judge_token=sent)["reason"] == "rate_limited"


@pytest.mark.parametrize("sent", ["", "anything", None])
def test_an_empty_server_token_disables_the_judge_path(sent):
    app = App(judge_token="")
    with app.client:
        for _ in range(3):
            _call(app, judge_token=sent)
        assert _call(app, judge_token=sent)["reason"] == "rate_limited"


def test_a_judge_still_takes_a_concurrency_slot():
    app = App(judge_token="judge-secret-value", max_concurrent=1)
    with app.client:
        with app.client.websocket_connect("/ws/call/a") as one:
            one.send_json(START)
            assert one.receive_json()["state"] == "live"
            with app.client.websocket_connect("/ws/call/b") as two:
                two.send_json({**START, "judge_token": "judge-secret-value"})
                assert two.receive_json()["reason"] == "busy"


def test_the_limits_come_from_settings():
    app = App(calls_per_ip_hour=1)
    with app.client:
        assert _call(app)["state"] == "live"
        assert _call(app)["reason"] == "rate_limited"


def test_judge_token_is_read_from_the_environment(monkeypatch):
    from config.settings import Settings

    monkeypatch.setenv("JUDGE_TOKEN", "from-env")
    monkeypatch.setenv("CALLS_PER_IP_HOUR", "7")
    monkeypatch.setenv("MAX_CONCURRENT", "9")
    s = Settings(_env_file=None)
    assert (s.judge_token, s.calls_per_ip_hour, s.max_concurrent) == ("from-env", 7, 9)
