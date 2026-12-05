// @vitest-environment happy-dom
import { afterEach, expect, it, vi } from "vitest";
import { metricRows, renderResults, stageShares, type LevelResult, type Results } from "./results";

afterEach(() => vi.unstubAllGlobals());

const level = (over: Partial<LevelResult> = {}): LevelResult => ({
  calls: 12, mistakes_planted: 20, mistakes_found: 18, right_result: 17, false_alarms_per_call: 0.25,
  latency_p50_ms: 2600, latency_p90_ms: 4100, stage_ms: { turn: 700, spot: 300, check: 1200, push: 100 },
  fixes_expected: 5, fixes_noticed: 4, cost_per_min_inr: 3.52, ...over,
});
const results: Results = {
  note: "Measured on 12 scripted calls, 4 Dec 2026",
  levels: { off: level(), busy: level({ mistakes_found: 16, false_alarms_per_call: 0.5 }) },
};

it("lays out one column per noise level and a dash for a level that was not run", () => {
  const rows = metricRows(results);
  expect(rows[0]).toEqual({ label: "Calls run", cells: ["12", "12", "–"] });
  expect(rows[1].cells).toEqual(["18 / 20", "16 / 20", "–"]);
  expect(rows.find((r) => r.label === "False alarms per call")!.cells).toEqual(["0.25", "0.5", "–"]);
  expect(rows.find((r) => r.label.startsWith("Latency, typical"))!.cells[0]).toBe("2.6 s");
  expect(rows.at(-1)!.cells[0]).toBe("₹3.52");
});

it("splits the stage bar by share of the total", () => {
  const shares = stageShares(level());
  expect(shares.map((s) => s.key)).toEqual(["turn", "spot", "check", "push"]);
  expect(shares.reduce((sum, s) => sum + s.pct, 0)).toBeCloseTo(100);
  expect(shares[2].pct).toBeCloseTo(52.17, 1);
  expect(stageShares(level({ stage_ms: { turn: null, spot: null, check: null, push: null } })).every((s) => s.pct === 0)).toBe(true);
});

it("shows the table, the stage bars, the honest note and the architecture", async () => {
  vi.stubGlobal("fetch", vi.fn().mockResolvedValue({ ok: true, status: 200, json: async () => results }));
  const root = document.createElement("div");
  renderResults({ root, params: {}, query: new URLSearchParams() });
  await vi.waitFor(() => expect(root.querySelector(".results-table")).not.toBeNull());
  expect(root.querySelectorAll(".stage-bar")).toHaveLength(2);
  expect(root.textContent).toContain("Measured on 12 scripted calls, 4 Dec 2026");
  expect(root.querySelector("svg.architecture")?.textContent).toContain("Cloud Run");
  expect(root.textContent).toContain("Target architecture");
  expect(root.textContent).toContain("whole clip including its silences");
  expect(root.textContent).toContain("yellow by design");
});

it("says plainly when nothing has been measured", async () => {
  vi.stubGlobal("fetch", vi.fn().mockResolvedValue({ ok: false, status: 404 }));
  const root = document.createElement("div");
  renderResults({ root, params: {}, query: new URLSearchParams() });
  await vi.waitFor(() => expect(root.textContent).toContain("have not been measured yet"));
  expect(root.querySelector(".results-table")).toBeNull();
});

it("shows a warning when the levels ran different numbers of calls", async () => {
  const uneven = { ...results, warnings: ["Levels ran different numbers of calls (off: 12, busy: 10)."], levels: { off: level(), busy: level({ calls: 10 }) } };
  vi.stubGlobal("fetch", vi.fn().mockResolvedValue({ ok: true, status: 200, json: async () => uneven }));
  const root = document.createElement("div");
  renderResults({ root, params: {}, query: new URLSearchParams() });
  await vi.waitFor(() => expect(root.querySelector("[role=alert]")).not.toBeNull());
  expect(root.querySelector("[role=alert]")!.textContent).toContain("different numbers of calls");
});

it("colours the architecture diagram from theme tokens so it follows dark mode", async () => {
  vi.stubGlobal("fetch", vi.fn().mockResolvedValue({ ok: true, status: 200, json: async () => results }));
  const root = document.createElement("div");
  renderResults({ root, params: {}, query: new URLSearchParams() });
  await vi.waitFor(() => expect(root.querySelector("svg.architecture style")).not.toBeNull());
  const css = root.querySelector("svg.architecture style")!.textContent!;
  expect(css).toMatch(/\.arch-box\.accent\{fill:var\(--hy-blue-tint,#E8F0FE\);stroke:var\(--hy-blue-text,#1967D2\)/);
  expect(css).toMatch(/\.arch-box\.ge\{fill:var\(--hy-green-tint,#E6F4EA\);stroke:var\(--hy-green-text,#137333\)/);
  expect(css).toContain("var(--hy-ink,#202124)");
  expect(css).toContain("var(--hy-muted,#5F6368)");
  expect(css).not.toMatch(/#fff\b|#1c2430|#5b6676|#9aa5b5/i);
  const head = root.querySelector("svg.architecture marker path")!;
  expect(head.getAttribute("fill")).toBeNull();
  expect(head.getAttribute("style")).toContain("var(--hy-muted");
});
