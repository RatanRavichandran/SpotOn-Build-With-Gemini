"""Call replay: stream rep/customer WAVs over /ws/call/{id} in real time, print events.

Usage:
  python scripts/replay.py --url ws://localhost:8080 --wav-rep rep.wav [--wav-customer c.wav]
  python scripts/replay.py --url wss://<run-host> --call <id|all> --noise off|busy|very_busy [--source test]

--call plays web/public/calls/<id>/{rep,customer}.wav (16 kHz mono 16-bit PCM) with the
store-floor noise mixed into both sides (busy 20 dB, very_busy 10 dB SNR), and writes
runs/<id>__<noise>.jsonl: a "run" header line, then every server event with `t_recv`, the seconds
since streaming began. scripts/score.py reads those files. --source test asks the server to log the
call as a test call; it only does that when the server knows SPOT_ON_TEST_TOKEN, which this script
sends from the environment of the same name. The script does not load .env.
"""
import argparse
import asyncio
import json
import os
import sys
from pathlib import Path as _P

sys.path.insert(0, str(_P(__file__).resolve().parent.parent))  # `scripts.*` imports when run as a script
import time
import uuid
import wave
from collections.abc import Iterator
from pathlib import Path

CHUNK_MS = 40
CHUNK_BYTES = 16000 * 2 * CHUNK_MS // 1000  # 1280
REP, CUSTOMER = 0, 1
SUMMARY_TIMEOUT_S = 30.0
ROOT = Path(__file__).resolve().parent.parent
AUDIO_DIR = ROOT / "web" / "public" / "calls"
CALLS_DIR = ROOT / "tests" / "calls"
NOISE_BED = ROOT / "web" / "public" / "noise" / "store_floor.wav"
SNR_DB = {"off": None, "busy": 20.0, "very_busy": 10.0}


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


def add_noise(pcm: bytes, noise: str) -> bytes:
    """The store-floor bed mixed into one side at the level's SNR (the browser does the same)."""
    snr = SNR_DB[noise]
    if snr is None or not pcm:
        return pcm
    import numpy as np

    from scripts.make_noise import mix
    from scripts.tts_calls import read_wav

    mixed = mix(np.frombuffer(pcm, dtype="<i2"), (read_wav(NOISE_BED) * 32767).astype("<i2"), snr)
    return mixed.astype("<i2").tobytes()


LOCAL_HOSTS = {"localhost", "127.0.0.1", "::1", "[::1]"}


def check_token_transport(url: str) -> None:
    """The test token must not cross the network in clear text."""
    from urllib.parse import urlparse

    parts = urlparse(url)
    if parts.scheme == "ws" and (parts.hostname or "") not in LOCAL_HOSTS:
        raise SystemExit("refusing to send SPOT_ON_TEST_TOKEN over ws:// to a non-local host; use wss://")


async def replay(args) -> list[dict]:
    from websockets.asyncio.client import connect

    call_id = args.call_id or f"replay-{uuid.uuid4().hex[:8]}"
    noise = getattr(args, "noise", "off")
    script_id = getattr(args, "script_id", None)
    start = {"type": "start", "mode": "replay", "script_id": script_id,
             "customer_id": args.customer_id, "lang": args.lang, "noise": noise}
    source = getattr(args, "source", None)
    if source:
        start["source"] = source
        token = os.environ.get("SPOT_ON_TEST_TOKEN")
        if token:
            check_token_transport(args.url)
            start["source_token"] = token
    streams = [(add_noise(read_pcm(args.wav_rep), noise), REP)]
    if args.wav_customer:
        streams.append((add_noise(read_pcm(args.wav_customer), noise), CUSTOMER))
    events: list[dict] = []
    t0 = time.monotonic()

    async with connect(f"{args.url.rstrip('/')}/ws/call/{call_id}") as ws:
        await ws.send(json.dumps(start))

        async def printer():
            try:
                await _receive()
            except Exception as exc:  # a dropped socket keeps what was received so far
                if "ConnectionClosed" not in type(exc).__name__:
                    raise
                print(f"[socket closed: {type(exc).__name__}]", flush=True)

        async def _receive():
            async for msg in ws:
                if isinstance(msg, bytes):
                    continue  # ask audio: not used by replay
                event = json.loads(msg)
                t_recv = time.monotonic() - t0
                if event.get("type") == "summary":
                    event.pop("action", None)  # the rep approval capability is not replay output
                    events.append({**event, "t_recv": round(t_recv, 3)})
                    print(f"[{t_recv:7.2f}s] {json.dumps(event)}", flush=True)
                    return
                events.append({**event, "t_recv": round(t_recv, 3)})
                print(f"[{t_recv:7.2f}s] {msg}", flush=True)

        recv = asyncio.create_task(printer())
        await asyncio.gather(*(stream(ws, pcm, ch) for pcm, ch in streams))
        await asyncio.sleep(args.tail_s)  # let the last turns get checked
        try:
            await ws.send(json.dumps({"type": "end"}))
        except Exception as exc:
            if "ConnectionClosed" not in type(exc).__name__:
                raise
        try:
            await asyncio.wait_for(recv, SUMMARY_TIMEOUT_S)
        except TimeoutError:
            pass  # a server without summaries closes the socket after "ended"
    return events


