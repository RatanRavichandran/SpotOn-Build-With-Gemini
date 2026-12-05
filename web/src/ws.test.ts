import { describe, expect, it } from "vitest";
import { backendProblem, CallSocket, encodeAudioFrame, MAX_BUFFERED_BYTES } from "./ws";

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

describe("CallSocket backpressure", () => {
  function fake(bufferedAmount: number) {
    const sent: unknown[] = [];
    const ws = { readyState: 1, bufferedAmount, send: (d: unknown) => sent.push(d), close() {} } as unknown as WebSocket;
    return { sent, sock: new CallSocket("ws://x", () => ws) };
  }
  const pcm = new Int16Array(640);

  it("sends while the socket buffer is below the threshold", () => {
    const { sent, sock } = fake(MAX_BUFFERED_BYTES);
    expect(sock.sendAudio(0, pcm)).toBe(true);
    expect(sent.length).toBe(1);
  });

  it("drops frames (does not queue them) above the threshold", () => {
    const { sent, sock } = fake(MAX_BUFFERED_BYTES + 1);
    expect(sock.sendAudio(0, pcm)).toBe(false);
    expect(sent.length).toBe(0);
  });
});

describe("backendProblem", () => {
  it("accepts ws/wss urls and flags missing, invalid and mixed-content ones", () => {
    expect(backendProblem("wss://api.example.com/ws/call/1", "https:")).toBeNull();
    expect(backendProblem("ws://localhost:8080/ws/call/1", "http:")).toBeNull();
    expect(backendProblem("/ws/call/1", "https:")).toMatch(/VITE_BACKEND_URL/);
    expect(backendProblem("http://x/ws/call/1", "https:")).toMatch(/VITE_BACKEND_URL/);
    expect(backendProblem("ws://api.example.com/ws/call/1", "https:")).toMatch(/wss/);
  });
});

describe("CallSocket.sendRepText", () => {
  it("sends a rep_text control message as JSON", () => {
    const sent: unknown[] = [];
    const ws = { readyState: 1, bufferedAmount: 0, send: (d: unknown) => sent.push(d), close() {} } as unknown as WebSocket;
    new CallSocket("ws://x", () => ws).sendRepText("hi");
    expect(sent.map((d) => JSON.parse(d as string))).toEqual([{ type: "rep_text", text: "hi" }]);
  });
});
