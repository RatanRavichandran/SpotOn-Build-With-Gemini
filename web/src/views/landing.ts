import { captureJudgeToken } from "../judge";
import { el } from "../dom";
import type { RouteContext } from "../router";
import { liveCaptureSupport, micSupport } from "../audio/capture";
import type { CallInfo, Lang, NoiseLevel } from "../types";
import {
  byodEnabled, forgetUpload, listSamples, pdfProblem, rememberUpload, samplePdfUrl, storedUpload, uploadPdf,
  type KbSample, type KbSummary, type KbUpload,
} from "../kb";
import { qaDrawer } from "./kb-qa";
import { statusIcon } from "./status-icon";

type Choice = { kind: "store" } | { kind: "sample"; doc: KbSample } | { kind: "upload"; doc: KbUpload };

/** The PDF itself, so a visitor can read it. `url` is a shared sample's file or this tab's own upload. */
function viewer(url: string | null): HTMLElement | null {
  if (!url) return el("p", { class: "muted small" }, "The preview is not available after the page was reloaded. Choose the file again to read it here.");
  return el("div", { class: "kb-viewer" },
    el("iframe", { src: url, title: "The document", class: "kb-frame" }),
    el("a", { href: url, target: "_blank", rel: "noopener", class: "small" }, "Open the PDF in a new tab"));
}

function preview(doc: KbSummary, url: string | null): HTMLElement {
  return el("div", { class: "kb-preview", "aria-live": "polite" },
    el("div", { class: "kb-title" },
      el("div", {}, el("strong", {}, doc.title),
        el("div", { class: "muted small" }, `${doc.pages} page${doc.pages === 1 ? "" : "s"}${doc.business ? ` · ${doc.business}` : ""}`)),
      doc.qa?.length ? qaDrawer(doc.qa) : null),
    viewer(url),
    !doc.qa?.length && doc.sample_questions.length
      ? el("div", { class: "small" }, "The customer may ask, for example:",
          el("ul", {}, ...doc.sample_questions.map((q) => el("li", {}, q))))
      : null);
}

/**
 * "Talk as the rep": say the rep's lines into your microphone. The call is about the Nova X store
 * (a scripted customer, English or Hinglish) or, when documents are enabled, about a sample or your own PDF
 * (an AI customer who asks questions drawn from it).
 */