def write_run(path: Path, header: dict, events: list[dict]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("w", encoding="utf-8") as f:
        for row in [{"type": "run", **header}, *events]:
            f.write(json.dumps(row, ensure_ascii=False) + "\n")


async def run_test_call(args, script_id: str) -> Path:
    """Replay one scripted test call and write runs/<id>__<noise>.jsonl."""
    script = json.loads((CALLS_DIR / f"{script_id}.json").read_text(encoding="utf-8"))
    base = AUDIO_DIR / script_id
    call_args = argparse.Namespace(
        url=args.url, call_id=None, wav_rep=str(base / "rep.wav"), wav_customer=str(base / "customer.wav"),
        customer_id=script["customer_id"], lang=script["lang"], tail_s=args.tail_s,
        noise=args.noise, source=args.source, script_id=script_id)
    started = time.time()
    events = await replay(call_args)
    path = Path(args.runs) / f"{script_id}__{args.noise}.jsonl"
    write_run(path, {"call_id": script_id, "noise": args.noise, "source": args.source,
                     "lang": script["lang"], "t0": started}, events)
    print(f"wrote {path} ({len(events)} events)", flush=True)
    return path


async def run_calls(args) -> None:
    ids = sorted(p.stem for p in CALLS_DIR.glob("*.json")) if args.call == "all" else [args.call]
    for script_id in ids:
        for attempt in (1, 2):  # one retry: a flaky socket must not lose a measurement
            try:
                await run_test_call(args, script_id)
                break
            except Exception as exc:
                print(f"{script_id} attempt {attempt} failed: {type(exc).__name__}: {exc}", flush=True)


def main() -> None:
    # Windows consoles default to cp1252; a rupee sign in a note must not kill the receiver.
    for stream in (sys.stdout, sys.stderr):
        stream.reconfigure(encoding="utf-8", errors="replace")
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("--url", default="ws://localhost:8080", help="backend base ws(s):// URL")
    ap.add_argument("--wav-rep", help="rep side, 16 kHz mono 16-bit WAV")
    ap.add_argument("--wav-customer", help="customer side, 16 kHz mono 16-bit WAV")
    ap.add_argument("--call-id")
    ap.add_argument("--customer-id", default="CUS-001")
    ap.add_argument("--lang", default="en", choices=["en", "hi-en"])
    ap.add_argument("--tail-s", type=float, default=8.0, help="wait after audio before ending")
    ap.add_argument("--call", help="a test call id from tests/calls, or 'all' (writes runs/*.jsonl)")
    ap.add_argument("--noise", default="off", choices=list(SNR_DB), help="store-floor noise: off, busy (20 dB), very_busy (10 dB)")
    ap.add_argument("--source", choices=["test"], help="log the calls as test calls (needs SPOT_ON_TEST_TOKEN)")
    ap.add_argument("--runs", default="runs", help="folder for the .jsonl files")
    args = ap.parse_args()
    if args.call:
        asyncio.run(run_calls(args))
    elif args.wav_rep:
        asyncio.run(replay(args))
    else:
        ap.error("give --call <id|all> or --wav-rep")


if __name__ == "__main__":
    main()
