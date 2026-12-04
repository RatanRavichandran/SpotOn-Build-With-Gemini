import { describe, expect, it } from "vitest";
import { liveCaptureSupport, micErrorMessage, micSupport, tabAudioMissingMessage } from "./capture";

const CHROME = "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/126.0.0.0 Safari/537.36";
const EDGE = `${CHROME} Edg/126.0.0.0`;
const FIREFOX = "Mozilla/5.0 (Windows NT 10.0; Win64; x64; rv:128.0) Gecko/20100101 Firefox/128.0";
const SAFARI = "Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7) AppleWebKit/605.1.15 (KHTML, like Gecko) Version/17.5 Safari/605.1.15";
const ANDROID = "Mozilla/5.0 (Linux; Android 14; Pixel 8) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/126.0.0.0 Mobile Safari/537.36";
const withDisplay = { mediaDevices: { getUserMedia() {}, getDisplayMedia() {} } };

describe("liveCaptureSupport", () => {
  it("allows desktop Chrome and Edge that expose getDisplayMedia", () => {
    expect(liveCaptureSupport(CHROME, withDisplay)).toEqual({ ok: true });
    expect(liveCaptureSupport(EDGE, withDisplay)).toEqual({ ok: true });
  });
  it("rejects Firefox, Safari and mobile Chrome with a notice naming Chrome", () => {
    for (const ua of [FIREFOX, SAFARI, ANDROID]) {
      const r = liveCaptureSupport(ua, withDisplay);
      expect(r.ok).toBe(false);
      expect(r.ok === false && r.message).toMatch(/Chrome/);
    }
  });
  it("rejects Chrome without getDisplayMedia (insecure page)", () => {
    const r = liveCaptureSupport(CHROME, { mediaDevices: undefined });
    expect(r.ok).toBe(false);
  });
});

describe("micSupport", () => {
  it("needs getUserMedia", () => {
    expect(micSupport(withDisplay)).toEqual({ ok: true });
    const r = micSupport({ mediaDevices: undefined });
    expect(r.ok === false && r.message).toMatch(/microphone/i);
  });
});

describe("micErrorMessage", () => {
  const err = (name: string) => Object.assign(new Error("x"), { name });
  it("explains a denied permission with how to fix it", () => {
    expect(micErrorMessage(err("NotAllowedError"))).toMatch(/blocked.*address bar|address bar.*allow/i);
  });
  it("explains a missing device", () => {
    expect(micErrorMessage(err("NotFoundError"))).toMatch(/no microphone/i);
  });
  it("explains a device in use", () => {
    expect(micErrorMessage(err("NotReadableError"))).toMatch(/another (app|program)/i);
  });
  it("falls back to a generic message", () => {
    expect(micErrorMessage(new Error("boom"))).toMatch(/could not start the microphone/i);
    expect(micErrorMessage("weird")).toMatch(/could not start the microphone/i);
  });
});

describe("tab capture messages", () => {
  it("tells the user to tick Share tab audio", () => {
    expect(tabAudioMissingMessage()).toMatch(/Share tab audio/);
  });
});
