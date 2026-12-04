"""Build the store-floor noise beds: python scripts/make_noise.py [--cache DIR]

Writes web/public/noise/{babble,pa,music,store_floor}.wav (16 kHz mono 16-bit, BED_S seconds):
 - babble: six Gemini TTS voices saying unrelated shop chatter (English and Hinglish) at random
   offsets, so it looks like other shoppers and staff talking nearby (background speech is the
   hard case: it can be transcribed as a turn);
 - pa: three store announcements, each after a two-note chime;
 - music: a synthetic in-store loop (generated here, nothing copyrighted);
 - store_floor: all three layered, the file the browser and scripts/replay.py mix into calls.
`mix(clean, noise, snr_db)` is the shared mixing rule (the browser uses the same one).
Needs Vertex credentials in the environment, like scripts/tts_calls.py.
"""
import argparse
import random
from pathlib import Path

import numpy as np

from scripts.tts_calls import RATE, ROOT, GeminiTts, Synth, write_wav

NOISE_DIR = ROOT / "web" / "public" / "noise"
BED_S = 60  # shorter than the longest call: the bed loops
SNR_DB = {"off": None, "busy": 20.0, "very_busy": 10.0}
SEED = 4122026
PA_VOICE = "Gacrux"  # not a voice used on the calls, so the PA is not mistaken for the customer

CHATTER = [  # (voice, lines): unrelated to the scripted calls, with prices and numbers on purpose
    ("Puck", ["Do you have this one in a bigger size? The tag says 500 rupees.",
              "No no, I asked for the red one, not the blue one."]),
    ("Zephyr", ["Haan haan, woh wala dikhaiye, jo upar rakha hai.",
                "Kitna lagega isme? Mujhe 2,000 se zyada nahi dena.",
                "Arre, yeh to kal bhi yahin tha."]),
    ("Fenrir", ["Can you check if the charger is in stock? It was 1,299 last week.",
                "I will come back after lunch, keep it aside please."]),
    ("Leda", ["Mummy, mujhe yeh wala chahiye, please, please.",
              "Billing counter kahan hai? Mujhe invoice chahiye."]),
    ("Orus", ["Is there any discount on the headphones today? Maybe thirty percent?",
              "Wait, this one says out of stock. Can you look in the back?"]),
    ("Aoede", ["Bhaiya, yeh phone kitne ka hai? Aur warranty kitni milegi?",
               "I bought the same one for my brother, he says the battery is great."]),
]
ANNOUNCEMENTS = [
    "Attention shoppers. The store will close in thirty minutes. Please bring your purchases to the billing counter.",
    "Would the owner of a white car, parked near the main entrance, please move it to the side. Thank you.",
    "Today only, ten percent off on headphones and chargers at the accessories counter, on the ground floor.",
]


def mix(clean: np.ndarray, noise: np.ndarray, snr_db: float) -> np.ndarray:
    """Add `noise` to `clean` so that rms(clean) / rms(noise) is `snr_db` decibels.

    The noise is looped or cut to the length of `clean`. int16 in gives int16 out; float in gives
    float out. If the sum would clip, both parts are scaled down together, which keeps the SNR.
    """
    is_int = np.issubdtype(clean.dtype, np.integer)
    c = clean.astype(np.float64) / (32768 if is_int else 1)
    n = noise.astype(np.float64) / (32768 if np.issubdtype(noise.dtype, np.integer) else 1)
    if len(c) == 0 or len(n) == 0:
        return clean.copy()
    n = np.resize(n, len(c))  # tiles when shorter, cuts when longer
    c_rms, n_rms = np.sqrt(np.mean(c**2)), np.sqrt(np.mean(n**2))
    if c_rms == 0 or n_rms == 0:
        return clean.copy()
    out = c + n * (c_rms / (n_rms * 10 ** (snr_db / 20)))
    peak = np.max(np.abs(out))
    if peak > 1.0:
        out = out / peak
    return (np.round(out * 32767).astype(np.int16) if is_int else out.astype(clean.dtype))


