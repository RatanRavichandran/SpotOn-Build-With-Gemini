// Talk-as-rep step engine: a pure state machine. Step i is "the customer clip i plays, then the
// rep reads prompt i". The view layer turns the returned effects into audio and DOM changes.
import type { Lang } from "../types";

export interface TalkStep {
  customer_clip?: string; // URL of the customer's clip for this step
  customer_text?: string; // what the clip says (shown as a caption; Task 15 renders the audio from it)
  rep_prompt?: string; // the line the rep is invited to read
  planted?: string; // set when the prompt carries a planted mistake, e.g. "wrong price"
}

export interface TalkScript {
  customer_id: string;
  lang: Lang;
  steps: TalkStep[];
}

export type TalkPhase = "idle" | "running" | "complete";

export interface TalkState {
  readonly steps: readonly TalkStep[];
  readonly phase: TalkPhase;
  readonly index: number;
  readonly clipPlaying: boolean;
}

export type TalkEvent =
  | { type: "start" }
  | { type: "rep_turn_closed" } // the server closed a rep turn
  | { type: "skip" } // the Skip button
  | { type: "clip_ended" }; // the customer clip finished playing (or was stopped by the view)

export type TalkEffect = { type: "play_clip"; url: string; index: number } | { type: "stop_clip" };

export function initTalk(steps: readonly TalkStep[]): TalkState {
  return { steps, phase: "idle", index: 0, clipPlaying: false };
}

/** Enter step `index` (or complete the script), emitting the clip to play. */
function enter(state: TalkState, index: number, effects: TalkEffect[]): TalkState {
  if (index >= state.steps.length) return { ...state, phase: "complete", index: state.steps.length, clipPlaying: false };
  const url = state.steps[index].customer_clip;
  if (url) effects.push({ type: "play_clip", url, index });
  return { ...state, phase: "running", index, clipPlaying: !!url };
}

export function advance(state: TalkState, event: TalkEvent): { state: TalkState; effects: TalkEffect[] } {
  const effects: TalkEffect[] = [];
  const same = { state, effects };
  switch (event.type) {
    case "start":
      return state.phase === "idle" ? { state: enter(state, 0, effects), effects } : same;
    case "clip_ended":
      return state.phase === "running" && state.clipPlaying ? { state: { ...state, clipPlaying: false }, effects } : same;
    case "rep_turn_closed":
      // While the customer clip is still playing a rep turn is just chatter or echo: stay put.
      if (state.phase !== "running" || state.clipPlaying) return same;
      return { state: enter(state, state.index + 1, effects), effects };
    case "skip":
      if (state.phase !== "running") return same;
      if (state.clipPlaying) effects.push({ type: "stop_clip" });
      return { state: enter(state, state.index + 1, effects), effects };
  }
}

export interface TalkView {
  done: boolean;
  prompt: string | null;
  caption: string | null; // the customer's current line
  planted: string | null;
  position: number; // 1-based
  total: number;
}

export function currentView(state: TalkState): TalkView {
  const total = state.steps.length;
  if (state.phase === "complete") return { done: true, prompt: null, caption: null, planted: null, position: total, total };
  const step = state.steps[state.index];
  return {
    done: false,
    prompt: step?.rep_prompt ?? null,
    caption: step?.customer_text ?? null,
    planted: step?.planted ?? null,
    position: state.index + 1,
    total,
  };
}

const optString = (v: unknown) => v === undefined || typeof v === "string";

/** Validates a fetched script.json; throws a readable Error when the shape is wrong. */
export function parseScript(raw: unknown): TalkScript {
  const o = raw as Record<string, unknown> | null;
  if (!o || typeof o !== "object") throw new Error("The call script is missing or not an object.");
  if (typeof o.customer_id !== "string") throw new Error("The call script has no customer_id.");
  if (o.lang !== "en" && o.lang !== "hi-en") throw new Error("The call script has an unknown lang.");
  if (!Array.isArray(o.steps)) throw new Error("The call script has no steps list.");
  o.steps.forEach((s: unknown, i: number) => {
    const st = s as Record<string, unknown> | null;
    const ok = !!st && typeof st === "object" &&
      optString(st.customer_clip) && optString(st.customer_text) && optString(st.rep_prompt) && optString(st.planted);
    if (!ok) throw new Error(`The call script is malformed at step ${i + 1}.`);
  });
  return o as unknown as TalkScript;
}
