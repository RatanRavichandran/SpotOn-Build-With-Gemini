"""Render the scripted test calls (and the talk-mode customer clips) with Gemini TTS.

Usage: python scripts/tts_calls.py <call-id|talk|all> [--cache DIR]

Needs Vertex credentials in the environment (this script does not load .env): set
GOOGLE_CLOUD_PROJECT (and GOOGLE_GENAI_USE_VERTEXAI=true). Model and location come from
config/settings.py. Output per call: web/public/calls/<id>/{rep,customer}.wav (16 kHz mono
16-bit, both tracks the same length, silence where the other side speaks) plus timing.json with
each turn's start and end second. Talk-over pairs overlap by TALK_OVER_S. Every synthesized line
is cached by (voice, text), so a rerun after an interruption only pays for what is missing.
"""
import argparse
import hashlib
import json
import re
import wave
from collections.abc import Callable
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

import numpy as np

ROOT = Path(__file__).resolve().parent.parent
CALLS_DIR = ROOT / "tests" / "calls"
OUT_DIR = ROOT / "web" / "public" / "calls"
RATE = 16000
GAP_S = 0.45  # silence between turns
TALK_OVER_S = 0.8
LEAD_S = 0.4
TAIL_S = 1.0
REP_VOICE = "Charon"
CUSTOMER_VOICES = {"f": "Kore", "m": "Fenrir"}
CUSTOMER_GENDER = {"CUS-001": "f", "CUS-002": "m", "CUS-003": "f", "CUS-004": "m", "CUS-005": "f"}
# Gemini TTS reads any instruction prefix aloud (checked by transcribing a render), so the text
# is sent as is and the voice name is the only style control.

Synth = Callable[[str, str], np.ndarray]  # (voice, text) -> float32 mono at RATE


def resample(x: np.ndarray, src: int, dst: int = RATE) -> np.ndarray:
    """Windowed-sinc low-pass then linear interpolation; enough for speech bound for 16 kHz."""
    x = x.astype(np.float32)
    if src == dst or len(x) == 0:
        return x
    if src > dst:
        cutoff = 0.45 * dst / src
        n = np.arange(-32, 33)
        h = np.sinc(2 * cutoff * n) * np.hamming(len(n))
        x = np.convolve(x, h / h.sum(), mode="same").astype(np.float32)
    t = np.arange(int(len(x) * dst / src)) * (src / dst)
    return np.interp(t, np.arange(len(x)), x).astype(np.float32)


def write_wav(path: Path, x: np.ndarray, rate: int = RATE) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    pcm = (np.clip(x, -1.0, 1.0) * 32767).astype("<i2")
    with wave.open(str(path), "wb") as w:
        w.setnchannels(1)
        w.setsampwidth(2)
        w.setframerate(rate)
        w.writeframes(pcm.tobytes())


def read_wav(path: Path) -> np.ndarray:
    with wave.open(str(path), "rb") as w:
        assert (w.getframerate(), w.getnchannels(), w.getsampwidth()) == (RATE, 1, 2), path
        return np.frombuffer(w.readframes(w.getnframes()), dtype="<i2").astype(np.float32) / 32768


def plan_timeline(durations: list[float], talk_over: list[list[int]] | None = None) -> list[tuple[float, float]]:
    """(start, end) second of every turn. Turns follow each other with GAP_S of silence; for a
    talk-over pair the later turn of the two starts TALK_OVER_S before the earlier one ends."""
    overlaps = {max(a, b): min(a, b) for a, b in (talk_over or [])}
    spans: list[tuple[float, float]] = []
    for i, d in enumerate(durations):
        if i == 0:
            start = LEAD_S
        elif i in overlaps and overlaps[i] == i - 1:
            start = spans[i - 1][1] - min(TALK_OVER_S, durations[i - 1], d)
        else:
            start = spans[i - 1][1] + GAP_S
        spans.append((round(start, 3), round(start + d, 3)))
    return spans


def render_call(script: dict, synth: Synth) -> tuple[np.ndarray, np.ndarray, dict]:
    gender = CUSTOMER_GENDER.get(script["customer_id"], "f")
    voices = {"rep": REP_VOICE, "customer": CUSTOMER_VOICES[gender]}
    clips = [synth(voices[t["speaker"]], t["text"]) for t in script["turns"]]
    spans = plan_timeline([len(c) / RATE for c in clips], script.get("talk_over"))
    total = int((spans[-1][1] + TAIL_S) * RATE)
    tracks = {"rep": np.zeros(total, np.float32), "customer": np.zeros(total, np.float32)}
    for turn, clip, (start, _) in zip(script["turns"], clips, spans):
        at = int(start * RATE)
        tracks[turn["speaker"]][at:at + len(clip)] += clip
    timing = {"id": script["id"], "duration_s": round(total / RATE, 3),
              "turns": [{"i": i, "speaker": t["speaker"], "start": s, "end": e}
                        for i, (t, (s, e)) in enumerate(zip(script["turns"], spans))]}
    return tracks["rep"], tracks["customer"], timing


# ---- Gemini TTS ---------------------------------------------------------------------------

