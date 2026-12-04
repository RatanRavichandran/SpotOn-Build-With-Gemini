import { describe, expect, it } from "vitest";
import type { Note } from "../types";
import { addAlert, applyUpdate, currentAlert, elapsedSince, markEnded, markSendResult, markSendTimeout, removeAlert } from "./alert-queue";
import { chime } from "../audio/chime";

const note = (id: string): Note => ({
  id, seq: 1, color: "red", status: "open", latency_ms: 1000, created_at: 0, timings: {},
  check: {
    id, speaker: "rep", type: "PRICE", text: "It is 39,999", details: {}, result: "WRONG",
    confidence: 0.9, seriousness: "HIGH", sources: [], right_fact: "It is 42,999.", say_this: null,
  },
});

describe("elapsedSince", () => {
  it("starts at the base and counts whole local seconds", () => {
    expect(elapsedSince(1000, 1000, 20)).toBe(20);
    expect(elapsedSince(1000, 1999, 20)).toBe(20);
    expect(elapsedSince(1000, 2000, 20)).toBe(21);
    expect(elapsedSince(1000, 8500, 20)).toBe(27);
  });
  it("never goes backwards if the local clock does", () => {
    expect(elapsedSince(5000, 1000, 20)).toBe(20);
  });
});

describe("alert queue", () => {
  it("shows the newest alert and keeps the older ones queued", () => {
    let q = addAlert([], note("a"), 20, 0);
    q = addAlert(q, note("b"), 20, 5);
    expect(q.map((x) => x.note.id)).toEqual(["a", "b"]);
    expect(currentAlert(q)?.note.id).toBe("b");
    expect(currentAlert([])).toBeUndefined();
  });
  it("replaces a repeated alert for the same note instead of stacking it", () => {
    const q = addAlert(addAlert([], note("a"), 20, 0), note("a"), 20, 9);
    expect(q).toHaveLength(1);
    expect(q[0].receivedAt).toBe(9);
  });
  it("closes an alert when the note is seen, and falls back to the older one", () => {
    const q = addAlert(addAlert([], note("a"), 20, 0), note("b"), 20, 1);
    const after = applyUpdate(q, "b", "seen");
    expect(after.map((x) => x.note.id)).toEqual(["a"]);
    expect(currentAlert(after)?.note.id).toBe("a");
  });
  it("marks an alert fixed (shown briefly) and then it can be removed", () => {
    const q = applyUpdate(addAlert([], note("a"), 20, 0), "a", "fixed");
    expect(q[0].state).toBe("fixed");
    expect(removeAlert(q, "a")).toEqual([]);
  });
  it("ignores updates for unknown notes and non-closing statuses", () => {
    const q = addAlert([], note("a"), 20, 0);
    expect(applyUpdate(q, "zzz", "seen")).toBe(q);
    expect(applyUpdate(q, "a", "open")).toBe(q);
  });
});

describe("chime", () => {
  const stub = (state: string) => {
    const started: number[] = [];
    const param = { setValueAtTime() {}, exponentialRampToValueAtTime() {} };
    return {
      started,
      ctx: {
        state, currentTime: 0, destination: {},
        createOscillator: () => ({ frequency: {}, connect() {}, start: (t: number) => started.push(t), stop() {} }),
        createGain: () => ({ gain: param, connect() {} }),
      },
    };
  };
  it("plays two tones when the context is running", () => {
    const s = stub("running");
    expect(chime(s.ctx)).toBe(true);
    expect(s.started).toHaveLength(2);
  });
  it("is silent when the browser has the context suspended", () => {
    const s = stub("suspended");
    expect(chime(s.ctx)).toBe(false);
    expect(s.started).toHaveLength(0);
  });
});

describe("mark seen confirmation states", () => {
  const one = () => addAlert([], note("a"), 20, 0);
  it("starts idle and not ended", () => {
    expect(one()[0]).toMatchObject({ send: "idle", ended: false });
  });
  it("a sent message waits (sending) and the alert stays until the echo", () => {
    const q = markSendResult(one(), "a", true);
    expect(q[0].send).toBe("sending");
    expect(q).toHaveLength(1);
    expect(applyUpdate(q, "a", "seen")).toEqual([]); // confirmed by the note_update echo
  });
  it("a message that could not be sent keeps the alert and marks it failed", () => {
    const q = markSendResult(one(), "a", false);
    expect(q[0].send).toBe("failed");
    expect(markSendResult(q, "a", true)[0].send).toBe("sending"); // retry
  });
  it("times out only while still waiting for the echo", () => {
    expect(markSendTimeout(markSendResult(one(), "a", true), "a")[0].send).toBe("timeout");
    expect(markSendTimeout(one(), "a")[0].send).toBe("idle");
    expect(markSendTimeout(markSendResult(one(), "a", false), "a")[0].send).toBe("failed");
  });
  it("a fixed echo also closes it (after the brief fixed state)", () => {
    const q = applyUpdate(markSendResult(one(), "a", true), "a", "fixed");
    expect(q[0].state).toBe("fixed");
  });
  it("marks every alert as from an ended call", () => {
    const q = markEnded(addAlert(one(), note("b"), 20, 1));
    expect(q.every((a) => a.ended)).toBe(true);
  });
});
