import { describe, expect, it } from "vitest";
import { FRAME_SAMPLES, PcmFramer, Resampler } from "./worklet";

function sine(freq: number, rate: number, n: number): Float32Array {
  const out = new Float32Array(n);
  for (let i = 0; i < n; i++) out[i] = 0.5 * Math.sin((2 * Math.PI * freq * i) / rate);
  return out;
}

function zeroCrossings(x: ArrayLike<number>): number {
  let n = 0;
  for (let i = 1; i < x.length; i++) if (x[i - 1] < 0 !== x[i] < 0) n++;
  return n;
}

describe("Resampler 48k -> 16k", () => {
  it("turns 4800 samples into 1600", () => {
    const r = new Resampler(48000, 16000);
    expect(r.process(new Float32Array(4800)).length).toBe(1600);
  });

  it("keeps the frequency of a 1 kHz sine", () => {
    const out = new Resampler(48000, 16000).process(sine(1000, 48000, 4800));
    // 1600 samples at 16 kHz = 100 ms of 1 kHz = 100 cycles = 200 crossings
    expect(Math.abs(zeroCrossings(out) - 200)).toBeLessThanOrEqual(2);
  });

  it("gives the same output when the input arrives in odd-sized blocks", () => {
    const x = sine(1000, 48000, 4800);
    const whole = new Resampler(48000, 16000).process(x);
    const r = new Resampler(48000, 16000);
    const parts = [r.process(x.slice(0, 1001)), r.process(x.slice(1001, 3333)), r.process(x.slice(3333))];
    const joined = Float32Array.from(parts.flatMap((p) => Array.from(p)));
    expect(joined.length).toBe(whole.length);
    expect(Math.abs(joined[800] - whole[800])).toBeLessThan(1e-5);
  });
});

describe("PcmFramer", () => {
  it("emits 640-sample Int16 frames (40 ms at 16 kHz) from 48 kHz input", () => {
    const f = new PcmFramer(48000);
    const frames = f.push(sine(1000, 48000, 48000)); // 1 s
    expect(frames.length).toBe(25);
    expect(frames.every((fr) => fr instanceof Int16Array && fr.length === FRAME_SAMPLES)).toBe(true);
    expect(FRAME_SAMPLES).toBe(640);
  });

  it("clamps to the Int16 range", () => {
    const frames = new PcmFramer(16000).push(new Float32Array(640).fill(2));
    expect(frames[0][0]).toBe(32767);
  });
});
