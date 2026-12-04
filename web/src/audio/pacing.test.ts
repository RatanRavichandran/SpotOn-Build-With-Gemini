import { describe, expect, it } from "vitest";
import { dueCount, MAX_CATCHUP_FRAMES } from "./pacing";

describe("dueCount", () => {
  it("sends frame 0 at the start and one frame per 40 ms after", () => {
    expect(dueCount(0, 75, 10, 9.99)).toBe(0);
    expect(dueCount(0, 75, 10, 10)).toBe(1);
    expect(dueCount(1, 75, 10, 10.04)).toBe(1);
    expect(dueCount(2, 75, 10, 10.05)).toBe(0);
  });

  it("caps catch-up after a stall to 10 frames (400 ms) per tick", () => {
    expect(MAX_CATCHUP_FRAMES).toBe(10);
    expect(dueCount(0, 75, 10, 15)).toBe(10); // 5 s behind
    expect(dueCount(10, 75, 10, 15)).toBe(10);
  });

  it("never runs past the end of the clip", () => {
    expect(dueCount(73, 75, 10, 60)).toBe(2);
    expect(dueCount(75, 75, 10, 60)).toBe(0);
  });
});
