import { el } from "../dom";
import type { AfterCall, Draft } from "../types";

type SaveDraft = (kind: Draft["kind"], body?: string) => Promise<void>;

function draftCard(draft: Draft, save?: SaveDraft): HTMLElement {
  const body = el("p", { class: "draft-body" }, draft.body);
  const editor = el("textarea", { class: "draft-editor hidden", "aria-label": `Edit ${draft.title}`,
    maxlength: "4000", rows: "5" });
  editor.value = draft.body;
  const feedback = el("p", { class: "draft-feedback", role: "status" });
  const approve = el("button", { type: "button", class: "btn primary", disabled: !save }, "Approve");
  const edit = el("button", { type: "button", class: "btn", disabled: !save }, "Edit");
  let editing = false;

  edit.addEventListener("click", () => {
    editing = !editing;
    editor.classList.toggle("hidden", !editing);
    body.classList.toggle("hidden", editing);
    edit.textContent = editing ? "Cancel edit" : "Edit";
    feedback.textContent = "";
    if (editing) {
      editor.value = body.textContent ?? "";
      editor.focus();
    }
  });
  approve.addEventListener("click", async () => {
    if (!save) return;
    const updated = editing ? editor.value.trim() : undefined;
    if (updated === "") {
      feedback.textContent = "Enter draft text before approving.";
      editor.focus();
      return;
    }
    approve.disabled = edit.disabled = editor.disabled = true;
    feedback.textContent = "Saving…";
    try {
      await save(draft.kind, updated);
      if (updated !== undefined) body.textContent = updated;
      body.classList.remove("hidden");
      editor.classList.add("hidden");
      edit.textContent = "Edit";
      approve.textContent = "Approved";
      feedback.textContent = "Saved to CRM ✓";
    } catch {
      feedback.textContent = "Couldn't save the draft. Try again.";
      approve.disabled = edit.disabled = editor.disabled = false;
    }
  });
  return el("article", { class: "draft-card" }, el("h3", {}, draft.title), body, editor,
    el("div", { class: "draft-buttons" }, approve, edit), feedback);
}

export function renderSummary(summary: AfterCall, save?: SaveDraft): HTMLElement {
  const stat = (label: string, value: number) => el("div", {}, el("dt", {}, label), el("dd", {}, String(value)));
  return el("main", { class: "page after-call" },
    el("h1", {}, "Call summary"),
    el("p", { class: "summary-text" }, summary.summary),
    el("dl", { class: "summary-counts" }, stat("Checked", summary.checked), stat("Fixed", summary.fixed),
      stat("Still open", summary.open.length)),
    summary.open.length > 0 ? el("ul", { class: "summary-open", "aria-label": "Still open" },
      ...summary.open.map((item) => el("li", {}, item))) : null,
    el("h2", {}, "Drafts"),
    save ? null : el("p", { class: "muted" }, "Draft approval is unavailable for this call."),
    el("div", { class: "drafts" }, ...summary.drafts.map((draft) => draftCard(draft, save))),
    el("p", {}, el("a", { class: "btn", href: "/", "data-link": true }, "Back to the start")),
  );
}
