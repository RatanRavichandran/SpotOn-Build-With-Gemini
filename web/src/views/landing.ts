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
export function talkCard(): HTMLElement {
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
    start.setAttribute("aria-disabled", String(busy));
    tabs.classList.toggle("hidden", choice.kind !== "store");
    forget.classList.toggle("hidden", choice.kind !== "upload");
    detail.replaceChildren(...(choice.kind === "store" ? []
      : [preview(choice.doc, choice.kind === "sample" ? samplePdfUrl(choice.doc.kb_id) : uploadUrl)]));
  }
  start.addEventListener("click", (e) => { if (busy) e.preventDefault(); });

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
    listSamples().then((s) => drawSamples(Array.isArray(s) ? s : []), () => drawSamples([]));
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
  return el("section", { class: "card big wide" },
    el("h2", {}, "Talk as the rep"),
    el("p", { class: "muted" }, byod
      ? "Use your microphone and say the lines yourself, and Spot On checks what you say. Ask mode works here too. Choose what the call is about: the Nova X store, or a document. For a document, an AI customer phones in and asks questions drawn from it."
      : "Use your microphone and say the lines yourself. Ask mode works here too."),
    byod ? el("div", { class: "field" }, el("span", { class: "label" }, "What is the call about?"), options) : null,
    byod ? el("div", { class: "field" }, el("span", { class: "label" }, "Or upload your own PDF"), file,
      el("span", { class: "muted small" }, "One PDF, up to 10 MB and 60 pages, English. It is read by Google models, kept for up to 24 hours, never shown to anyone else, and you can delete it any time. Do not upload confidential or personal data. Five uploads per visitor per day.")) : null,
    status, tabs, detail, el("div", { class: "kb-actions" }, start, forget));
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

export function renderLanding({ root }: RouteContext): void {
  captureJudgeToken(); // a judge link lifts the call limit; the token is kept for this tab and hidden
  let replayLang: Lang = "en";
  let replayNoise: NoiseLevel = "off";
  let calls: CallInfo[] = [];

  const list = el("ul", { class: "call-list" });
  const drawList = () => {
    const shown = calls.filter((c) => c.lang === replayLang);
    list.replaceChildren(
      ...(shown.length
        ? shown.map((c) =>
            el("li", {},
              el("span", {}, c.title),
              el("a", {
                class: "btn primary",
                href: callUrl({ mode: "replay", script: c.id, customer: c.customer_id, lang: c.lang, noise: replayNoise }),
                "data-link": true,
              }, "Play")))
        : [el("li", { class: "muted" }, "No scripted calls in this language yet.")]),
    );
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

  const mic = micSupport(navigator);
  const live = mic.ok ? liveCaptureSupport(navigator.userAgent, navigator) : mic;
  const liveLink = live.ok
    ? el("a", { class: "small", href: callUrl({ mode: "live", customer: "CUS-001", lang: "en", noise: "off" }), "data-link": true }, "Live call (Chrome, tab audio)")
    : el("span", { class: "small muted", title: live.message }, "Live call needs desktop Chrome (not available in this browser)");

  root.append(
    el("main", { class: "page" },
      el("header", { class: "hero" },
        el("h1", {}, "Spot On"),
        el("p", { class: "pitch" }, "A silent second pair of ears for retail calls: it checks what the rep says against store data and nudges them while the customer is still on the line.")),
      el("div", { class: "cards" },
        el("section", { class: "card big" },
          el("h2", {}, "Replay a scripted call"),
          el("p", { class: "muted" }, "Hear a pre-recorded call while Spot On checks it live."),
          langTabs((l) => { replayLang = l; drawList(); }, replayLang),
          list,
          el("div", { class: "field" },
            el("span", { class: "label" }, "Store-floor noise"),
            noise,
            el("span", { class: "muted small" }, "Mixes shop chatter, announcements and music into both sides of the call, so you can hear the notes still land.")),
          el("p", { class: "muted small" }, "The calls are scripted and voiced with Gemini text-to-speech.")),
        talkCard()),
      el("nav", { class: "links" },
        el("a", { href: "/ask", "data-link": true }, "Ask about all calls"),
        el("a", { href: "/results", "data-link": true }, "Results"),
        liveLink)),
  );

  loadCalls().then(
    (c) => { calls = c; drawList(); },
    () => list.replaceChildren(el("li", { class: "muted" }, "Could not load the list of calls.")),
  );
}
