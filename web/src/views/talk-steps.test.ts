import { describe, expect, it } from "vitest";
import { advance, currentView, initTalk, parseScript, type TalkStep } from "./talk-steps";

const steps: TalkStep[] = [
  { customer_clip: "/c/c01.wav", customer_text: "Price?", rep_prompt: "It is 42,999." },
  { customer_clip: "/c/c02.wav", customer_text: "Less?", rep_prompt: "39,999.", planted: "wrong price" },
  { rep_prompt: "Thanks, bye." }, // no clip
];

const started = () => advance(initTalk(steps), { type: "start" }).state;

describe("talk step engine", () => {
  it("is idle until start, and ignores events while idle", () => {
    const s = initTalk(steps);
    expect(s.phase).toBe("idle");
    for (const type of ["rep_turn_closed", "skip", "clip_ended"] as const) {
      const r = advance(s, { type });
      expect(r.state).toEqual(s);
      expect(r.effects).toEqual([]);
    }
  });

  it("start plays the first customer clip", () => {
    const r = advance(initTalk(steps), { type: "start" });
    expect(r.state).toMatchObject({ phase: "running", index: 0, clipPlaying: true });
    expect(r.effects).toEqual([{ type: "play_clip", url: "/c/c01.wav", index: 0 }]);
  });

  it("a rep turn closing advances to the next clip once the clip has finished", () => {
    let s = advance(started(), { type: "clip_ended" }).state;
    expect(s.clipPlaying).toBe(false);
    const r = advance(s, { type: "rep_turn_closed" });
    expect(r.state).toMatchObject({ index: 1, clipPlaying: true });
    expect(r.effects).toEqual([{ type: "play_clip", url: "/c/c02.wav", index: 1 }]);
    s = r.state;
    expect(currentView(s).planted).toBe("wrong price");
  });

  it("a rep turn closing while the customer clip is still playing does not advance", () => {
    const r = advance(started(), { type: "rep_turn_closed" });
    expect(r.state.index).toBe(0);
    expect(r.effects).toEqual([]);
  });

  it("skip advances even while a clip plays, stopping it first", () => {
    const r = advance(started(), { type: "skip" });
    expect(r.state.index).toBe(1);
    expect(r.effects).toEqual([{ type: "stop_clip" }, { type: "play_clip", url: "/c/c02.wav", index: 1 }]);
  });

  it("skip with no clip playing does not emit stop_clip", () => {
    const s = advance(started(), { type: "clip_ended" }).state;
    expect(advance(s, { type: "skip" }).effects).toEqual([{ type: "play_clip", url: "/c/c02.wav", index: 1 }]);
  });

  it("a step without a clip plays nothing and is not 'playing'", () => {
    let s = started();
    s = advance(s, { type: "skip" }).state;
    const r = advance(s, { type: "skip" });
    expect(r.state).toMatchObject({ index: 2, clipPlaying: false, phase: "running" });
    expect(r.effects).toEqual([{ type: "stop_clip" }]);
    expect(advance(r.state, { type: "rep_turn_closed" }).state.phase).toBe("complete");
  });

  it("completes after the last step and ignores everything afterwards", () => {
    let s = started();
    s = advance(s, { type: "skip" }).state;
    s = advance(s, { type: "skip" }).state;
    const done = advance(s, { type: "skip" }).state;
    expect(done.phase).toBe("complete");
    expect(currentView(done)).toMatchObject({ done: true, prompt: null, planted: null });
    for (const type of ["rep_turn_closed", "skip", "clip_ended", "start"] as const) {
      const r = advance(done, { type });
      expect(r.state).toEqual(done);
      expect(r.effects).toEqual([]);
    }
  });

  it("start twice does not restart", () => {
    const s = started();
    const r = advance(s, { type: "start" });
    expect(r.state).toEqual(s);
    expect(r.effects).toEqual([]);
  });

  it("an empty script completes immediately on start", () => {
    const r = advance(initTalk([]), { type: "start" });
    expect(r.state.phase).toBe("complete");
    expect(r.effects).toEqual([]);
  });

  it("view exposes prompt, caption, planted and position", () => {
    const s = advance(started(), { type: "skip" }).state;
    expect(currentView(s)).toEqual({
      done: false, prompt: "39,999.", caption: "Less?", planted: "wrong price", position: 2, total: 3,
    });
  });
});

describe("parseScript", () => {
  it("accepts the documented shape", () => {
    const s = parseScript({ customer_id: "CUS-001", lang: "en", steps: [{ rep_prompt: "x", planted: "p" }] });
    expect(s.steps).toHaveLength(1);
  });
  it("rejects malformed scripts with a readable error", () => {
    expect(() => parseScript(null)).toThrow(/script/i);
    expect(() => parseScript({ customer_id: "x", lang: "en" })).toThrow(/steps/);
    expect(() => parseScript({ customer_id: "x", lang: "en", steps: [{ rep_prompt: 5 }] })).toThrow(/step 1/);
    expect(() => parseScript({ customer_id: "x", lang: "fr", steps: [] })).toThrow(/lang/);
  });
});
