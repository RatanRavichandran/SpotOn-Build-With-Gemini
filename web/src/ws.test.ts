import { describe, expect, it } from "vitest";
import { encodeAudioFrame } from "./ws";

describe("encodeAudioFrame", () => {
  it.each([0, 1, 2] as const)("puts channel %i in byte 0 and keeps 1280 payload bytes", (channel) => {
    const pcm = new Int16Array(640).fill(1000);
    const frame = new Uint8Array(encodeAudioFrame(channel, pcm));
    expect(frame[0]).toBe(channel);
    expect(frame.length).toBe(1280 + 1);
  });

  it("writes samples as little-endian PCM16", () => {
    const pcm = new Int16Array(640);
    pcm[0] = 0x1234;
    pcm[1] = -2;
    const frame = new Uint8Array(encodeAudioFrame(0, pcm));
    expect(Array.from(frame.slice(1, 5))).toEqual([0x34, 0x12, 0xfe, 0xff]);
  });
});
