import { el } from "../dom";
import type { KbQa } from "../kb";

/**
 * "Questions & answers" as a button that opens a side panel over the page, never in the page's flow:
 * opening it does not move or hide the call. Each question opens its correct answer when clicked.
 */
export function qaDrawer(qa: KbQa[]): HTMLElement {
  const close = el("button", { type: "button", class: "btn small", "aria-label": "Close the questions and answers" }, "Close");
  const items = qa.map((q) => {
    const answer = el("div", { class: "qa-answer hidden" },
      q.answer ? el("p", {}, q.answer) : el("p", { class: "muted" }, "No verified answer for this one."),
      el("span", { class: "muted small" }, `Page ${q.page} of the document`));
    const head = el("button", { type: "button", class: "qa-question", "aria-expanded": "false" }, q.question);
    head.addEventListener("click", () => {
      const open = answer.classList.toggle("hidden") === false;
      head.setAttribute("aria-expanded", String(open));
    });
    return el("li", {}, head, answer);
  });
  const panel = el("aside", { class: "qa-drawer hidden", "aria-label": "Questions and correct answers" },
    el("div", { class: "qa-head" }, el("h2", {}, "Questions & answers"), close),
    el("p", { class: "muted small" }, "The customer may reword a question or skip some. Click a question to see the correct answer from the document."),
    el("ol", { class: "qa-list" }, ...items));
  const toggle = el("button", { type: "button", class: "btn", "aria-expanded": "false" }, `Questions & answers (${qa.length})`);
  const setOpen = (open: boolean) => {
    panel.classList.toggle("hidden", !open);
    toggle.setAttribute("aria-expanded", String(open));
    if (open) close.focus();
    else toggle.focus();
  };
  toggle.addEventListener("click", () => setOpen(panel.classList.contains("hidden")));
  close.addEventListener("click", () => setOpen(false));
  panel.addEventListener("keydown", (e) => { if (e.key === "Escape") setOpen(false); });
  return el("span", { class: "qa-wrap" }, toggle, panel);
}
