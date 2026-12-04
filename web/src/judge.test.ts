// @vitest-environment happy-dom
import { afterEach, beforeEach, expect, it, vi } from "vitest";
import { captureJudgeToken, judgeToken } from "./judge";
import { CallSocket } from "./ws";

function memoryStorage(): Storage {
  const m = new Map<string, string>();
  return {
    get length() { return m.size; }, clear: () => m.clear(), getItem: (k) => m.get(k) ?? null,
    key: (i) => [...m.keys()][i] ?? null, removeItem: (k) => void m.delete(k), setItem: (k, v) => void m.set(k, v),
  };
}

beforeEach(() => {
  vi.stubGlobal("sessionStorage", memoryStorage());
  vi.stubGlobal("localStorage", memoryStorage());
  Object.defineProperty(window, "sessionStorage", { value: sessionStorage, configurable: true });
  Object.defineProperty(window, "localStorage", { value: localStorage, configurable: true });
  history.replaceState(null, "", "/");
});
afterEach(() => vi.unstubAllGlobals());

it("keeps the token in sessionStorage only and strips it from the visible URL", () => {
  history.replaceState(null, "", "/?judge=s3cret&lang=en#top");
  captureJudgeToken();
  expect(judgeToken()).toBe("s3cret");
  expect(localStorage.length).toBe(0);
  expect(location.search).toBe("?lang=en");
  expect(location.hash).toBe("#top");
  expect(location.href).not.toContain("s3cret");
});

it("does nothing without a token and ignores an empty one", () => {
  captureJudgeToken();
  expect(judgeToken()).toBeNull();
  history.replaceState(null, "", "/?judge=");
  captureJudgeToken();
  expect(judgeToken()).toBeNull();
  expect(location.search).toBe("");
});

it("sends the token as judge_token in the start message, for every mode", () => {
  sessionStorage.setItem("spoton.judge", "s3cret");
  const sent: string[] = [];
  const fake = { readyState: 1, send: (s: string) => sent.push(s), addEventListener: vi.fn() };
  const sock = new CallSocket("wss://example.test/ws/call/1", () => fake as unknown as WebSocket);
  for (const mode of ["replay", "talk", "live"] as const) {
    sock.start({ type: "start", mode, script_id: null, customer_id: "CUS-001", lang: "en", noise: "off" });
  }
  expect(sent.map((s) => JSON.parse(s).judge_token)).toEqual(["s3cret", "s3cret", "s3cret"]);
  sock.send({ type: "end" });
  expect(JSON.parse(sent[3])).toEqual({ type: "end" }); // only the start message carries it
});

it("sends nothing extra when there is no token", () => {
  const sent: string[] = [];
  const fake = { readyState: 1, send: (s: string) => sent.push(s), addEventListener: vi.fn() };
  new CallSocket("wss://example.test/ws/call/1", () => fake as unknown as WebSocket).start({ type: "start", mode: "replay", script_id: null, customer_id: "C", lang: "en", noise: "off" });
  expect("judge_token" in JSON.parse(sent[0])).toBe(false);
});
