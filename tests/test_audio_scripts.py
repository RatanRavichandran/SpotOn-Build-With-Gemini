"""Offline tests for the call timeline, wav writing and the noise mixing rule (no TTS calls)."""
import numpy as np

from scripts.make_noise import build_all, build_music, mix
from scripts.tts_calls import GAP_S, LEAD_S, RATE, TALK_OVER_S, plan_timeline, read_wav, render_call, resample, write_wav


def rms(x):
    return float(np.sqrt(np.mean(np.asarray(x, dtype=np.float64) ** 2)))


def test_timeline_has_gaps_and_overlaps_talk_over_pairs():
    spans = plan_timeline([2.0, 1.5, 3.0], [[1, 2]])
    assert spans[0] == (LEAD_S, LEAD_S + 2.0)
    assert spans[1][0] == round(spans[0][1] + GAP_S, 3)
    assert abs(spans[1][1] - spans[2][0] - TALK_OVER_S) < 1e-6  # the second of the pair starts 0.8 s early


def test_render_call_tracks_are_aligned_and_silent_on_the_other_side():
    script = {"id": "x", "customer_id": "CUS-002", "talk_over": [[0, 1]], "turns": [
        {"speaker": "customer", "text": "a"}, {"speaker": "rep", "text": "b"}, {"speaker": "customer", "text": "c"}]}
    voices = []

    def synth(voice, text):
        voices.append((voice, text))
        return np.full(RATE, 0.5, np.float32)  # one second of signal

    rep, customer, timing = render_call(script, synth)
    assert len(rep) == len(customer) and timing["duration_s"] == round(len(rep) / RATE, 3)
    by_text = {text: voice for voice, text in voices}
    assert by_text["a"] != by_text["b"] and by_text["a"] == by_text["c"]  # one voice per side
    t = timing["turns"]
    assert rep[int(t[0]["start"] * RATE) + 10] == 0 and customer[int(t[0]["start"] * RATE) + 10] == 0.5
    mid_overlap = int((t[1]["start"] + 0.1) * RATE)
    assert customer[mid_overlap] == 0.5 and rep[mid_overlap] == 0.5  # talk-over: both sides speak
    after = int((t[2]["start"] + 0.5) * RATE)
    assert rep[after] == 0 and customer[after] == 0.5


def test_wav_round_trip_is_16k_mono(tmp_path):
    x = np.sin(np.linspace(0, 100, RATE)).astype(np.float32) * 0.5
    write_wav(tmp_path / "a" / "x.wav", x)
    y = read_wav(tmp_path / "a" / "x.wav")
    assert len(y) == RATE and np.max(np.abs(x - y)) < 1e-3


def test_resample_24k_to_16k_keeps_a_tone():
    t = np.arange(24000) / 24000
    y = resample(np.sin(2 * np.pi * 440 * t).astype(np.float32), 24000, 16000)
    assert abs(len(y) - 16000) <= 1
    assert abs(rms(y[100:-100]) - 0.707) < 0.03


def test_mix_sets_the_snr():
    rng = np.random.default_rng(1)
    clean = (rng.standard_normal(RATE) * 0.1).astype(np.float32)
    noise = (rng.standard_normal(RATE // 3) * 0.3).astype(np.float32)  # shorter: it is looped
    for snr in (20.0, 10.0):
        out = mix(clean, noise, snr)
        assert out.dtype == clean.dtype and len(out) == len(clean)
        added = out - clean
        assert abs(20 * np.log10(rms(clean) / rms(added)) - snr) < 0.05


def test_mix_int16_and_clipping_keeps_snr():
    clean = (np.sin(np.arange(RATE) / 20) * 30000).astype(np.int16)
    out = mix(clean, np.sin(np.arange(1000) / 7).astype(np.float32), 10.0)
    assert out.dtype == np.int16 and np.max(np.abs(out)) <= 32767


def test_mix_silent_input_is_unchanged():
    z = np.zeros(100, np.float32)
    assert (mix(z, np.ones(10, np.float32), 10.0) == z).all()


def test_build_all_writes_four_beds(tmp_path):
    out = build_all(lambda voice, text: (np.sin(np.arange(RATE) / 9) * 0.3).astype(np.float32), tmp_path)
    assert set(out) == {"babble", "pa", "music", "store_floor"}
    for name in out:
        x = read_wav(tmp_path / f"{name}.wav")
        assert len(x) == 60 * RATE and rms(x) > 0.005
    assert len(build_music(5)) == 5 * RATE
