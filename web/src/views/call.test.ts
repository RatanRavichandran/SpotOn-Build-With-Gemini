// @vitest-environment happy-dom
import { afterEach, expect, it, vi } from "vitest";
import { micSource, tabSource } from "../audio/sources";
import { renderCall } from "./call";
import { CallSocket } from "../ws";

vi.mock("../audio/sources", () => ({ micSource: vi.fn(), tabSource: vi.fn() }));
vi.mock("../audio/capture", { spy: true });
import { liveCaptureSupport, micSupport } from "../audio/capture";

const ws = vi.hoisted(() => ({
  on: vi.fn(), opened: vi.fn(), start: vi.fn(), send: vi.fn(), close: vi.fn(),
}));
vi.mock("../ws", () => ({
  backendUrl: () => "wss://example.test",
  backendProblem: () => null,
  CallSocket: vi.fn(function () { return ws; }),
}));

function setup(mode: "talk" | "live") {
  vi.mocked(micSupport).mockReturnValue({ ok: true });
  vi.mocked(liveCaptureSupport).mockReturnValue({ ok: true });
  const closeAudio = vi.fn();
  vi.stubGlobal("AudioContext", class {
    state = "suspended";
    async resume() {}
    async close() { closeAudio(); this.state = "closed"; }
  });
  const root = document.createElement("div");
  const view = renderCall({ root, params: {}, query: new URLSearchParams({ mode }) });
  return { root, view, closeAudio, start: () => root.querySelector<HTMLButtonElement>(".setup-actions button")!.click() };
}

afterEach(() => {
  vi.resetAllMocks();
  vi.unstubAllGlobals();
});

function liveTracks() {
  const tab = { stop: vi.fn() };
  const mic = { stop: vi.fn() };
  let onTabEnded: () => void = () => {};
  vi.mocked(tabSource).mockImplementation(async (_ctx, _onFrame, onEnded) => {
    onTabEnded = onEnded;
    return tab;
  });
  vi.mocked(micSource).mockResolvedValue(mic);
  ws.opened.mockResolvedValue(undefined);
  return { tab, mic, stopSharing: () => onTabEnded() };
}

it("rejects a live start when sharing stops while microphone permission is pending", async () => {
  const { root, view, start, closeAudio } = setup("live");
  const { tab, mic, stopSharing } = liveTracks();
  let grantMic: () => void = () => {};
  vi.mocked(micSource).mockReturnValue(new Promise((resolve) => { grantMic = () => resolve(mic); }));
  try {
    start();
    await vi.waitFor(() => expect(micSource).toHaveBeenCalledOnce());
    stopSharing();
    await vi.waitFor(() => expect(root.querySelector(".setup-msg")?.textContent).toContain("Tab sharing stopped"));
    expect(tab.stop).toHaveBeenCalledOnce();
    expect(closeAudio).toHaveBeenCalledOnce();
    expect(CallSocket).not.toHaveBeenCalled();
    grantMic();
    await vi.waitFor(() => expect(mic.stop).toHaveBeenCalledOnce());
  } finally {
    view.dispose?.();
  }
});

it("cleans up and allows retry if sharing stops during the socket handshake", async () => {
  const { root, view, start, closeAudio } = setup("live");
  const { tab, mic, stopSharing } = liveTracks();
  let openSocket: () => void = () => {};
  ws.opened.mockReturnValueOnce(new Promise<void>((resolve) => { openSocket = resolve; }));
  try {
    start();
    await vi.waitFor(() => expect(ws.opened).toHaveBeenCalledOnce());
    stopSharing();
    await vi.waitFor(() => expect(root.querySelector(".setup-msg")?.textContent).toContain("Tab sharing stopped"));
    expect(ws.close).toHaveBeenCalledOnce();
    expect(tab.stop).toHaveBeenCalledOnce();
    expect(mic.stop).toHaveBeenCalledOnce();
    expect(closeAudio).toHaveBeenCalledOnce();
    openSocket();
    await Promise.resolve();
    expect(ws.start).not.toHaveBeenCalled();
    start();
    await vi.waitFor(() => expect(ws.start).toHaveBeenCalledOnce());
  } finally {
    view.dispose?.();
  }
});

it("releases audio and stops the clock on End call while accepting the server's final status", async () => {
  const { root, view, start, closeAudio } = setup("live");
  const { tab, mic } = liveTracks();
  const clearClock = vi.spyOn(window, "clearInterval");
  const setClock = vi.spyOn(window, "setInterval");
  try {
    start();
    await vi.waitFor(() => expect(ws.start).toHaveBeenCalledOnce());
    const status = ws.on.mock.calls.find(([type]) => type === "status")![1];
    status({ type: "status", state: "live", reason: null });
    const clock = setClock.mock.results.at(-1)!.value;
    root.querySelector<HTMLButtonElement>(".call-foot .danger")!.click();
    expect(ws.send).toHaveBeenCalledWith({ type: "end" });
    expect(ws.close).not.toHaveBeenCalled();
    expect(tab.stop).toHaveBeenCalledOnce();
    expect(mic.stop).toHaveBeenCalledOnce();
    expect(closeAudio).toHaveBeenCalledOnce();
    expect(clearClock).toHaveBeenCalledWith(clock);
    status({ type: "status", state: "ended", reason: "user" });
    expect(root.querySelector(".banner")?.textContent).toContain("The call was ended.");
  } finally {
    view.dispose?.();
    setClock.mockRestore();
    clearClock.mockRestore();
  }
});

it("requests tab sharing during the start click and stops a share granted after leaving", async () => {
  const { view, start } = setup("live");
  const stop = vi.fn();
  let grantShare: (capture: { stop(): void }) => void = () => {};
  vi.mocked(tabSource).mockReturnValue(new Promise((resolve) => { grantShare = resolve; }));
  start();
  try {
    expect(tabSource).toHaveBeenCalledOnce();
  } finally {
    view.dispose?.();
    grantShare({ stop });
  }
  await vi.waitFor(() => expect(stop).toHaveBeenCalledOnce());
  expect(micSource).not.toHaveBeenCalled();
});

it.each([
  ["NotAllowedError", "The microphone is blocked"],
  ["NotFoundError", "No microphone was found"],
])("shows a retry message when the microphone returns %s", async (name, message) => {
  const { root, view, start } = setup("talk");
  vi.stubGlobal("fetch", vi.fn().mockResolvedValue({
    ok: true,
    json: async () => ({ customer_id: "CUS-001", lang: "en", steps: [] }),
  }));
  vi.mocked(micSource).mockRejectedValue(new DOMException("", name));
  try {
    start();
    await vi.waitFor(() => expect(root.querySelector(".setup-msg")?.textContent).toContain(message));
    expect(root.querySelector(".setup-actions button")?.textContent).toBe("Try again");
  } finally {
    view.dispose?.();
  }
});
