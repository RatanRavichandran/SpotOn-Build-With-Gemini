import { el } from "../dom";
import type { KbQa } from "../kb";

/** The questions the AI customer may ask, each with the correct answer from the document. Answers start hidden. */
export function qaPanel(qa: KbQa[], open = false): HTMLElement {
  const items = qa.map((q) => el("li", {},
    el("div", { class: "kb-q" }, q.question),
    q.answer
      ? el("details", { class: "kb-a" },
          el("summary", {}, `Show the correct answer (page ${q.page})`),
          el("p", {}, q.answer))
      : el("div", { class: "muted small" }, `No verified answer. See page ${q.page}.`)));
  const box = el("details", { class: "kb-qa" },
    el("summary", {}, `Questions the customer may ask, with correct answers (${qa.length})`),
    el("p", { class: "muted small" }, "The customer may reword a question or skip some. Answers come from the document and are checked against its text."),
    el("ol", {}, ...items));
  if (open) box.setAttribute("open", "");
  return box;
}
