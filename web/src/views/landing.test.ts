// @vitest-environment happy-dom
import { afterEach, expect, it, vi } from "vitest";
import { renderLanding } from "./landing";

afterEach(() => vi.unstubAllGlobals());

it("puts the chosen store-floor noise level into the Play links", async () => {
  const calls = [{ id: "demo-en", title: "Demo", lang: "en", customer_id: "CUS-001", kind: "demo" }];
  vi.stubGlobal("fetch", vi.fn().mockResolvedValue({ ok: true, json: async () => calls }));
  const root = document.createElement("div");
  renderLanding({ root, params: {}, query: new URLSearchParams() });
  await vi.waitFor(() => expect(root.querySelector(".call-list a")).not.toBeNull());
  const noise = (link: Element | null) => new URL(link!.getAttribute("href")!, "http://x").searchParams.get("noise");
  expect(noise(root.querySelector(".call-list a"))).toBe("off");

  const buttons = [...root.querySelectorAll<HTMLButtonElement>('[aria-label="Store-floor noise"] button')];
  expect(buttons.map((b) => b.disabled)).toEqual([false, false, false]);
  buttons[2].click();
  expect(noise(root.querySelector(".call-list a"))).toBe("very_busy");
  expect(buttons.map((b) => b.classList.contains("on"))).toEqual([false, false, true]);
  expect(buttons.map((b) => b.getAttribute("aria-pressed"))).toEqual(["false", "false", "true"]);
  buttons[1].click();
  expect(noise(root.querySelector(".call-list a"))).toBe("busy");
});
