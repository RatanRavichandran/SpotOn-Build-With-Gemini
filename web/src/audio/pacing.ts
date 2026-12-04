import { FRAME_SAMPLES, TARGET_RATE } from "./worklet";

export const FRAME_S = FRAME_SAMPLES / TARGET_RATE; // 0.04
export const MAX_CATCHUP_FRAMES = 10; // 400 ms of audio per pacing tick

/** How many frames of a clip are due now: frame n is due at startAt + n * 40 ms, capped per tick. */
export function dueCount(next: number, total: number, startAt: number, now: number): number {
  const due = Math.floor((now - startAt) / FRAME_S + 1e-9) + 1; // frames 0..due-1 are due
  return Math.max(0, Math.min(MAX_CATCHUP_FRAMES, Math.min(due, total) - next));
}
