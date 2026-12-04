import asyncio
import json
from types import SimpleNamespace

from scripts.replay import CHUNK_BYTES, frames, replay


def test_frames_are_40ms_with_channel_byte():
    assert CHUNK_BYTES == 1280  # 40 ms of 16 kHz 16-bit mono
    pcm = bytes(range(256)) * 11  # 2816 bytes = 2 full chunks + 256-byte tail
    out = list(frames(pcm, channel=1))
    assert [len(f) for f in out] == [1281, 1281, 257]
    assert all(f[0] == 1 for f in out)
    assert b"".join(f[1:] for f in out) == pcm


async def test_replay_waits_for_summary_and_never_prints_the_approval_capability(monkeypatch, capsys):
    class Socket:
        ended = asyncio.Event()

        async def __aenter__(self):
            return self

        async def __aexit__(self, *_):
            pass

        async def send(self, text):
            if json.loads(text)["type"] == "end":
                self.ended.set()

        async def __aiter__(self):
            await self.ended.wait()
            yield json.dumps({"type": "status", "state": "ended"})
            await asyncio.sleep(0.03)
            yield json.dumps({"type": "summary", "summary": {"checked": 1},
                              "action": {"call_id": "saved-id", "token": "secret"}})

    monkeypatch.setattr("websockets.asyncio.client.connect", lambda _: Socket())
    monkeypatch.setattr("scripts.replay.read_pcm", lambda _: b"")
    await replay(SimpleNamespace(url="ws://localhost", call_id="demo", wav_rep="a.wav",
                                 wav_customer=None, customer_id="CUS-001", lang="en", tail_s=0.001))
    out = capsys.readouterr().out
    assert '"type": "summary"' in out
    assert "secret" not in out and "saved-id" not in out


class _FakeSocket:
    """A server that sends one note, then a summary after the end message."""
    sent: list = []

    def __init__(self):
        self.ended = asyncio.Event()

    async def __aenter__(self):
        return self

    async def __aexit__(self, *_):
        pass

    async def send(self, data):
        if isinstance(data, str):
            self.sent.append(json.loads(data))
            if json.loads(data)["type"] == "end":
                self.ended.set()

    async def __aiter__(self):
        yield json.dumps({"type": "note", "note": {"id": "n1", "latency_ms": 2500}})
        await self.ended.wait()
        yield json.dumps({"type": "summary", "summary": {"checked": 1}, "action": {"token": "secret"}})


async def test_run_test_call_writes_a_jsonl_with_header_and_t_recv(monkeypatch, tmp_path):
    import numpy as np

    from scripts import replay as r
    from scripts.tts_calls import write_wav

    audio = tmp_path / "audio" / "t-1"
    write_wav(audio / "rep.wav", np.zeros(1600, np.float32))
    write_wav(audio / "customer.wav", np.zeros(1600, np.float32))
    calls = tmp_path / "calls"
    calls.mkdir()
    (calls / "t-1.json").write_text(json.dumps({"id": "t-1", "customer_id": "CUS-002", "lang": "hi-en", "turns": []}))
    _FakeSocket.sent = []
    monkeypatch.setattr("websockets.asyncio.client.connect", lambda _: _FakeSocket())
    monkeypatch.setattr(r, "AUDIO_DIR", tmp_path / "audio")
    monkeypatch.setattr(r, "CALLS_DIR", calls)
    monkeypatch.setenv("SPOT_ON_TEST_TOKEN", "tok")
    args = SimpleNamespace(url="ws://localhost", runs=str(tmp_path / "runs"), tail_s=0.001, noise="off", source="test")

    path = await r.run_test_call(args, "t-1")

    assert path.name == "t-1__off.jsonl"
    rows = [json.loads(line) for line in path.read_text(encoding="utf-8").splitlines()]
    assert rows[0]["type"] == "run" and rows[0]["call_id"] == "t-1" and rows[0]["noise"] == "off"
    assert [row["type"] for row in rows[1:]] == ["note", "summary"]
    assert all(isinstance(row["t_recv"], float) for row in rows[1:])
    assert "secret" not in path.read_text(encoding="utf-8")
    start = _FakeSocket.sent[0]
    assert start["script_id"] == "t-1" and start["customer_id"] == "CUS-002" and start["lang"] == "hi-en"
    assert start["source"] == "test" and start["source_token"] == "tok" and start["noise"] == "off"


def test_add_noise_matches_the_level_snr():
    import numpy as np

    from scripts.replay import add_noise

    clean = (np.sin(np.arange(16000) / 9) * 3000).astype("<i2").tobytes()
    assert add_noise(clean, "off") == clean
    out = np.frombuffer(add_noise(clean, "very_busy"), dtype="<i2").astype(float)
    x = np.frombuffer(clean, dtype="<i2").astype(float)
    snr = 20 * np.log10(np.sqrt(np.mean(x**2)) / np.sqrt(np.mean((out - x) ** 2)))
    assert abs(snr - 10) < 0.3


def test_the_test_token_is_not_sent_over_plain_ws_to_a_remote_host():
    import pytest

    from scripts.replay import check_token_transport

    check_token_transport("wss://spot-on.example.run.app")
    check_token_transport("ws://localhost:8080")
    check_token_transport("ws://127.0.0.1:8080")
    with pytest.raises(SystemExit):
        check_token_transport("ws://spot-on.example.run.app")


async def test_replay_refuses_the_token_over_remote_ws(monkeypatch):
    import pytest

    from scripts import replay as r

    monkeypatch.setenv("SPOT_ON_TEST_TOKEN", "tok")
    monkeypatch.setattr(r, "read_pcm", lambda _: b"")
    monkeypatch.setattr("websockets.asyncio.client.connect", lambda _: _FakeSocket())
    args = SimpleNamespace(url="ws://remote.example", call_id="x", wav_rep="a", wav_customer=None,
                           customer_id="CUS-001", lang="en", tail_s=0.001, source="test")
    with pytest.raises(SystemExit):
        await r.replay(args)
