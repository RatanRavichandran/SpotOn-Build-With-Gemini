import { el, type View } from "../dom";
import type { RouteContext } from "../router";

export interface LevelResult {
  calls: number;
  mistakes_planted: number;
  mistakes_found: number;
  right_result: number;
  false_alarms_per_call: number;
  latency_p50_ms: number | null;
  latency_p90_ms: number | null;
  stage_ms: Record<StageName, number | null>;
  fixes_expected: number;
  fixes_noticed: number;
  cost_per_min_inr: number;
}
export interface Results {
  note: string;
  warnings?: string[];
  cost_basis?: string;
  levels: Partial<Record<LevelKey, LevelResult>>;
}
export type LevelKey = "off" | "busy" | "very_busy";
export type StageName = "turn" | "spot" | "check" | "push";

export const LEVELS: Array<{ key: LevelKey; label: string }> = [
  { key: "off", label: "Clean" },
  { key: "busy", label: "Busy (20 dB)" },
  { key: "very_busy", label: "Very busy (10 dB)" },
];
export const STAGES: Array<{ key: StageName; label: string }> = [
  { key: "turn", label: "Turn close" },
  { key: "spot", label: "Spot" },
  { key: "check", label: "Check" },
  { key: "push", label: "Push" },
];

const seconds = (ms: number | null) => (ms === null || ms === undefined ? "–" : `${(ms / 1000).toFixed(1)} s`);
const ratio = (n: number, d: number) => (d ? `${n} / ${d}` : "–");

/** One row per measure, one cell per level (a dash where a level was not run). */
export function metricRows(results: Results): Array<{ label: string; cells: string[] }> {
  const rows: Array<[string, (l: LevelResult) => string]> = [
    ["Calls run", (l) => String(l.calls)],
    ["Mistakes found (red or yellow note)", (l) => ratio(l.mistakes_found, l.mistakes_planted)],
    ["Right result", (l) => ratio(l.right_result, l.mistakes_planted)],
    ["False alarms per call", (l) => String(l.false_alarms_per_call)],
    ["Latency, typical (p50)", (l) => seconds(l.latency_p50_ms)],
    ["Latency, slowest 10% (p90)", (l) => seconds(l.latency_p90_ms)],
    ["Fixes noticed", (l) => ratio(l.fixes_noticed, l.fixes_expected)],
    ["Cost per minute (estimate)", (l) => `₹${l.cost_per_min_inr.toFixed(2)}`],
  ];
  return rows.map(([label, fmt]) => ({
    label, cells: LEVELS.map(({ key }) => (results.levels[key] ? fmt(results.levels[key]!) : "–")),
  }));
}

/** Stage shares of the total, for the bar. Missing stages count as zero. */
export function stageShares(level: LevelResult): Array<{ key: StageName; label: string; ms: number; pct: number }> {
  const total = STAGES.reduce((sum, s) => sum + (level.stage_ms[s.key] ?? 0), 0);
  return STAGES.map(({ key, label }) => {
    const ms = level.stage_ms[key] ?? 0;
    return { key, label, ms, pct: total ? (ms / total) * 100 : 0 };
  });
}

function table(results: Results): HTMLElement {
  const head = el("tr", {}, el("th", { scope: "col" }, "Measure"),
    ...LEVELS.map((l) => el("th", { scope: "col" }, l.label)));
  const body = metricRows(results).map((r) =>
    el("tr", {}, el("th", { scope: "row" }, r.label), ...r.cells.map((c) => el("td", {}, c))));
  return el("table", { class: "results-table" }, el("thead", {}, head), el("tbody", {}, ...body));
}

function stageBars(results: Results): HTMLElement {
  const wrap = el("div", { class: "stage-bars" });
  for (const { key, label } of LEVELS) {
    const level = results.levels[key];
    if (!level) continue;
    const bar = el("div", { class: "stage-bar", role: "img",
      "aria-label": `${label}: ${stageShares(level).map((s) => `${s.label} ${seconds(s.ms)}`).join(", ")}` });
    for (const s of stageShares(level)) {
      if (s.pct > 0) bar.append(el("span", { class: `stage ${s.key}`, style: `width:${s.pct.toFixed(1)}%`, title: `${s.label}: ${seconds(s.ms)}` }));
    }
    wrap.append(el("div", { class: "stage-row" }, el("span", { class: "stage-label" }, label), bar));
  }
  wrap.append(el("p", { class: "stage-legend small muted" },
    ...STAGES.flatMap((s) => [el("span", { class: `swatch ${s.key}` }), `${s.label}  `])));
  return wrap;
}

const SVG = "http://www.w3.org/2000/svg";
const svg = (tag: string, attrs: Record<string, string>, text?: string) => {
  const n = document.createElementNS(SVG, tag);
  for (const [k, v] of Object.entries(attrs)) n.setAttribute(k, v);
  if (text) n.textContent = text;
  return n;
};