def _rate_of(mime: str) -> int:
    m = re.search(r"rate=(\d+)", mime or "")
    return int(m.group(1)) if m else 24000


class GeminiTts:
    """Gemini TTS through Vertex AI, cached on disk by (voice, text)."""

    def __init__(self, cache: Path, workers: int = 4):
        from google import genai

        from config.settings import settings

        self.settings = settings
        self.client = genai.Client(vertexai=True, project=settings.project, location=settings.tts_location)
        self.cache = cache
        self.cache.mkdir(parents=True, exist_ok=True)
        self.pool = ThreadPoolExecutor(workers)

    def _key(self, voice: str, text: str) -> Path:
        return self.cache / (hashlib.sha1(f"{self.settings.tts_model}|{voice}|{text}".encode()).hexdigest() + ".wav")

    def __call__(self, voice: str, text: str) -> np.ndarray:
        path = self._key(voice, text)
        if path.exists():
            return read_wav(path)
        x = self._synthesize(voice, text)
        write_wav(path, x)
        return x

    def prefetch(self, items: list[tuple[str, str]]) -> None:
        todo = sorted({i for i in items if not self._key(*i).exists()})
        for _ in self.pool.map(lambda i: self(*i), todo):
            pass

    def _synthesize(self, voice: str, text: str) -> np.ndarray:
        import time

        from google.genai import types

        config = types.GenerateContentConfig(
            response_modalities=["AUDIO"],
            speech_config=types.SpeechConfig(voice_config=types.VoiceConfig(
                prebuilt_voice_config=types.PrebuiltVoiceConfig(voice_name=voice))))
        for attempt in range(4):
            try:
                r = self.client.models.generate_content(
                    model=self.settings.tts_model, contents=text, config=config)
                part = r.candidates[0].content.parts[0].inline_data
                pcm = np.frombuffer(part.data, dtype="<i2").astype(np.float32) / 32768
                return trim_silence(resample(pcm, _rate_of(part.mime_type)))
            except Exception as error:  # noqa: BLE001 - quota and transient errors: back off, retry
                if attempt == 3:
                    raise
                print(f"  tts retry {attempt + 1} ({type(error).__name__})", flush=True)
                time.sleep(2 ** attempt * 2)
        raise AssertionError("unreachable")


def trim_silence(x: np.ndarray, floor: float = 0.01, keep_s: float = 0.08) -> np.ndarray:
    loud = np.flatnonzero(np.abs(x) > floor)
    if len(loud) == 0:
        return x
    keep = int(keep_s * RATE)
    return x[max(0, loud[0] - keep):loud[-1] + keep]


# ---- CLI ----------------------------------------------------------------------------------

def render_talk_clips(tts: Synth, out: Path = OUT_DIR) -> list[str]:
    done = []
    for name, voice in (("talk-en", CUSTOMER_VOICES["f"]), ("talk-hi", CUSTOMER_VOICES["f"])):
        script = json.loads((out / name / "script.json").read_text(encoding="utf-8"))
        for step in script["steps"]:
            clip = Path(step["customer_clip"]).name
            x = tts(voice, step["customer_text"])
            write_wav(out / name / clip, np.concatenate([np.zeros(int(0.3 * RATE), np.float32), x]))
        done.append(name)
    return done


def main() -> None:
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("what", help="a call id, 'talk' (the talk-mode customer clips) or 'all'")
    ap.add_argument("--cache", default=str(ROOT / ".tts_cache"))
    args = ap.parse_args()
    scripts = {p.stem: json.loads(p.read_text(encoding="utf-8")) for p in sorted(CALLS_DIR.glob("*.json"))}
    want = list(scripts) if args.what == "all" else [] if args.what == "talk" else [args.what]
    if any(w not in scripts for w in want):
        raise SystemExit(f"unknown call {args.what!r}; known: {', '.join(scripts)}")
    tts = GeminiTts(Path(args.cache))
    items = []
    for w in want:
        g = CUSTOMER_GENDER.get(scripts[w]["customer_id"], "f")
        items += [({"rep": REP_VOICE, "customer": CUSTOMER_VOICES[g]}[t["speaker"]], t["text"])
                  for t in scripts[w]["turns"]]
    if args.what in ("all", "talk"):
        for name in ("talk-en", "talk-hi"):
            steps = json.loads((OUT_DIR / name / "script.json").read_text(encoding="utf-8"))["steps"]
            items += [(CUSTOMER_VOICES["f"], s["customer_text"]) for s in steps]
    print(f"rendering {len(set(items))} lines", flush=True)
    tts.prefetch(items)
    for w in want:
        rep, customer, timing = render_call(scripts[w], tts)
        write_wav(OUT_DIR / w / "rep.wav", rep)
        write_wav(OUT_DIR / w / "customer.wav", customer)
        (OUT_DIR / w / "timing.json").write_text(json.dumps(timing, indent=2) + "\n", encoding="utf-8")
        print(f"{w}: {timing['duration_s']:.1f} s", flush=True)
    if args.what in ("all", "talk"):
        print("talk clips:", ", ".join(render_talk_clips(tts)))


if __name__ == "__main__":
    main()
