import { el, type View } from "../dom";
import type { RouteContext } from "../router";
import { projectAskUrl } from "../ws";

export const STARTERS = [
  "How does a note get decided?",
  "Which models does Spot On use and where are they configured?",
  "How does the checker stay grounded in the uploaded PDF?",
  "What stops a visitor from abusing the API?",
  "How is the call kept private between rep and AI customer?",
] as const;

const QUESTION_MAX = 600;
const HISTORY_TURNS = 4;
const HISTORY_CHARS = 1900; // the server takes at most 2000 per message

export interface Citation {
  path: string;
  start: number;
  end: number;
  url: string;
}

interface Answer {
  answer: string;
  citations: Citation[];
}

interface Turn {
  role: "user" | "assistant";
  text: string;
}

const failureMessages: Record<number, string> = {
  413: "That question is too long.",
  422: `Ask a question of up to ${QUESTION_MAX} characters.`,
  429: "Busy, or you have reached this hour's question limit. Try again in a little while.",
  503: "Answers are unavailable right now. Try again in a minute.",
  504: "That took too long. Try asking again.",
};

const GITHUB = /^https:\/\/github\.com\//;

function lines(c: Citation): string {
  return c.start === c.end ? `${c.path}:${c.start}` : `${c.path}:${c.start}-${c.end}`;
}

function citationLink(c: Citation, label: string, cls: string): HTMLAnchorElement {
  return el("a", {
    class: cls, href: c.url, target: "_blank", rel: "noopener noreferrer",
    title: `${lines(c)} on GitHub (opens in a new tab)`,
  }, label);
}