export interface TalkState { href: string; blurb: string; busy: boolean }
export function talkCard(opts: { onContinue?: () => void } = {}): HTMLElement & { current(): TalkState } {
  const wizard = !!opts.onContinue;
  const byod = byodEnabled();
  let lang: Lang = "en";
  let choice: Choice = { kind: "store" };
  let busy = false;
  let uploadUrl: string | null = null; // an object URL for this tab's own file; it never leaves the browser
  const setUploadUrl = (f: File | null) => {
    if (uploadUrl) URL.revokeObjectURL(uploadUrl);
    uploadUrl = f ? URL.createObjectURL(f) : null;
  };

  const start = el("a", { class: "btn primary", href: "#", "data-link": true }, "Start talking");
  const detail = el("div", { class: "kb-detail" });
  const status = el("p", { class: "small muted", role: "status" });
  const forget = el("button", { type: "button", class: "btn small hidden" }, "Forget this document");
  const options = el("div", { class: "kb-samples", role: "radiogroup", "aria-label": "What the call is about" });
  const file = el("input", { type: "file", accept: "application/pdf,.pdf", "aria-label": "Upload a PDF" });
  const tabs = langTabs((l) => { lang = l; refresh(); }, lang);

  const hrefFor = (c: Choice): string => c.kind === "store"
    ? callUrl({ mode: "talk", script: lang === "en" ? "talk-en" : "talk-hi", customer: "CUS-001", lang, noise: "off" })
    : c.kind === "upload" ? callUrl({ mode: "kb", doc: "upload", lang: "en" })
      : callUrl({ mode: "kb", doc: c.doc.kb_id, t: c.doc.title, lang: "en" });

  function refresh(): void {
    start.setAttribute("href", busy ? "#" : hrefFor(choice));
    start.classList.toggle("disabled", busy);
    cont.toggleAttribute("disabled", busy);
    start.setAttribute("aria-disabled", String(busy));
    tabs.classList.toggle("hidden", choice.kind !== "store");
    forget.classList.toggle("hidden", choice.kind !== "upload");
    detail.replaceChildren(...(choice.kind === "store" ? []
      : [preview(choice.doc, choice.kind === "sample" ? samplePdfUrl(choice.doc.kb_id) : uploadUrl)]));
  }
  start.addEventListener("click", (e) => { if (busy) e.preventDefault(); });
  const cont = el("button", { type: "button", class: "btn primary" }, "Continue");
  cont.addEventListener("click", () => { if (!busy) opts.onContinue?.(); });
  const current = (): TalkState => ({
    href: hrefFor(choice), busy,
    blurb: choice.kind === "store"
      ? "A scripted customer calls about the Nova X 5G. Say the lines shown on screen, or anything you like."
      : `An AI customer will ask about “${choice.doc.title}”. Answer as the rep; Spot On flags anything the document contradicts.`,
  });

  const radioRow = (label: Array<Node | string>, value: string, onPick: () => void, checked = false) => {
    const radio = el("input", { type: "radio", name: "talk-topic", value });
    radio.checked = checked;
    radio.addEventListener("change", () => { if (radio.checked) onPick(); });
    return el("label", { class: "kb-sample" }, radio, el("span", {}, ...label));
  };
  const storeRow = radioRow(["Nova X store", el("span", { class: "muted small" }, " · a scripted customer (English or Hinglish)")],
    "store", () => { file.value = ""; choice = { kind: "store" }; refresh(); }, true);
  const sampleRows = el("div", { class: "kb-samples" });
  const uploadRow = el("div", { class: "kb-samples" });

  const drawSamples = (samples: KbSample[]) => {
    sampleRows.replaceChildren(...samples.map((s) => radioRow(
      [s.title, el("span", { class: "muted small" }, ` · ${s.pages} pages · AI customer`)], s.kb_id,
      () => { file.value = ""; setUploadUrl(null); choice = { kind: "sample", doc: s }; refresh(); })));
  };
  const showUpload = (doc: KbUpload | null) => {
    uploadRow.replaceChildren(...(doc ? [radioRow(
      [`Your upload: ${doc.title}`, el("span", { class: "muted small" }, ` · ${doc.pages} pages · AI customer`)], "upload",
      () => { choice = { kind: "upload", doc }; refresh(); }, true)] : []));
  };
  const select = (value: string) => options.querySelectorAll<HTMLInputElement>("input[type=radio]").forEach((r) => (r.checked = r.value === value));

  if (byod) {
    const noSamples = () => {
      drawSamples([]);
      if (!status.textContent) status.textContent = "The sample documents could not be loaded from the server. You can still use the Nova X store or upload your own PDF.";
    };
    listSamples().then((s) => (Array.isArray(s) && s.length ? drawSamples(s) : noSamples()), noSamples);
    const existing = storedUpload();
    if (existing) {
      showUpload(existing);
      choice = { kind: "upload", doc: existing };
      select("upload");
      status.textContent = "Your uploaded document from this tab is ready.";
    }
  }

  file.addEventListener("change", () => {
    const f = file.files?.[0];
    if (!f) return;
    const problem = pdfProblem(f);
    if (problem) { status.textContent = problem; file.value = ""; return; }
    select("");
    showUpload(null);
    setUploadUrl(f);
    busy = true;
    refresh();
    status.textContent = "Uploading and reading the document… this takes up to a minute.";
    file.disabled = true;
    uploadPdf(f).then(
      (doc) => {
        rememberUpload(doc);
        busy = false;
        showUpload(doc);
        choice = { kind: "upload", doc };
        refresh();
        status.textContent = "Done. Check that this is what you expected, then start the call.";
      },
      (e: unknown) => {
        file.value = "";
        busy = false;
        choice = { kind: "store" };
        select("store");
        refresh();
        status.textContent = e instanceof Error ? e.message : "The upload failed.";
      },
    ).finally(() => { file.disabled = false; });
  });
  forget.addEventListener("click", () => {
    const doc = storedUpload();
    rememberUpload(null);
    setUploadUrl(null);
    file.value = "";
    showUpload(null);
    choice = { kind: "store" };
    select("store");
    refresh();
    status.textContent = "Deleting the document…";
    (doc ? forgetUpload(doc.kb_id) : Promise.resolve()).then(
      () => { status.textContent = "The document was deleted."; },
      () => { status.textContent = "Could not reach the server. The document is deleted automatically within 24 hours."; });
  });

  options.append(storeRow, sampleRows, uploadRow);
  refresh();
  const section = el("section", { class: wizard ? "start-panel" : "card big wide" },
    wizard ? null : el("h2", {}, "Talk as the rep"),
    wizard ? null : el("p", { class: "muted" }, byod
      ? "Use your microphone and say the lines yourself, and Spot On checks what you say. Ask mode works here too. Choose what the call is about: the Nova X store, or a document. For a document, an AI customer phones in and asks questions drawn from it."
      : "Use your microphone and say the lines yourself. Ask mode works here too."),
    byod ? el("div", { class: "field" }, el("span", { class: "label" }, "What is the call about?"), options) : null,
    byod ? el("div", { class: "field" }, el("span", { class: "label" }, "Or upload your own PDF"), file,
      el("span", { class: "muted small" }, "One PDF, up to 10 MB and 60 pages, English. It is read by Google models, kept for up to 24 hours, never shown to anyone else, and you can delete it any time. Do not upload confidential or personal data. Five uploads per visitor per day.")) : null,
    status, tabs, detail, el("div", { class: "kb-actions" }, wizard ? cont : start, forget));
  return Object.assign(section, { current });
}

