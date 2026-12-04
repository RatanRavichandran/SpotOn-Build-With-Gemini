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