/** The architecture of the design (section 7.1) as an SVG. */
export function architectureDiagram(): SVGElement {
  const root = svg("svg", { viewBox: "0 0 760 400", role: "img", class: "architecture",
    "aria-label": "Architecture: browser on Vercel, back end on Cloud Run, Gemini Live, Firestore, Vertex AI Search, BigQuery, Agent Engine agents and Gemini Enterprise" });
  const box = (x: number, y: number, w: number, h: number, title: string, lines: string[], tone = "") => {
    root.append(svg("rect", { x: String(x), y: String(y), width: String(w), height: String(h), rx: "8", class: `arch-box ${tone}` }));
    root.append(svg("text", { x: String(x + 10), y: String(y + 20), class: "arch-title" }, title));
    lines.forEach((l, i) => root.append(svg("text", { x: String(x + 10), y: String(y + 38 + i * 15), class: "arch-line" }, l)));
  };
  const arrow = (x1: number, y1: number, x2: number, y2: number, label = "") => {
    root.append(svg("line", { x1: String(x1), y1: String(y1), x2: String(x2), y2: String(y2), class: "arch-arrow" }));
    if (label) root.append(svg("text", { x: String((x1 + x2) / 2 + 4), y: String((y1 + y2) / 2 - 4), class: "arch-label" }, label));
  };
  root.append(svg("defs", {}), svg("style", {}, ".arch-box{fill:var(--hy-bg,#FFFFFF);stroke:var(--hy-outline,#747775);stroke-width:1.2}.arch-box.accent{fill:var(--hy-blue-tint,#E8F0FE);stroke:var(--hy-blue-text,#1967D2)}.arch-box.ge{fill:var(--hy-green-tint,#E6F4EA);stroke:var(--hy-green-text,#137333)}" +
    ".arch-title{font:500 13px var(--md-font-display,system-ui),sans-serif;fill:var(--hy-ink,#202124)}.arch-line{font:12px var(--md-font-body,system-ui),sans-serif;fill:var(--hy-muted,#5F6368)}.arch-label{font:11px var(--md-font-body,system-ui),sans-serif;fill:var(--hy-muted,#5F6368)}.arch-arrow{stroke:var(--hy-muted,#5F6368);stroke-width:1.4;marker-end:url(#arrowhead)}"));
  const defs = root.querySelector("defs")!;
  const marker = svg("marker", { id: "arrowhead", markerWidth: "8", markerHeight: "8", refX: "7", refY: "4", orient: "auto" });
  marker.append(svg("path", { d: "M0,0 L8,4 L0,8 z", style: "fill:var(--hy-muted,#5F6368)" }));
  defs.append(marker);

  box(10, 150, 170, 100, "Browser (Vercel)", ["Replay or Talk as the rep", "Rep screen, manager panel", "Results, Ask about the project"], "accent");
  box(250, 20, 250, 215, "Cloud Run (FastAPI, Mumbai)", ["Turn grouper (700 ms silence)", "Spotter (flash-lite, JSON)", "Checker (ADK agent, 6 tools + search)", "Decide (plain code, 20 s timers)", "Ask mode (private audio to the rep)", "Logger"], "accent");
  box(250, 270, 250, 110, "Agent Engine", ["after_call agent: summary + drafts", "call_analyst agent: BigQuery (read-only)"]);
  box(570, 20, 180, 60, "Gemini Live", ["2 sessions: rep, customer"]);
  box(570, 100, 180, 60, "Firestore", ["store data, calls, CRM actions"]);
  box(570, 180, 180, 60, "Vertex AI Search", ["spec sheets and policy PDF"]);
  box(570, 260, 180, 60, "BigQuery", ["one row per statement"]);
  box(570, 335, 180, 50, "Gemini Enterprise", ["call analyst registered"], "ge");
  arrow(180, 200, 250, 150, "audio + events (WebSocket)");
  arrow(500, 50, 570, 50);
  arrow(500, 130, 570, 130);
  arrow(500, 200, 570, 210);
  arrow(500, 225, 570, 285, "log");
  arrow(375, 235, 375, 270, "at hang-up");
  arrow(500, 340, 570, 305);
  arrow(500, 350, 570, 360);
  return root as SVGElement;
}

export async function loadResults(): Promise<Results | null> {
  const res = await fetch("/results.json");
  if (res.status === 404) return null;
  if (!res.ok) throw new Error(`results.json: ${res.status}`);
  return res.json();
}

export function renderResults({ root }: RouteContext): View {
  const body = el("div", { class: "results-body", "aria-live": "polite" }, el("p", { class: "muted" }, "Loading results…"));
  root.append(
    el("main", { class: "page" },
      el("h1", {}, "Results"),
      el("p", { class: "muted" }, "Each scripted call is replayed through the same WebSocket the browser uses, clean and with store-floor noise (shoppers talking, announcements, music) mixed into both sides."),
      body,
      el("section", { class: "card" }, el("h2", {}, "How it fits together"), architectureDiagram(),
        el("p", { class: "small muted" }, "Target architecture: the design this build is deployed to. It is not shown as verified until the deployment has been checked.")),
      el("p", {}, el("a", { href: "/", "data-link": true }, "Back to the start"))),
  );
  let gone = false;
  loadResults().then(
    (results) => {
      if (gone) return;
      if (!results || !Object.keys(results.levels).length) {
        body.replaceChildren(el("p", { class: "notice" }, "The test calls have not been measured yet. Numbers appear here after the harness has run."));
        return;
      }
      body.replaceChildren(
        ...(results.warnings ?? []).map((w) => el("p", { class: "notice", role: "alert" }, w)),
        el("section", { class: "card" }, table(results),
          el("p", { class: "small muted" }, "A mistake counts as found when a red or yellow note lands on it: a wrong fact about the customer is yellow by design. 'Right result' is stricter and needs the planted verdict."),
          el("p", { class: "small muted" }, "The 20 dB and 10 dB levels are measured against the RMS of the whole clip including its silences, so the signal-to-noise ratio over speech alone is lower.")),
        el("section", { class: "card" }, el("h2", {}, "Where the time goes"),
          el("p", { class: "muted small" }, "From the end of the sentence to the note on screen, averaged over all notes."), stageBars(results)),
        el("p", { class: "small" }, results.note + "."),
        ...(results.cost_basis ? [el("p", { class: "small muted" }, results.cost_basis)] : []),
      );
    },
    () => { if (!gone) body.replaceChildren(el("p", { class: "notice" }, "Could not load the results.")); },
  );
  return { dispose: () => void (gone = true) };
}
