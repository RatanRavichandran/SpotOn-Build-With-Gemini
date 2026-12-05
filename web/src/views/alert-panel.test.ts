// @vitest-environment happy-dom
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import type { Note } from "../types";
import { CONFIRM_TIMEOUT_MS, createAlertPanel } from "./alert-panel";

const note: Note = {
  id: "s-1", seq: 1, color: "red", status: "open", latency_ms: 1000, created_at: 0, timings: {},
  check: {
    id: "s-1", speaker: "rep", type: "PRICE", text: "It is 39,999", details: {}, result: "WRONG",
    confidence: 0.9, seriousness: "HIGH", sources: [], right_fact: "It is 42,999.", say_this: null,
  },
};

beforeEach(() => vi.useFakeTimers());
afterEach(() => vi.useRealTimers());

const setup = (sent: boolean) => {
  const send = vi.fn(() => sent);
  const panel = createAlertPanel({ variant: "slide", onMarkSeen: send });
  panel.add(note, 20);
  const button = () => panel.element.querySelector("button")!;
  return { panel, send, button };
};

describe("alert panel mark seen", () => {
  it("a failed send keeps the alert on screen, says so, and allows a retry", () => {
    const { panel, send, button } = setup(false);
    button().click();
    expect(send).toHaveBeenCalledWith("s-1");
    expect(panel.element.classList.contains("open")).toBe(true);
    expect(panel.element.textContent).toContain("Not sent — connection lost");
    expect(button().disabled).toBe(false);
    expect(button().textContent).toBe("Mark seen");
  });

  it("a sent message waits for the seen echo, then dismisses", () => {
    const { panel, button } = setup(true);
    button().click();
    expect(button().disabled).toBe(true);
    expect(button().textContent).toBe("Sending…");
    expect(panel.element.classList.contains("open")).toBe(true);
    panel.update("s-1", "seen");
    expect(panel.element.classList.contains("open")).toBe(false);
  });

  it("re-enables with a message when no echo arrives in time", () => {
    const { panel, button } = setup(true);
    button().click();
    vi.advanceTimersByTime(CONFIRM_TIMEOUT_MS + 1);
    expect(panel.element.textContent).toContain("Not confirmed — try again");
    expect(button().disabled).toBe(false);
    expect(panel.element.classList.contains("open")).toBe(true);
  });

  it("disables Mark seen while disconnected and after the call ended", () => {
    const { panel, button } = setup(true);
    panel.setConnected(false);
    expect(button().disabled).toBe(true);
    expect(panel.element.textContent).toContain("Not sent — connection lost");
    panel.setConnected(true);
    panel.markEnded();
    expect(button().disabled).toBe(true);
    expect(button().textContent).toBe("Call ended");
    expect(panel.element.classList.contains("open")).toBe(true);
  });
});

it("leads the manager alert with the status icon for its note and keeps its heading", () => {
  vi.useFakeTimers();
  try {
    const panel = createAlertPanel({ variant: "full", onMarkSeen: () => true });
    panel.add(note, 20);
    const svg = panel.element.querySelector(".alert-head svg.note-icon")!;
    expect(svg.querySelector("use")!.getAttribute("href")).toBe("#ico-status-error");
    expect(svg.getAttribute("aria-hidden")).toBe("true");
    expect(panel.element.querySelector(".alert-head h2")!.textContent).toContain("Unfixed for");
  } finally {
    vi.useRealTimers();
  }
});
