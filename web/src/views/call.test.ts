// @vitest-environment happy-dom
import { afterEach, expect, it, vi } from "vitest";
import { micSource, startReplay, tabSource, wavSource, type Capture, type WavClip } from "../audio/sources";
import { renderCall } from "./call";
import { CallSocket } from "../ws";

vi.mock("../audio/sources", { spy: true });
vi.mock("../audio/capture", { spy: true });
import { liveCaptureSupport, micSupport } from "../audio/capture";

const ws = vi.hoisted(() => ({
  on: vi.fn(), opened: vi.fn(), start: vi.fn(), send: vi.fn(), close: vi.fn(), sendAudio: vi.fn(),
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
  const addModule = vi.fn();
  vi.stubGlobal("AudioContext", class {
    state = "suspended";
    audioWorklet = { addModule };
    async resume() {}
    async close() { closeAudio(); this.state = "closed"; }
  });
  const root = document.createElement("div");
  const view = renderCall({ root, params: {}, query: new URLSearchParams({ mode }) });
  return { root, view, closeAudio, addModule, start: () => root.querySelector<HTMLButtonElement>(".setup-actions button")!.click() };
}

afterEach(() => {
  vi.resetAllMocks();
  vi.unstubAllGlobals();
  vi.unstubAllEnvs();
});

function browserTab() {
  const video = { stop: vi.fn(), getSettings: () => ({ displaySurface: "browser" }) };
  const audio = Object.assign(new EventTarget(), { stop: vi.fn(), readyState: "live" });
  const removeTrack = vi.fn();
  const stream = {
    getVideoTracks: () => [video],
    getAudioTracks: () => [audio],
    getTracks: () => removeTrack.mock.calls.length ? [audio] : [video, audio],
    removeTrack,
  };
  const getDisplayMedia = vi.fn<() => Promise<typeof stream>>().mockResolvedValue(stream);
  vi.stubGlobal("navigator", { mediaDevices: { getDisplayMedia } });
  return { audio, video, stream, getDisplayMedia };
}

it("stops a granted tab immediately when leaving during worklet setup", async () => {
  const { start, view, addModule } = setup("live");
  const { audio, video } = browserTab();
  let failModule: (reason: Error) => void = () => {};
  addModule.mockReturnValue(new Promise<void>((_, reject) => { failModule = reject; }));
  start();
  await vi.waitFor(() => expect(addModule).toHaveBeenCalledOnce());
  view.dispose?.();
  try {
    expect(video.stop).toHaveBeenCalledOnce();
    expect(audio.stop).toHaveBeenCalledOnce();
  } finally {
    failModule(new Error("context closed during module load"));
  }
  expect(micSource).not.toHaveBeenCalled();
});

it("offers a retry when sharing ends before the tab worklet has loaded", async () => {
  const { root, view, start, addModule, closeAudio } = setup("live");
  const { audio } = browserTab();
  let finishModule: () => void = () => {};
  addModule.mockReturnValue(new Promise<void>((resolve) => { finishModule = resolve; }));
  const workletNode = vi.fn();
  vi.stubGlobal("AudioWorkletNode", workletNode);
  try {
    start();
    await vi.waitFor(() => expect(addModule).toHaveBeenCalledOnce());
    audio.dispatchEvent(new Event("ended"));
    await vi.waitFor(() => expect(root.querySelector(".setup-msg")?.textContent).toContain("Tab sharing stopped"));
    expect(audio.stop).toHaveBeenCalledOnce();
    expect(closeAudio).toHaveBeenCalledOnce();
    expect(micSource).not.toHaveBeenCalled();
    finishModule();
    await Promise.resolve();
    expect(workletNode).not.toHaveBeenCalled();
  } finally {
    view.dispose?.();
  }
});

it("stops a granted microphone immediately when leaving during worklet setup", async () => {
  const { start, view, addModule } = setup("live");
  const tab = { stop: vi.fn() };
  vi.mocked(tabSource).mockResolvedValue(tab);
  const mic = { stop: vi.fn() };
  const getUserMedia = vi.fn().mockResolvedValue({ getTracks: () => [mic] });
  vi.stubGlobal("navigator", { mediaDevices: { getUserMedia } });
  addModule.mockReturnValue(new Promise<void>(() => {}));
  start();
  try {
    await vi.waitFor(() => expect(addModule).toHaveBeenCalledOnce());
  } finally {
    view.dispose?.();
  }
  expect(tab.stop).toHaveBeenCalledOnce();
  expect(mic.stop).toHaveBeenCalledOnce();
  expect(CallSocket).not.toHaveBeenCalled();
});

it("stops a late tab grant after leaving without loading a worklet", async () => {
  const { start, view, addModule } = setup("live");
  const { audio, video, stream, getDisplayMedia } = browserTab();
  let grantTab: () => void = () => {};
  getDisplayMedia.mockReturnValue(new Promise((resolve) => { grantTab = () => resolve(stream); }));
  start();
  view.dispose?.();
  grantTab();
  await vi.waitFor(() => expect(audio.stop).toHaveBeenCalledOnce());
  expect(video.stop).toHaveBeenCalledOnce();
  expect(addModule).not.toHaveBeenCalled();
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

it("routes held space-bar speech to Ask and pauses rep input until the private answer ends", async () => {
  const { root, view, start, closeAudio } = setup("live");
  const { mic } = liveTracks();
  ws.send.mockReturnValue(true);
  const frame = new Int16Array([1]);
  try {
    start();
    await vi.waitFor(() => expect(ws.start).toHaveBeenCalledOnce());
    const onStatus = ws.on.mock.calls.find(([type]) => type === "status")![1];
    onStatus({ type: "status", state: "live", reason: null });
    const onRepFrame = vi.mocked(micSource).mock.calls[0][1];
    onRepFrame(frame);
    window.dispatchEvent(new KeyboardEvent("keydown", { code: "Space" }));
    onRepFrame(frame);
    window.dispatchEvent(new KeyboardEvent("keyup", { code: "Space" }));
    onRepFrame(frame);
    expect(ws.send.mock.calls).toEqual([[{ type: "ask_start" }], [{ type: "ask_end" }]]);
    expect(ws.sendAudio.mock.calls).toEqual([[0, frame], [2, frame]]);

    const onText = ws.on.mock.calls.find(([type]) => type === "ask_transcript")![1];
    const onDone = ws.on.mock.calls.find(([type]) => type === "ask_done")![1];
    onText({ type: "ask_transcript", text: "Seven days, unopened." });
    onDone({ type: "ask_done", reason: "complete" });
    onRepFrame(frame);
    expect(root.textContent).toContain("Only you hear this");
    expect(root.textContent).toContain("Seven days, unopened.");
    expect(root.querySelector(".transcript")?.textContent).toBe("");
    expect(ws.sendAudio.mock.calls).toEqual([[0, frame], [2, frame], [0, frame]]);
    expect(closeAudio).toHaveBeenCalledOnce();
    expect(mic.stop).not.toHaveBeenCalled();
  } finally {
    view.dispose?.();
  }
});

it("holds the rep's place in the transcript when they start talking, before the words arrive", async () => {
  const { root, view, start } = setup("live");
  liveTracks();
  ws.send.mockReturnValue(true);
  try {
    start();
    await vi.waitFor(() => expect(ws.start).toHaveBeenCalledOnce());
    const onTranscript = ws.on.mock.calls.find(([type]) => type === "transcript")![1];
    onTranscript({ type: "transcript", side: "customer", turn_id: "customer-t-001", text: "How long?", final: false });
    onTranscript({ type: "transcript", side: "rep", turn_id: "rep-t-001", text: "", final: false });
    onTranscript({ type: "transcript", side: "customer", turn_id: "customer-t-002", text: "And the fee?", final: false });
    onTranscript({ type: "transcript", side: "rep", turn_id: "rep-t-001", text: "Seven days.", final: false });
    const bubbles = [...root.querySelectorAll(".transcript .bubble")].map((b) => b.textContent);
    expect(bubbles).toEqual(["CustomerHow long?", "RepSeven days.", "CustomerAnd the fee?"]);
  } finally {
    view.dispose?.();
  }
});

it("keeps replay ducked until the private audio finishes playing", async () => {
  const mic = { stop: vi.fn() };
  vi.mocked(micSource).mockResolvedValue(mic);
  vi.mocked(wavSource).mockResolvedValue({} as WavClip);
  const replay = { stop: vi.fn(), setVolume: vi.fn(), done: new Promise<void>(() => {}) };
  vi.mocked(startReplay).mockReturnValue(replay);
  vi.stubGlobal("fetch", vi.fn().mockResolvedValue({ ok: true, json: async () => [{ id: "demo" }] }));
  const contexts: TestAudioContext[] = [];
  const samples = new Float32Array(1);
  const source = { connect: vi.fn(), start: vi.fn(), onended: () => {} };
  class TestAudioContext {
    state = "running";
    currentTime = 1;
    destination = {};
    createBuffer = vi.fn(() => ({ duration: 1 / 24000, getChannelData: () => samples }));
    createBufferSource = vi.fn(() => source);
    constructor() { contexts.push(this); }
    async resume() {}
    async close() { this.state = "closed"; }
  }
  vi.stubGlobal("AudioContext", TestAudioContext);
  ws.opened.mockResolvedValue(undefined);
  ws.send.mockReturnValue(true);
  const root = document.createElement("div");
  const view = renderCall({ root, params: {}, query: new URLSearchParams({ mode: "replay", script: "demo" }) });
  try {
    await vi.waitFor(() => expect(startReplay).toHaveBeenCalledOnce());
    const onStatus = ws.on.mock.calls.find(([type]) => type === "status")![1];
    onStatus({ type: "status", state: "live", reason: null });
    window.dispatchEvent(new KeyboardEvent("keydown", { code: "Space" }));
    await Promise.resolve(); // the microphone grant resolves while Space is held
    expect(replay.setVolume.mock.calls).toEqual([[0.2]]);
    window.dispatchEvent(new KeyboardEvent("keyup", { code: "Space" }));
    expect(mic.stop).toHaveBeenCalledOnce();

    const onAudio = ws.on.mock.calls.find(([type]) => type === "ask_audio")![1];
    const onDone = ws.on.mock.calls.find(([type]) => type === "ask_done")![1];
    onAudio({ type: "ask_audio", pcm: new Uint8Array([0, 192]).buffer });
    onDone({ type: "ask_done", reason: "complete" });
    expect(contexts[0].createBuffer).not.toHaveBeenCalled();
    expect(contexts[1].createBuffer).toHaveBeenCalledWith(1, 1, 24000);
    expect(samples[0]).toBe(-0.5);
    expect(source.connect).toHaveBeenCalledWith(contexts[1].destination);
    expect(replay.setVolume.mock.calls).toEqual([[0.2]]);
    expect(contexts[1].state).toBe("running");
    source.onended();
    expect(replay.setVolume.mock.calls).toEqual([[0.2], [1]]);
    expect(contexts[1].state).toBe("closed");
  } finally {
    view.dispose?.();
  }
});

it("keeps a held question private after the server reports an early Ask failure", async () => {
  const { view, start, closeAudio } = setup("live");
  liveTracks();
  ws.send.mockReturnValue(true);
  try {
    start();
    await vi.waitFor(() => expect(ws.start).toHaveBeenCalledOnce());
    const onStatus = ws.on.mock.calls.find(([type]) => type === "status")![1];
    onStatus({ type: "status", state: "live", reason: null });
    const onRepFrame = vi.mocked(micSource).mock.calls[0][1];
    const onDone = ws.on.mock.calls.find(([type]) => type === "ask_done")![1];
    window.dispatchEvent(new KeyboardEvent("keydown", { code: "Space" }));
    onDone({ type: "ask_done", reason: "error" });
    onRepFrame(new Int16Array([1]));
    expect(ws.sendAudio).not.toHaveBeenCalled();
    expect(closeAudio).toHaveBeenCalledOnce();

    window.dispatchEvent(new KeyboardEvent("keyup", { code: "Space" }));
    onRepFrame(new Int16Array([2]));
    expect(ws.send).toHaveBeenLastCalledWith({ type: "ask_end" });
    expect(ws.sendAudio.mock.calls).toEqual([[0, new Int16Array([2])]]);
  } finally {
    view.dispose?.();
  }
});

it("keeps a held question private if private playback cannot open", async () => {
  const { view, start } = setup("live");
  liveTracks();
  const CallAudioContext = AudioContext;
  let openings = 0;
  vi.stubGlobal("AudioContext", class extends CallAudioContext {
    constructor() {
      super();
      if (++openings === 2) throw new Error("No playback context available");
    }
  });
  try {
    start();
    await vi.waitFor(() => expect(ws.start).toHaveBeenCalledOnce());
    const onStatus = ws.on.mock.calls.find(([type]) => type === "status")![1];
    onStatus({ type: "status", state: "live", reason: null });
    const onRepFrame = vi.mocked(micSource).mock.calls[0][1];
    window.dispatchEvent(new KeyboardEvent("keydown", { code: "Space" }));
    onRepFrame(new Int16Array([1]));
    expect(ws.sendAudio).not.toHaveBeenCalled();
    window.dispatchEvent(new KeyboardEvent("keyup", { code: "Space" }));
    onRepFrame(new Int16Array([2]));
    expect(ws.sendAudio.mock.calls).toEqual([[0, new Int16Array([2])]]);
  } finally {
    view.dispose?.();
  }
});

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
  let grantShare: (capture: Capture) => void = () => {};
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

it("mixes the store-floor noise into both streams but plays it once", async () => {
  const speech = Float32Array.from({ length: 6400 }, (_, i) => 0.3 * Math.sin(i / 5));
  const clip = (): WavClip => ({
    buffer: { sampleRate: 16000, getChannelData: () => speech } as unknown as AudioBuffer,
    frames: [new Int16Array(640)],
  });
  const rep = clip();
  const customer = clip();
  vi.mocked(wavSource).mockResolvedValueOnce(rep).mockResolvedValueOnce(customer);
  vi.mocked(startReplay).mockReturnValue({ stop: vi.fn(), setVolume: vi.fn(), done: new Promise<void>(() => {}) });
  const bed = Float32Array.from({ length: 1000 }, (_, i) => Math.sin(i * 1.3));
  vi.stubGlobal("fetch", vi.fn(async (url: string) =>
    url.endsWith("index.json") ? { ok: true, json: async () => [{ id: "demo" }] } : { ok: true, arrayBuffer: async () => new ArrayBuffer(8) }));
  class NoiseContext {
    state = "running";
    destination = {};
    audioWorklet = { addModule: vi.fn() };
    decodeAudioData = vi.fn(async () => ({ getChannelData: () => bed }));
    createBuffer = vi.fn((_c: number, length: number, sampleRate: number) => ({ length, sampleRate, copyToChannel: vi.fn() }));
    async resume() {}
    async close() { this.state = "closed"; }
  }
  vi.stubGlobal("AudioContext", NoiseContext);
  ws.opened.mockResolvedValue(undefined);
  const root = document.createElement("div");
  const view = renderCall({ root, params: {}, query: new URLSearchParams({ mode: "replay", script: "demo", noise: "busy" }) });
  try {
    await vi.waitFor(() => expect(startReplay).toHaveBeenCalledOnce());
    const clips = vi.mocked(startReplay).mock.calls[0][1];
    expect(clips[0].clip).not.toBe(rep); // the rep track is played with the noise in it
    expect(clips[1].clip.buffer).toBe(customer.buffer); // the customer track is played clean
    expect(clips[0].clip.frames).toHaveLength(10); // both streams carry the noise
    expect(clips[1].clip.frames).toHaveLength(10);
    expect(clips[1].clip.frames[0].some((v) => v !== 0)).toBe(true);
    expect(ws.start).toHaveBeenCalledWith(expect.objectContaining({ noise: "busy" }));
    expect(root.querySelector(".noise-chip")?.textContent).toContain("noisy (20 dB)");
  } finally {
    view.dispose?.();
  }
});

it("treats an unknown noise query value as off", async () => {
  vi.mocked(wavSource).mockResolvedValue({} as WavClip);
  vi.mocked(startReplay).mockReturnValue({ stop: vi.fn(), setVolume: vi.fn(), done: new Promise<void>(() => {}) });
  vi.stubGlobal("fetch", vi.fn().mockResolvedValue({ ok: true, json: async () => [{ id: "demo" }] }));
  vi.stubGlobal("AudioContext", class {
    state = "running";
    destination = {};
    async resume() {}
    async close() {}
  });
  ws.opened.mockResolvedValue(undefined);
  const root = document.createElement("div");
  const view = renderCall({ root, params: {}, query: new URLSearchParams({ mode: "replay", script: "demo", noise: "<b>x" }) });
  try {
    await vi.waitFor(() => expect(startReplay).toHaveBeenCalledOnce());
    expect(ws.start).toHaveBeenCalledWith(expect.objectContaining({ noise: "off" }));
  } finally {
    view.dispose?.();
  }
});

it.each([
  [{ reason: "busy" }, "busy right now"],
  [{ reason: "rate_limited", retry_after_min: 42 }, "42 minutes"],
])("refusal %j says why and shows the demo video button when a URL is set", async (extra, text) => {
  vi.stubEnv("VITE_DEMO_VIDEO_URL", "https://video.example/demo");
  const root = await refused(extra);
  expect(root.querySelector(".banner")!.textContent).toContain(text);
  const link = root.querySelector<HTMLAnchorElement>(".demo-video a.btn.primary")!;
  expect(link.href).toBe("https://video.example/demo");
  expect(link.rel).toContain("noopener");
  expect(root.textContent).not.toContain("Preparing the call summary");
});

it.each([[{ reason: "busy" }], [{ reason: "rate_limited", retry_after_min: 5 }]])(
  "refusal %j without a demo URL shows plain text and no link", async (extra) => {
    vi.stubEnv("VITE_DEMO_VIDEO_URL", "");
    const root = await refused(extra);
    expect(root.querySelector(".demo-video")).toBeNull();
    expect(root.querySelectorAll(".banner a[href^=http]")).toHaveLength(0);
    expect(root.querySelector(".banner")!.textContent).toContain("recorded demo video");
  });

async function refused(extra: object): Promise<HTMLElement> {
  vi.mocked(wavSource).mockResolvedValue({} as WavClip);
  vi.mocked(startReplay).mockReturnValue({ stop: vi.fn(), setVolume: vi.fn(), done: new Promise<void>(() => {}) });
  vi.stubGlobal("fetch", vi.fn().mockResolvedValue({ ok: true, json: async () => [{ id: "demo" }] }));
  vi.stubGlobal("AudioContext", class {
    state = "running";
    destination = {};
    async resume() {}
    async close() {}
  });
  ws.opened.mockResolvedValue(undefined);
  const root = document.createElement("div");
  renderCall({ root, params: {}, query: new URLSearchParams({ mode: "replay", script: "demo" }) });
  await vi.waitFor(() => expect(ws.on.mock.calls.some(([type]) => type === "status")).toBe(true));
  ws.on.mock.calls.find(([type]) => type === "status")![1]({ type: "status", state: "ended", ...extra });
  return root;
}

it("leads each note card with a status icon matching its colour and keeps the title", async () => {
  const { root, view, start } = setup("live");
  liveTracks();
  try {
    start();
    await vi.waitFor(() => expect(ws.start).toHaveBeenCalledOnce());
    const noteEvent = ws.on.mock.calls.find(([type]) => type === "note")![1];
    const make = (id: string, color: "red" | "yellow" | "green", result: string) => ({
      id, seq: 1, color, status: "open", latency_ms: 1200, created_at: 0, timings: {},
      check: { id, speaker: "rep", type: "PRICE", text: "It is 39,999", details: {}, result,
        confidence: 0.9, seriousness: "HIGH", sources: [], right_fact: "It is 42,999.", say_this: null },
    });
    noteEvent({ type: "note", note: make("n-red", "red", "WRONG") });
    noteEvent({ type: "note", note: make("n-yellow", "yellow", "CANT_TELL") });
    noteEvent({ type: "note", note: make("n-green", "green", "PARTLY_RIGHT") });
    const icon = (color: string) => root.querySelector(`.note.${color} .note-top svg.note-icon use`)?.getAttribute("href");
    expect(icon("red")).toBe("#ico-status-error");
    expect(icon("yellow")).toBe("#ico-status-warning");
    expect(icon("green")).toBe("#ico-status-ok");
    expect(root.querySelector(".note.red .note-top svg")!.getAttribute("aria-hidden")).toBe("true");
    expect(root.querySelector(".note.red h3")!.textContent).toBe("Wrong price");
  } finally {
    view.dispose?.();
  }
});

it("marks the call root while the rep is live, while a turn is being checked and while the AI customer speaks", async () => {
  const { root, view, start } = setup("live");
  liveTracks();
  const sources: Array<{ onended: (() => void) | null }> = [];
  vi.stubGlobal("AudioContext", class {
    state = "running";
    currentTime = 0;
    destination = {};
    audioWorklet = { addModule: vi.fn() };
    async resume() {}
    async close() { this.state = "closed"; }
    createBuffer(_c: number, n: number) { return { duration: n / 24000, getChannelData: () => new Float32Array(n) }; }
    createBufferSource() {
      const s = { buffer: null, onended: null as (() => void) | null, connect: vi.fn(), start: vi.fn(), stop: vi.fn() };
      sources.push(s);
      return s;
    }
  });
  try {
    start();
    await vi.waitFor(() => expect(ws.start).toHaveBeenCalledOnce());
    const on = (type: string) => ws.on.mock.calls.find(([t]) => t === type)![1];
    const call = root.querySelector(".call")!;
    on("status")({ type: "status", state: "live", reason: null });
    expect(call.classList.contains("is-rep-live")).toBe(true);

    on("turn_closed")({ type: "turn_closed", turn_id: "t1", side: "rep" });
    expect(call.classList.contains("is-checking")).toBe(true);
    on("note")({ type: "note", note: {
      id: "n1", seq: 1, color: "red", status: "open", latency_ms: 900, created_at: 0, timings: {}, turn_id: "t1",
      check: { id: "n1", speaker: "rep", type: "PRICE", text: "x", details: {}, result: "WRONG", confidence: 1,
        seriousness: "HIGH", sources: [], right_fact: "y", say_this: null },
    } });
    expect(call.classList.contains("is-checking")).toBe(false);

    on("customer_audio")({ pcm: new ArrayBuffer(480) });
    expect(call.classList.contains("is-customer-speaking")).toBe(true);
    sources.at(-1)!.onended!();
    expect(call.classList.contains("is-customer-speaking")).toBe(false);

    on("turn_closed")({ type: "turn_closed", turn_id: "t2", side: "rep" });
    on("status")({ type: "status", state: "ended", reason: "user" });
    expect(call.classList.contains("is-rep-live")).toBe(false);
    expect(call.classList.contains("is-checking")).toBe(false);
  } finally {
    view.dispose?.();
  }
});
