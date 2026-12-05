// @vitest-environment happy-dom
import { afterEach, expect, it, vi } from "vitest";
import { renderLanding } from "./landing";

afterEach(() => vi.unstubAllGlobals());

it("puts the chosen store-floor noise level into the Play links", async () => {
  const calls = [{ id: "demo-en", title: "Demo", lang: "en", customer_id: "CUS-001", kind: "demo" }];
  vi.stubGlobal("fetch", vi.fn().mockResolvedValue({ ok: true, json: async () => calls }));
  const root = document.createElement("div");
  renderLanding({ root, params: {}, query: new URLSearchParams("step=watch") });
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

it("opens on a choice of two doors and a quick demo link", () => {
  const root = document.createElement("div");
  renderLanding({ root, params: {}, query: new URLSearchParams() });
  const doors = [...root.querySelectorAll<HTMLAnchorElement>(".door")].map((a) => a.getAttribute("href"));
  expect(doors).toEqual(["/?step=watch", "/?step=talk"]);
  const quick = [...root.querySelectorAll<HTMLAnchorElement>(".quick a")].map((a) => a.getAttribute("href")!);
  expect(quick[0]).toContain("script=demo-en");
});

it("walks the talk path: topic, then a go card with the start link", () => {
  const root = document.createElement("div");
  renderLanding({ root, params: {}, query: new URLSearchParams("step=talk") });
  root.querySelector<HTMLButtonElement>(".start-panel .btn.primary")!.click();
  const go = root.querySelector<HTMLAnchorElement>(".go-card a.btn.primary")!;
  expect(go.getAttribute("href")).toContain("mode=talk");
  expect(root.querySelector(".go-blurb")!.textContent).toContain("Nova X");
});

it("shows the doors as Material cards, without the old folder-tab shapes", () => {
  const root = document.createElement("div");
  renderLanding({ root, params: {}, query: new URLSearchParams() });
  const doors = [...root.querySelectorAll<HTMLAnchorElement>(".door")];
  expect(doors).toHaveLength(2);
  for (const d of doors) {
    expect(d.classList.contains("hy-tab-l") || d.classList.contains("hy-tab-r")).toBe(false);
    expect([...d.classList].some((c) => /^hy-tone-\d$/.test(c))).toBe(true);
  }
  expect(root.querySelector(".start-hero h1 em.hy-s")!.textContent).toBe("speaks up");
});

it("explains the live flow in a Powered by Gemini section, as text with no images or logos", () => {
  const root = document.createElement("div");
  renderLanding({ root, params: {}, query: new URLSearchParams() });
  const section = root.querySelector<HTMLElement>("section#how-it-works")!;
  expect(section).not.toBeNull();
  expect(section.querySelector("h2")!.textContent).toBe("Powered by Gemini");
  const diagram = section.querySelector('[role="img"]')!;
  expect(diagram.getAttribute("aria-label")).toMatch(/Gemini Live/);
  for (const stage of ["Browser", "Gemini Live", "Spotter", "Checker", "Decide", "Note or manager alert",
    "After-call agent", "Call-analyst agent", "Agent Engine", "Gemini Enterprise"]) {
    expect(diagram.textContent, stage).toContain(stage);
  }
  expect(section.querySelectorAll(".pg-captions li")).toHaveLength(3);
  expect(section.querySelector("img, image, use")).toBeNull();
  expect(section.textContent).not.toMatch(/gemini-\d|flash/i); // model ids stay in settings
});

it("keeps the section to the start page", () => {
  const root = document.createElement("div");
  vi.stubGlobal("fetch", vi.fn().mockResolvedValue({ ok: true, json: async () => [] }));
  renderLanding({ root, params: {}, query: new URLSearchParams("step=watch") });
  expect(root.querySelector("#how-it-works")).toBeNull();
});