/** Inline text: `code`, **bold** and [n] markers become elements; everything else stays plain text. */
function inline(text: string, citations: Citation[]): Node[] {
  const out: Node[] = [];
  for (const part of text.split(/(`[^`\n]+`|\*\*[^*\n]+\*\*|\[\d+\])/)) {
    if (!part) continue;
    const ref = part.match(/^\[(\d+)\]$/);
    const cite = ref ? citations[Number(ref[1]) - 1] : undefined;
    if (cite && GITHUB.test(cite.url)) {
      out.push(el("sup", {}, citationLink(cite, ref![1], "pqa-ref")));
    } else if (part.length > 2 && part.startsWith("`") && part.endsWith("`")) {
      out.push(el("code", {}, part.slice(1, -1)));
    } else if (part.length > 4 && part.startsWith("**") && part.endsWith("**")) {
      out.push(el("strong", {}, part.slice(2, -2)));
    } else {
      out.push(document.createTextNode(part));
    }
  }
  return out;
}

/** The model's answer as paragraphs and bullet lists, built with DOM nodes only (never innerHTML). */
export function renderAnswer(text: string, citations: Citation[]): HTMLElement {
  const box = el("div", { class: "ask-answer" });
  let list: HTMLUListElement | null = null;
  // A bullet run on after a sentence ("... [1]. - Next point") still starts a new list item.
  for (const raw of text.replace(/([.!?\]])[ \t]+-[ \t]+(?=\S)/g, "$1\n- ").split("\n")) {
    const line = raw.trim();
    if (!line) { list = null; continue; }
    const bullet = line.match(/^[-*•]\s+(.*)$/);
    if (bullet) {
      if (!list) { list = el("ul", {}); box.append(list); }
      list.append(el("li", {}, ...inline(bullet[1], citations)));
    } else {
      list = null;
      box.append(el("p", {}, ...inline(line, citations)));
    }
  }
  return box;
}

export function renderProjectAsk({ root }: RouteContext): View {
  let history: Turn[] = [];
  let pending: AbortController | undefined;
  const messages = el("div", { class: "ask-messages", role: "log", "aria-live": "polite", "aria-label": "Conversation" });
  const status = el("p", { class: "pqa-status", role: "alert" });
  const input = el("textarea", {
    id: "pqa-question", rows: "2", maxlength: String(QUESTION_MAX),
    placeholder: "Ask about the code, the models or the architecture",
  });
  const send = el("button", { class: "btn primary", type: "submit", disabled: true }, "Ask");
  const reset = el("button", { class: "btn pqa-new", type: "button" }, "New chat");
  const suggestions = STARTERS.map((question) => {
    const button = el("button", { class: "btn ask-suggestion", type: "button" }, question);
    button.addEventListener("click", () => { void ask(question); });
    return button;
  });
  const form = el("form", { class: "ask-form" },
    el("label", { for: "pqa-question", class: "label" }, "Your question"),
    el("div", { class: "ask-compose" }, input, send),
    el("p", { class: "small muted" }, "Enter to send, Shift+Enter for a new line."),
  );

  root.append(el("main", { class: "page ask-page" },
    el("header", { class: "ask-header" },
      el("a", { href: "/", "data-link": true }, "Back to Spot On"),
      reset,
    ),
    el("h1", {}, "Ask about the project"),
    el("p", { class: "pitch" },
      "Questions about how Spot On works and what it is built with. Every answer comes from the code and links to the lines it rests on."),
    el("section", { class: "ask-chat", "aria-label": "Ask about the project" },
      el("h2", {}, "Try one of these"),
      el("div", { class: "ask-suggestions" }, ...suggestions),
      messages, status, form,
    ),
  ));

  function updateControls(): void {
    input.disabled = Boolean(pending);
    send.disabled = Boolean(pending) || !input.value.trim();
    for (const button of suggestions) button.disabled = Boolean(pending);
  }

  function showError(text: string): void {
    status.replaceChildren(el("span", { class: "pqa-error" }, text));
  }

  async function ask(raw: string): Promise<void> {
    const question = raw.trim().slice(0, QUESTION_MAX);
    if (!question || pending) return;
    const turn = new AbortController();
    pending = turn;
    input.value = "";
    status.replaceChildren();
    updateControls();
    messages.append(el("article", { class: "ask-message ask-user", "aria-label": "You" }, question));
    const loading = el("p", { class: "ask-message pqa-loading" }, "Reading the code…");
    messages.append(loading);
    try {
      const response = await fetch(projectAskUrl(), {
        method: "POST",
        headers: { "content-type": "application/json" },
        body: JSON.stringify({ question, history: history.slice(-HISTORY_TURNS * 2) }),
        signal: turn.signal,
      });
      if (!response.ok) throw new Error(failureMessages[response.status] ?? "Could not get an answer. Try again.");
      const data = await response.json() as Answer;
      if (typeof data.answer !== "string" || !data.answer.trim() || !Array.isArray(data.citations)) {
        throw new Error("Could not get an answer. Try again.");
      }
      if (pending !== turn) return;
      const cites = data.citations.filter((c) => typeof c?.url === "string" && GITHUB.test(c.url));
      const sources = cites.length
        ? el("ol", { class: "pqa-cites", "aria-label": "Sources" },
          ...data.citations.map((c, i) => (GITHUB.test(c.url)
            ? el("li", {}, citationLink(c, `${i + 1} ${lines(c)}`, "chip pqa-cite")) : null)))
        : null;
      loading.replaceWith(el("article", { class: "ask-message ask-assistant", "aria-label": "Answer" },
        renderAnswer(data.answer, data.citations), sources));
      history = [...history, { role: "user" as const, text: question },
        { role: "assistant" as const, text: data.answer.slice(0, HISTORY_CHARS) }].slice(-HISTORY_TURNS * 2);
    } catch (error) {
      if (pending !== turn) return;
      loading.remove();
      messages.lastElementChild?.remove(); // the question goes back into the box instead
      showError(error instanceof Error && !(error instanceof TypeError)
        ? error.message : "Could not reach the server. Try again.");
      input.value = question;
    } finally {
      if (pending === turn) {
        pending = undefined;
        updateControls();
        if (!input.value) input.focus();
      }
    }
  }

  form.addEventListener("submit", (event) => {
    event.preventDefault();
    void ask(input.value);
  });
  input.addEventListener("keydown", (event) => {
    if (event.key === "Enter" && !event.shiftKey && !event.isComposing) {
      event.preventDefault();
      void ask(input.value);
    }
  });
  input.addEventListener("input", updateControls);
  reset.addEventListener("click", () => {
    pending?.abort();
    pending = undefined;
    history = [];
    input.value = "";
    messages.replaceChildren();
    status.replaceChildren();
    updateControls();
    input.focus();
  });
  return { dispose() { pending?.abort(); pending = undefined; } };
}
