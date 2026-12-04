"""Smoke test: Live transcription latency + JSON-mode calls on SPOT/CHECK models.

Usage: python scripts/smoke_live.py --location asia-south1 --check-location global --wav recording.wav
Env: GOOGLE_CLOUD_PROJECT, GOOGLE_GENAI_USE_VERTEXAI (default true), GEMINI_API_KEY (if false).
"""
import argparse
import asyncio
import os
import time
import wave

from google import genai
from google.genai import types

LIVE_MODEL = os.getenv("LIVE_MODEL", "gemini-3.8-live")
SPOT_MODEL = os.getenv("SPOT_MODEL", "gemini-3.5-flash-lite")
CHECK_MODEL = os.getenv("CHECK_MODEL", "gemini-3.8-flash")

VOCAB = ["Nova X 5G", "Koramangala"]
CHUNK_MS = 40


def make_client(location: str) -> genai.Client:
    if os.getenv("GOOGLE_GENAI_USE_VERTEXAI", "true").lower() == "true":
        return genai.Client(
            vertexai=True, project=os.environ["GOOGLE_CLOUD_PROJECT"], location=location
        )
    return genai.Client(api_key=os.environ["GEMINI_API_KEY"])


def read_pcm(path: str) -> bytes:
    with wave.open(path, "rb") as w:
        assert w.getframerate() == 16000 and w.getnchannels() == 1 and w.getsampwidth() == 2, (
            "WAV must be 16 kHz mono 16-bit PCM"
        )
        return w.readframes(w.getnframes())


async def live_test(client: genai.Client, wav: str) -> None:
    pcm = read_pcm(wav)
    chunk_bytes = 16000 * 2 * CHUNK_MS // 1000
    config = types.LiveConnectConfig(
        response_modalities=["AUDIO"],
        input_audio_transcription=types.AudioTranscriptionConfig(custom_vocabulary=VOCAB),
    )
    audio_end: list[float] = []

    async with client.aio.live.connect(model=LIVE_MODEL, config=config) as session:

        async def sender() -> None:
            for i in range(0, len(pcm), chunk_bytes):
                await session.send_realtime_input(
                    audio=types.Blob(data=pcm[i : i + chunk_bytes], mime_type="audio/pcm;rate=16000")
                )
                await asyncio.sleep(CHUNK_MS / 1000)
            audio_end.append(time.monotonic())
            await session.send_realtime_input(audio_stream_end=True)

        async def receiver() -> None:
            async for msg in session.receive():
                sc = msg.server_content
                if sc and sc.input_transcription and sc.input_transcription.text:
                    ms = int((time.monotonic() - audio_end[0]) * 1000) if audio_end else -1
                    print(f"[{ms:>6} ms after audio end] {sc.input_transcription.text!r}")
                if sc and sc.turn_complete:
                    return

        send_task = asyncio.create_task(sender())
        try:
            await asyncio.wait_for(receiver(), timeout=60)
        finally:
            send_task.cancel()


def json_test(client: genai.Client, model: str) -> None:
    resp = client.models.generate_content(
        model=model,
        contents='Reply with ok=true and the word "pong" as msg.',
        config=types.GenerateContentConfig(
            response_mime_type="application/json",
            response_schema={
                "type": "OBJECT",
                "properties": {"ok": {"type": "BOOLEAN"}, "msg": {"type": "STRING"}},
                "required": ["ok", "msg"],
            },
        ),
    )
    print(f"{model}: {resp.text}")


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--location", default=os.getenv("GOOGLE_CLOUD_LOCATION", "asia-south1"),
                    help="Vertex location for Live and spotter")
    ap.add_argument("--check-location", default=os.getenv("CHECK_LOCATION", "global"),
                    help="Vertex location for the checker")
    ap.add_argument("--wav", required=True, help="16 kHz mono 16-bit WAV")
    args = ap.parse_args()
    client = make_client(args.location)
    print(f"location={args.location} live={LIVE_MODEL}")
    asyncio.run(live_test(client, args.wav))
    json_test(client, SPOT_MODEL)
    print(f"check_location={args.check_location}")
    json_test(make_client(args.check_location), CHECK_MODEL)


if __name__ == "__main__":
    main()