function langTabs(onPick: (l: Lang) => void, initial: Lang): HTMLElement {
  const wrap = el("div", { class: "seg", role: "group" });
  for (const l of LANGS) {
    const b = el("button", { type: "button", class: l.value === initial ? "on" : "" }, l.label);
    b.addEventListener("click", () => {
      wrap.querySelectorAll("button").forEach((x) => x.classList.toggle("on", x === b));
      onPick(l.value);
    });
    wrap.append(b);
  }
  return wrap;
}

const LANGS: Array<{ value: Lang; label: string }> = [
  { value: "en", label: "English" },
  { value: "hi-en", label: "Hinglish" },
];
const NOISE: Array<{ value: NoiseLevel; label: string }> = [
  { value: "off", label: "Off" },
  { value: "busy", label: "Busy" },
  { value: "very_busy", label: "Very busy" },
];

export function callUrl(params: Record<string, string>): string {
  return `/call?${new URLSearchParams(params)}`;
}

export async function loadCalls(): Promise<CallInfo[]> {
  const res = await fetch("/calls/index.json");
  if (!res.ok) throw new Error(`calls/index.json: ${res.status}`);
  return res.json();
}

const ICON: Record<string, string> = { spark: "hy-s-spark", orb: "hy-s-orb", shield: "hy-s-shield" };
/** A Hearthly gradient plate with one lit icon from the shared sprite. */
export function artPlate(tone: string, icon: keyof typeof ICON, label: string): HTMLElement {
  const wrap = el("div", { class: `hy-art hy-g-${tone} start-art`, role: "img", "aria-label": label });
  wrap.innerHTML = `<svg class="hy-ico" viewBox="0 0 200 200" aria-hidden="true"><use href="#${ICON[icon]}"/></svg>`;
  return wrap;
}

const arrow = () => {
  const s = document.createElement("span");
  s.innerHTML = '<svg class="hy-btn__arr" viewBox="0 0 12 12" fill="none" stroke="currentColor" stroke-width="1.6" aria-hidden="true"><path d="M3 9 9 3M4 3h5v5"/></svg>';
  return s.firstElementChild!;
};

type Step = "choose" | "watch" | "talk";

