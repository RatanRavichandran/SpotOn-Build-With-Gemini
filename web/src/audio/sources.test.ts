import { afterEach, expect, it, vi } from "vitest";
import { tabSource } from "./sources";

afterEach(() => vi.unstubAllGlobals());

it.each(["monitor", "window", undefined])("stops every track when a %s share contains audio", async (displaySurface) => {
  const video = { stop: vi.fn(), getSettings: () => ({ displaySurface }) };
  const audio = { stop: vi.fn(), addEventListener: vi.fn() };
  const stream = {
    getVideoTracks: () => [video],
    getAudioTracks: () => [audio],
    getTracks: () => [video, audio],
    removeTrack: vi.fn(),
  };
  const getDisplayMedia = vi.fn().mockResolvedValue(stream);
  vi.stubGlobal("navigator", { mediaDevices: { getDisplayMedia } });
  const addModule = vi.fn().mockRejectedValue(new Error("worklet must not start"));
  const ctx = { audioWorklet: { addModule } } as unknown as AudioContext;

  await expect(tabSource(ctx, vi.fn(), vi.fn())).rejects.toMatchObject({ name: "NotBrowserTabError" });
  expect(getDisplayMedia).toHaveBeenCalledWith({ audio: true, video: true, selfBrowserSurface: "exclude" });
  expect(video.stop).toHaveBeenCalledOnce();
  expect(audio.stop).toHaveBeenCalledOnce();
  expect(addModule).not.toHaveBeenCalled();
});
