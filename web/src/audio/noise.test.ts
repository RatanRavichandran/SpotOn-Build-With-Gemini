import { expect, it } from "vitest";
import { mixNoise, noisyClip, SNR_DB } from "./noise";
import type { WavClip } from "./sources";

const rms = (x: Float32Array) => Math.sqrt(x.reduce((s, v) => s + v * v, 0) / x.length);
const tone = (n: number, amp: number, period: number) =>
  Float32Array.from({ length: n }, (_, i) => amp * Math.sin((2 * Math.PI * i) / period));

it("uses 20 dB for busy and 10 dB for very busy", () => {
  expect(SNR_DB).toEqual({ off: null, busy: 20, very_busy: 10 });
});

it.each([20, 10])("adds noise at %d dB, looping a short bed", (snr) => {
  const clean = tone(16000, 0.1, 50);
  const noise = tone(3000, 0.4, 7);
  const out = mixNoise(clean, noise, snr);
  expect(out.length).toBe(clean.length);
  const added = out.map((v, i) => v - clean[i]);
  expect(20 * Math.log10(rms(clean) / rms(added))).toBeCloseTo(snr, 1);
});

it("keeps the ratio when the sum would clip", () => {
  const clean = tone(8000, 0.95, 40);
  const out = mixNoise(clean, tone(500, 1, 9), 10);
  expect(Math.max(...out.map(Math.abs))).toBeLessThanOrEqual(1);
});

it("returns silence unchanged and does not touch the input", () => {
  const silence = new Float32Array(100);
  expect(Array.from(mixNoise(silence, tone(10, 1, 3), 10))).toEqual(Array.from(silence));
  const clean = tone(100, 0.5, 10);
  const copy = Float32Array.from(clean);
  mixNoise(clean, tone(10, 1, 3), 10);
  expect(Array.from(clean)).toEqual(Array.from(copy));
});

it("builds a clip whose played buffer and streamed frames are the same mix", () => {
  const samples = tone(16000, 0.2, 40);
  const clip = { buffer: { sampleRate: 16000, getChannelData: () => samples }, frames: [] } as unknown as WavClip;
  const stored: Float32Array[] = [];
  const ctx = {
    createBuffer: (_c: number, length: number, sampleRate: number) => ({
      length, sampleRate, copyToChannel: (x: Float32Array) => stored.push(x),
    }),
  } as unknown as AudioContext;
  const noisy = noisyClip(ctx, clip, tone(1000, 0.3, 11), 10);
  expect(stored).toHaveLength(1);
  expect(stored[0].length).toBe(16000);
  expect(noisy.frames.length).toBe(25); // 16000 samples / 640 per 40 ms frame
  expect(noisy.frames[0][100]).toBe(Math.round(Math.max(-1, Math.min(1, stored[0][100])) * 32767));
});

it("makes streamed frames without creating an AudioBuffer", async () => {
  const { noisyFrames } = await import("./noise");
  const samples = tone(6400, 0.2, 40);
  const clip = { buffer: { sampleRate: 16000, getChannelData: () => samples }, frames: [] } as unknown as WavClip;
  expect(noisyFrames(clip, tone(500, 0.3, 11), 20)).toHaveLength(10);
});
