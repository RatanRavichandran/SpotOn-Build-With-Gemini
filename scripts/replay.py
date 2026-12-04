"""Minimal call replay: stream rep/customer WAVs over /ws/call/{id} in real time, print events.

Usage: python scripts/replay.py --url ws://localhost:8080 --wav-rep rep.wav [--wav-customer c.wav]
WAVs must be 16 kHz mono 16-bit PCM. Task 15 extends this (test calls, noise, JSONL output).
"""
import argparse
import asyncio
import json
import time
import uuid
import wave
from collections.abc import Iterator

CHUNK_MS = 40
CHUNK_BYTES = 16000 * 2 * CHUNK_MS // 1000  # 1280
REP, CUSTOMER = 0, 1
SUMMARY_TIMEOUT_S = 30.0


def read_pcm(path: str) -> bytes:
    with wave.open(path, "rb") as w:
        if (w.getframerate(), w.getnchannels(), w.getsampwidth()) != (16000, 1, 2):
            raise SystemExit(f"{path}: WAV must be 16 kHz mono 16-bit PCM")
        return w.readframes(w.getnframes())


def frames(pcm: bytes, channel: int) -> Iterator[bytes]:
    """40 ms binary frames: byte 0 = channel, then PCM16LE."""
    for i in range(0, len(pcm), CHUNK_BYTES):
        yield bytes([channel]) + pcm[i:i + CHUNK_BYTES]


async def stream(ws, pcm: bytes, channel: int) -> None:
    t0 = time.monotonic()
    for n, frame in enumerate(frames(pcm, channel)):
        await ws.send(frame)
        await asyncio.sleep(max(0.0, t0 + (n + 1) * CHUNK_MS / 1000 - time.monotonic()))


async def replay(args) -> None:
    from websockets.asyncio.client import connect

    call_id = args.call_id or f"replay-{uuid.uuid4().hex[:8]}"
    start = {"type": "start", "mode": "replay", "script_id": None,
             "customer_id": args.customer_id, "lang": args.lang, "noise": "off"}
    streams = [(read_pcm(args.wav_rep), REP)]
    if args.wav_customer:
        streams.append((read_pcm(args.wav_customer), CUSTOMER))
    t0 = time.monotonic()

    async with connect(f"{args.url.rstrip('/')}/ws/call/{call_id}") as ws:
        await ws.send(json.dumps(start))

        async def printer():
            async for msg in ws:
                if isinstance(msg, bytes):
                    continue  # ask audio: not used by replay
                event = json.loads(msg)
                if event.get("type") == "summary":
                    event.pop("action", None)  # the rep approval capability is not replay output
                    print(f"[{time.monotonic() - t0:7.2f}s] {json.dumps(event)}", flush=True)
                    return
                print(f"[{time.monotonic() - t0:7.2f}s] {msg}", flush=True)

        recv = asyncio.create_task(printer())
        await asyncio.gather(*(stream(ws, pcm, ch) for pcm, ch in streams))
        await asyncio.sleep(args.tail_s)  # let the last turns get checked
        await ws.send(json.dumps({"type": "end"}))
        try:
            await asyncio.wait_for(recv, SUMMARY_TIMEOUT_S)
        except TimeoutError:
            pass  # a server without summaries closes the socket after "ended"


def main() -> None:
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("--url", default="ws://localhost:8080", help="backend base ws(s):// URL")
    ap.add_argument("--wav-rep", required=True, help="rep side, 16 kHz mono 16-bit WAV")
    ap.add_argument("--wav-customer", help="customer side, 16 kHz mono 16-bit WAV")
    ap.add_argument("--call-id")
    ap.add_argument("--customer-id", default="CUS-001")
    ap.add_argument("--lang", default="en", choices=["en", "hi-en"])
    ap.add_argument("--tail-s", type=float, default=8.0, help="wait after audio before ending")
    asyncio.run(replay(ap.parse_args()))


if __name__ == "__main__":
    main()