/** The start page: three short steps, one question at a time. `?step=watch|talk` is the second step. */
export function renderLanding({ root, query }: RouteContext): void {
  captureJudgeToken(); // a judge link lifts the call limit; the token is kept for this tab and hidden
  const step: Step = query.get("step") === "watch" ? "watch" : query.get("step") === "talk" ? "talk" : "choose";
  let replayLang: Lang = "en";
  let replayNoise: NoiseLevel = "off";
  let calls: CallInfo[] = [];

  const stage = el("div", { class: "start-stage" });
  const stepper = (labels: string[], at: number) =>
    el("ol", { class: "stepper", "aria-label": "Progress" },
      ...labels.map((l, i) => el("li", { class: i === at ? "on" : i < at ? "done" : "", ...(i === at ? { "aria-current": "step" } : {}) },
        el("b", {}, String(i + 1)), l)));
  const back = (href: string, label = "Back") => el("a", { class: "hy-link back", href, "data-link": true }, `← ${label}`);

  const mic = micSupport(navigator);
  const live = mic.ok ? liveCaptureSupport(navigator.userAgent, navigator) : mic;
  const liveLink = live.ok
    ? el("a", { class: "hy-link small", href: callUrl({ mode: "live", customer: "CUS-001", lang: "en", noise: "off" }), "data-link": true }, "Use a live meeting instead (desktop Chrome, tab audio)")
    : el("span", { class: "small muted", title: live.message }, "Live meeting capture needs desktop Chrome.");

  function chooseStep(): void {
    const door = (href: string, tone: string, icon: keyof typeof ICON, title: string, em: string, text: string, cta: string) =>
      el("a", { class: `door hy-tone-${tone}`, href, "data-link": true },
        artPlate(icon === "spark" ? "sky" : "amber", icon, title),
        el("h2", { class: "door-title" }, title + " ", el("em", { class: "hy-s" }, em)),
        el("p", { class: "muted" }, text),
        el("span", { class: "hy-btn" }, cta, arrow()));
    stage.replaceChildren(
      stepper(["Choose", "Set up", "Go"], 0),
      el("h2", { class: "step-title" }, "How do you want to ", el("em", { class: "hy-s" }, "see it?")),
      el("div", { class: "doors" },
        door("/?step=talk", "2", "orb", "Be the", "rep yourself", "Speak into your microphone. Use the Nova X store or a PDF, and see if Spot On catches a mistake.", "Talk"),
        door("/?step=watch", "4", "spark", "Watch a", "recorded call", "Hands-free. Notes appear on their own within seconds, English or Hinglish, with optional store noise.", "Watch")),
      el("p", { class: "quick" }, "In a hurry? ",
        el("a", { class: "hy-link", href: callUrl({ mode: "replay", script: "demo-en", customer: "CUS-001", lang: "en", noise: "off" }), "data-link": true }, "Start the quick demo"), " (one recorded call, no setup)."));
  }

  function watchStep(): void {
    const list = el("ul", { class: "call-list" });
    const drawList = () => {
      const shown = calls.filter((c) => c.lang === replayLang);
      list.replaceChildren(...(shown.length
        ? shown.map((c) => el("li", {}, el("span", {}, c.title),
            el("a", { class: "btn primary",
              href: callUrl({ mode: "replay", script: c.id, customer: c.customer_id, lang: c.lang, noise: replayNoise }),
              "data-link": true }, "Play")))
        : [el("li", { class: "muted" }, "No scripted calls in this language yet.")]));
    };
    const noise = el("div", { class: "seg", role: "group", "aria-label": "Store-floor noise" });
    for (const n of NOISE) {
      const b = el("button", { type: "button", class: n.value === "off" ? "on" : "", "aria-pressed": n.value === "off" ? "true" : "false" }, n.label);
      b.addEventListener("click", () => {
        replayNoise = n.value;
        noise.querySelectorAll("button").forEach((x) => {
          x.classList.toggle("on", x === b);
          x.setAttribute("aria-pressed", String(x === b));
        });
        drawList();
      });
      noise.append(b);
    }
    stage.replaceChildren(
      stepper(["Choose", "Pick a call"], 1),
      el("h2", { class: "step-title" }, "Pick a ", el("em", { class: "hy-s" }, "call")),
      el("div", { class: "start-panel" },
        el("div", { class: "field" }, el("span", { class: "label" }, "Language"), langTabs((l) => { replayLang = l; drawList(); }, replayLang)),
        list,
        el("div", { class: "field" },
          el("span", { class: "label" }, "Store-floor noise"), noise,
          el("span", { class: "muted small" }, "Mixes shop chatter, announcements and music into both sides of the call, so you can hear the notes still land.")),
        el("p", { class: "muted small" }, "The calls are scripted and voiced with Gemini text-to-speech.")),
      back("/"));
    drawList();
    loadCalls().then(
      (c) => { calls = c; drawList(); },
      () => list.replaceChildren(el("li", { class: "muted" }, "Could not load the list of calls.")));
  }

  function talkStep(): void {
    const goStep = (): void => {
      const t = card.current();
      stage.replaceChildren(
        stepper(["Choose", "Topic", "Go"], 2),
        el("h2", { class: "step-title" }, "Ready ", el("em", { class: "hy-s" }, "when you are")),
        el("div", { class: "start-panel go-card" },
          el("p", { class: "go-blurb" }, t.blurb),
          el("p", { class: "notice" }, HEADPHONES_HINT),
          el("div", { class: "kb-actions" },
            el("a", { class: "btn primary big", href: t.href, "data-link": true }, "Start talking"),
            el("button", { type: "button", class: "hy-link back" }, "← Change the topic"))));
      stage.querySelector("button.back")!.addEventListener("click", topicStep);
    };
    const card = talkCard({ onContinue: goStep });
    function topicStep(): void {
      stage.replaceChildren(
        stepper(["Choose", "Topic", "Go"], 1),
        el("h2", { class: "step-title" }, "What is the call ", el("em", { class: "hy-s" }, "about?")),
        card,
        el("div", { class: "step-foot" }, back("/"), liveLink));
    }
    topicStep();
  }

  root.append(el("main", { class: "page start" },
    step !== "choose" ? null : el("header", { class: "start-hero" },
      el("p", { class: "hy-eyebrow" }, "A silent second pair of ears"),
      el("h1", { class: "hy-h2" }, "The rep misquotes. Spot On ", el("em", { class: "hy-s" }, "speaks up"), " while the customer is still on the line."),
      el("p", { class: "hy-lead" }, "It listens to both sides of a retail call, checks each claim against the store's data, and stays quiet when the rep is right."),
      el("article", { class: "note red hero-note", "aria-label": "Example note" },
        el("div", { class: "note-top" }, statusIcon("red"), el("h3", {}, "Wrong price"), el("span", { class: "latency" }, "2.9 s")),
        el("div", { class: "field-row say" }, el("span", { class: "k" }, "THE REP SAID"), el("span", { class: "v" }, "₹39,999")),
        el("div", { class: "field-row" }, el("span", { class: "k" }, "THE STORE PRICE"), el("span", { class: "v" }, "₹42,999")),
        el("div", { class: "source" }, "Source: products · Nova X 5G (an invented example)"))),
    stage,
    step === "choose" ? poweredByGemini() : null));

  if (step === "watch") watchStep();
  else if (step === "talk") talkStep();
  else chooseStep();
}

