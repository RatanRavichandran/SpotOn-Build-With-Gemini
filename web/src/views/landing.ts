import { captureJudgeToken } from "../judge";
import { el } from "../dom";
import type { RouteContext } from "../router";
import { liveCaptureSupport, micSupport } from "../audio/capture";
import type { CallInfo, Lang, NoiseLevel } from "../types";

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

  const langTabs = (onPick: (l: Lang) => void, initial: Lang) => {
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

  let talkLang: Lang = "en";
  const talkParams = (l: Lang) => ({
    mode: "talk", script: l === "en" ? "talk-en" : "talk-hi", customer: "CUS-001", lang: l, noise: "off",
  });
  const talkLink = el("a", { class: "btn primary", href: callUrl(talkParams(talkLang)), "data-link": true }, "Start talking");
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
        el("section", { class: "card big" },
          el("h2", {}, "Talk as the rep"),
          el("p", { class: "muted" }, "Use your microphone and say the lines yourself. Ask mode works here too."),
          langTabs((l) => { talkLang = l; talkLink.setAttribute("href", callUrl(talkParams(talkLang))); }, talkLang),
          el("div", { class: "spacer" }),
          talkLink)),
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