def _place(bed: np.ndarray, clip: np.ndarray, at_s: float, gain: float = 1.0) -> None:
    i = int(at_s * RATE)
    if i < len(bed):
        seg = clip[:len(bed) - i]
        bed[i:i + len(seg)] += seg * gain


def build_babble(synth: Synth, rng: random.Random) -> np.ndarray:
    bed = np.zeros(BED_S * RATE, np.float32)
    for voice, lines in CHATTER:
        t = rng.uniform(0.5, 6.0)
        for line in lines:
            clip = synth(voice, line)
            _place(bed, clip, t, gain=rng.uniform(0.7, 1.0))
            t += len(clip) / RATE + rng.uniform(6.0, 22.0)
    return bed


def chime() -> np.ndarray:
    t = np.arange(int(0.5 * RATE)) / RATE
    env = np.exp(-5 * t)
    tone = lambda f: np.sin(2 * np.pi * f * t) * env  # noqa: E731
    return np.concatenate([tone(880), tone(660)]).astype(np.float32) * 0.5


def build_pa(synth: Synth) -> np.ndarray:
    bed = np.zeros(BED_S * RATE, np.float32)
    for line, at in zip(ANNOUNCEMENTS, (8.0, 26.0, 44.0)):
        _place(bed, np.concatenate([chime(), np.zeros(int(0.3 * RATE), np.float32), synth(PA_VOICE, line)]), at)
    return bed


def build_music(seconds: int = BED_S) -> np.ndarray:
    """A soft synthetic loop: four chords, a plucked arpeggio, 96 bpm."""
    beat = 60 / 96
    chords = [(261.63, 329.63, 392.0), (220.0, 261.63, 329.63), (174.61, 220.0, 261.63), (196.0, 246.94, 293.66)]
    bar = int(4 * beat * RATE)
    out = np.zeros(bar * len(chords), np.float64)
    for ci, notes in enumerate(chords):
        for step in range(8):  # eighth-note arpeggio
            f = notes[step % 3] * (2 if step % 3 == 2 else 1)
            n = int(beat / 2 * RATE)
            t = np.arange(n) / RATE
            pluck = (np.sin(2 * np.pi * f * t) + 0.3 * np.sin(4 * np.pi * f * t)) * np.exp(-4 * t)
            s = ci * bar + int(step * beat / 2 * RATE)
            out[s:s + n] += pluck * 0.25
        t = np.arange(bar) / RATE  # a soft pad under the arpeggio
        for f in notes:
            out[ci * bar:(ci + 1) * bar] += np.sin(2 * np.pi * f / 2 * t) * 0.08 * np.minimum(1, t * 4)
    return np.resize(out, seconds * RATE).astype(np.float32)


def _norm(x: np.ndarray, peak: float = 0.9) -> np.ndarray:
    m = np.max(np.abs(x))
    return x * (peak / m) if m > 0 else x


def build_all(synth: Synth, out: Path = NOISE_DIR) -> dict[str, np.ndarray]:
    rng = random.Random(SEED)
    babble, pa, music = build_babble(synth, rng), build_pa(synth), build_music()
    layers = {"babble": _norm(babble), "pa": _norm(pa), "music": _norm(music)}
    # babble leads; the PA and music sit under it at roughly the levels heard in a shop
    floor = layers["babble"] * 0.8 + layers["pa"] * 0.35 + layers["music"] * 0.3
    layers["store_floor"] = _norm(floor)
    for name, x in layers.items():
        write_wav(out / f"{name}.wav", x)
    return layers


def main() -> None:
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("--cache", default=str(ROOT / ".tts_cache"))
    args = ap.parse_args()
    tts = GeminiTts(Path(args.cache))
    tts.prefetch([(v, line) for v, lines in CHATTER for line in lines] + [(PA_VOICE, a) for a in ANNOUNCEMENTS])
    for name, x in build_all(tts).items():
        print(f"{name}.wav  {len(x) / RATE:.0f} s  peak {np.max(np.abs(x)):.2f}")


if __name__ == "__main__":
    main()
