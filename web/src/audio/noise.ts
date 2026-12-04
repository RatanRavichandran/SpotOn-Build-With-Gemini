import type { NoiseLevel } from "../types";
import type { WavClip } from "./sources";
import { PcmFramer } from "./worklet";

/** Signal-to-noise ratio of each store-floor level, in dB (null: no noise). Same values as scripts/make_noise.py. */
export const SNR_DB: Record<NoiseLevel, number | null> = { off: null, busy: 20, very_busy: 10 };
export const NOISE_URL = "/noise/store_floor.wav";

const rms = (x: Float32Array): number => {
  let sum = 0;
  for (let i = 0; i < x.length; i++) sum += x[i] * x[i];
  return Math.sqrt(sum / (x.length || 1));
};

/**
 * clean + noise so that rms(clean) / rms(noise) is snrDb decibels. The noise is looped or cut to
 * the length of `clean`. If the sum would clip, both parts are scaled down together, which keeps
 * the ratio. This is the same rule as `mix()` in scripts/make_noise.py.
 */
export function mixNoise(clean: Float32Array, noise: Float32Array, snrDb: number): Float32Array<ArrayBuffer> {
  const out = new Float32Array(clean.length);
  const cRms = rms(clean);
  const nRms = rms(noise);
  if (clean.length === 0 || noise.length === 0 || cRms === 0 || nRms === 0) {
    out.set(clean);
    return out;
  }
  const gain = cRms / (nRms * 10 ** (snrDb / 20));
  let peak = 0;
  for (let i = 0; i < clean.length; i++) {
    out[i] = clean[i] + noise[i % noise.length] * gain;
    peak = Math.max(peak, Math.abs(out[i]));
  }
  if (peak > 1) for (let i = 0; i < out.length; i++) out[i] /= peak;
  return out;
}

/** The noise bed as samples at the AudioContext's rate (the browser resamples while decoding). */
export async function loadNoise(ctx: AudioContext, url = NOISE_URL): Promise<Float32Array> {
  const res = await fetch(url);
  if (!res.ok) throw new Error(`could not load ${url} (${res.status})`);
  const buffer = await ctx.decodeAudioData(await res.arrayBuffer());
  return buffer.getChannelData(0);
}

/** Only the streamed side of a noisy clip: 40 ms 16 kHz frames, with no AudioBuffer made. */
export function noisyFrames(clip: WavClip, noise: Float32Array, snrDb: number): Int16Array[] {
  return new PcmFramer(clip.buffer.sampleRate).push(mixNoise(clip.buffer.getChannelData(0), noise, snrDb));
}

/**
 * A clip with the noise mixed in: what is streamed to the backend (frames) and what is played
 * (buffer) are the same mix, so judges hear what the backend gets.
 */
export function noisyClip(ctx: AudioContext, clip: WavClip, noise: Float32Array, snrDb: number): WavClip {
  const clean = clip.buffer.getChannelData(0);
  const mixed = mixNoise(clean, noise, snrDb);
  const buffer = ctx.createBuffer(1, mixed.length, clip.buffer.sampleRate);
  buffer.copyToChannel(mixed, 0);
  return { buffer, frames: new PcmFramer(clip.buffer.sampleRate).push(mixed) };
}
