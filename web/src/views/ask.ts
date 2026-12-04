import { el, type View } from "../dom";
import type { RouteContext } from "../router";
import { analystUrl } from "../ws";

const QUESTIONS = [
  "Which calls promised no-cost EMI on any card?",
  "What mistake do reps make most often?",
  "How many mistakes were fixed within 20 s?",
  "How do Hinglish calls compare to English?",
] as const;
const evidence = Object.values(import.meta.glob<string>(
  "../../../docs/media/gemini-enterprise.png", { eager: true, query: "?url", import: "default" },
))[0];

interface Answer {
  answer: string;
  sql?: string;
}

const failureMessages: Record<number, string> = {
  409: "This conversation has reached its limit. Start a new chat to continue.",
  429: "The analyst is busy. Try again shortly.",
  503: "The call analyst is unavailable right now.",
  504: "The analyst took too long. Try asking again.",
};

export function renderAsk({ root }: RouteContext): View {
  let sessionId = crypto.randomUUID();
  let pending: AbortController | undefined;
  const messages = el("div", { class: "ask-messages", role: "log", "aria-label": "Conversation" });
  const status = el("p", { class: "ask-status muted", role: "status" });
  const input = el("textarea", {
    id: "ask-question", rows: "2", maxlength: "1000", placeholder: "Ask a follow-up or enter a question",
  });
  const send = el("button", { class: "btn primary", type: "submit", disabled: true }, "Ask");
  const reset = el("button", { class: "btn", type: "button" }, "New chat");
  const suggestions = QUESTIONS.map((question) => {
    const button = el("button", { class: "btn ask-suggestion", type: "button" }, question);
    button.addEventListener("click", () => { void ask(question); });
    return button;
  });
  const form = el("form", { class: "ask-form" },
    el("label", { for: "ask-question", class: "label" }, "Your question"),
    el("div", { class: "ask-compose" }, input, send),
  );

  root.append(el("main", { class: "page ask-page" },
    el("header", { class: "ask-header" },
      el("a", { href: "/", "data-link": true }, "Back to Spot On"),
      reset,
    ),
    el("h1", {}, "Ask about all calls"),
    el("p", { class: "pitch" }, "Find patterns in checked statements, mistakes and corrections across calls."),
    el("section", { class: "ask-chat", "aria-label": "Call analyst" },
      el("h2", {}, "Suggested questions"),
      el("div", { class: "ask-suggestions" }, ...suggestions),
      messages, status, form,
    ),
    evidence ? el("section", { class: "ask-evidence" },
      el("h2", {}, "Running inside Gemini Enterprise"),
      el("img", { src: evidence, alt: "Spot On call analyst answering a question in Gemini Enterprise", loading: "lazy" }),
    ) : null,
  ));

  function updateControls(): void {
    input.disabled = Boolean(pending);
    send.disabled = Boolean(pending) || !input.value.trim();
    for (const button of suggestions) button.disabled = Boolean(pending);
  }

  async function ask(message: string): Promise<void> {
    if (!message || pending) return;
    const turn = new AbortController();
    pending = turn;
    input.value = "";
    updateControls();
    messages.append(el("article", { class: "ask-message ask-user", "aria-label": "You" }, message));
    status.textContent = "Checking call data…";
    try {
      const response = await fetch(analystUrl(), {
        method: "POST",
        headers: { "content-type": "application/json" },
        body: JSON.stringify({ session_id: sessionId, message }),
        signal: turn.signal,
      });
      if (!response.ok) throw new Error(failureMessages[response.status] ?? "Could not get an answer. Try again.");
      const data: Answer = await response.json();
      if (typeof data.answer !== "string" || !data.answer.trim()) {
        throw new Error("Could not get an answer. Try again.");
      }
      if (pending !== turn) return;
      messages.append(el("article", { class: "ask-message ask-assistant", "aria-label": "Call analyst" },
        el("p", { class: "ask-answer" }, data.answer),
        el("details", { class: "ask-query" },
          el("summary", {}, "Show the query"),
          typeof data.sql === "string" && data.sql
            ? el("pre", {}, data.sql) : el("p", { class: "muted" }, "No query was run for this answer."),
        ),
      ));
      status.textContent = "";
    } catch (error) {
      if (pending !== turn) return;
      status.textContent = error instanceof Error && !(error instanceof TypeError)
        ? error.message : "Could not reach the call analyst. Try again.";
      input.value = message;
    } finally {
      if (pending === turn) {
        pending = undefined;
        updateControls();
      }
    }
  }

  form.addEventListener("submit", (event) => {
    event.preventDefault();
    void ask(input.value.trim());
  });
  input.addEventListener("input", updateControls);
  reset.addEventListener("click", () => {
    pending?.abort();
    pending = undefined;
    sessionId = crypto.randomUUID();
    input.value = "";
    messages.replaceChildren();
    status.textContent = "";
    updateControls();
    input.focus();
  });
  return { dispose() { pending?.abort(); pending = undefined; } };
}