/**
 * "Powered by Gemini": the live flow as a token-coloured diagram. Built from HTML boxes (not an SVG) so it wraps and
 * stays readable at phone width. Every claim here is in the README; product names are text only, no logos.
 */
function poweredByGemini(): HTMLElement {
  const box = (name: string, note: string, cls = "") =>
    el("li", { class: `pg-box${cls ? ` ${cls}` : ""}` }, el("strong", {}, name), el("span", {}, note));
  const lane = (label: string, kind: "live" | "after", ...boxes: HTMLElement[]) =>
    el("div", { class: `pg-lane ${kind}` }, el("span", { class: "pg-lane-label" }, label), el("ol", { class: "pg-steps" }, ...boxes));
  return el("section", { id: "how-it-works", class: "powered", "aria-labelledby": "how-it-works-title" },
    el("p", { class: "hy-eyebrow" }, "How it works"),
    el("h2", { class: "step-title", id: "how-it-works-title" }, "Powered by Gemini"),
    el("div", {
      class: "pg-flow", role: "img",
      "aria-label": "During the call: the browser streams both sides to two Gemini Live sessions; a spotter, a checker and plain-code decide turn each claim into a note or a manager alert. After the call: an after-call agent and a call-analyst agent run on Agent Engine, and the call analyst is registered in Gemini Enterprise.",
    },
      lane("During the call", "live",
        box("Browser", "rep screen and manager panel"),
        box("Gemini Live", "two sessions, rep and customer", "accent"),
        box("Spotter", "finds the claims in a turn"),
        box("Checker", "looks them up in the store's data"),
        box("Decide", "plain code: quiet, yellow or red"),
        box("Note or manager alert", "on screen in seconds", "result")),
      lane("After the call", "after",
        box("After-call agent", "summary and three drafts"),
        box("Call-analyst agent", "read-only questions over all calls"),
        box("Agent Engine", "where both agents run", "accent"),
        box("Gemini Enterprise", "the call analyst is registered there", "result"))),
    el("ol", { class: "pg-captions" },
      el("li", {}, "Two Gemini Live sessions transcribe the rep and the customer as they speak."),
      el("li", {}, "A spotter picks out each claim, a checker checks it against the store's own data, and plain code decides: stay quiet, show a note, or alert a manager if a serious mistake is not fixed within 20 seconds."),
      el("li", {}, "After the call, agents on Agent Engine write the summary and drafts and answer questions about all calls; the call analyst is also registered in Gemini Enterprise.")));
}

const HEADPHONES_HINT = "Wear headphones so the customer's voice is not picked up by your microphone. Audio is not stored; the transcript is kept for the after-call summary.";
