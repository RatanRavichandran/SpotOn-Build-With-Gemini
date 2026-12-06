// @vitest-environment happy-dom
import { afterEach, expect, it, vi } from "vitest";
import { STARTERS, renderAnswer, renderProjectAsk } from "./project-ask";

afterEach(() => {
  document.body.replaceChildren();
  vi.unstubAllGlobals();
});

const REPO = "https://github.com/RatanRavichandran/SpotOn-Build-With-Gemini/blob/main/";
const ANSWER = {
  answer: "Notes are deduped within `dedupe_s` [1].\n- Red for wrong claims [2]\n- <img src=x onerror=alert(1)>",
  citations: [
    { path: "backend/decide.py", start: 52, end: 60, url: `${REPO}backend/decide.py#L52-L60` },
    { path: "config/settings.py", start: 32, end: 32, url: `${REPO}config/settings.py#L32-L32` },
  ],
};

function mount() {
  const root = document.body;
  const view = renderProjectAsk({ root, params: {}, query: new URLSearchParams() });
  return { root, view };
}

it("offers the starter questions under the project heading", () => {
  const { root } = mount();
  expect(root.querySelector("h1")?.textContent).toBe("Ask about the project");
  const chips = [...root.querySelectorAll<HTMLButtonElement>(".ask-suggestions button")];
  expect(chips.map((b) => b.textContent)).toEqual([...STARTERS]);
  expect(STARTERS).toContain("How does a note get decided?");
  expect(root.querySelector('[aria-live="polite"]')).not.toBeNull();
});

it("asks a starter question and shows the answer with citation links to GitHub", async () => {
  const fetcher = vi.fn(async (_url: string, _options: RequestInit) => Response.json(ANSWER));
  vi.stubGlobal("fetch", fetcher);
  const { root, view } = mount();
  root.querySelector<HTMLButtonElement>(".ask-suggestions button")!.click();
  await vi.waitFor(() => expect(root.querySelector(".ask-assistant")).not.toBeNull());
  expect(fetcher.mock.calls[0][0]).toMatch(/\/api\/project-ask$/);
  const sent = JSON.parse(String(fetcher.mock.calls[0][1].body));
  expect(sent).toEqual({ question: STARTERS[0], history: [] });
  const links = [...root.querySelectorAll<HTMLAnchorElement>(".pqa-cites a")];
  expect(links.map((a) => a.textContent)).toEqual(["1 backend/decide.py:52-60", "2 config/settings.py:32"]);
  for (const a of links) {
    expect(a.target).toBe("_blank");
    expect(a.rel).toContain("noopener");
    expect(a.href.startsWith(REPO)).toBe(true);
  }
  const inline = root.querySelector<HTMLAnchorElement>(".ask-answer a.pqa-ref")!;
  expect(inline.textContent).toBe("1");
  expect(inline.href).toBe(ANSWER.citations[0].url);
  view.dispose?.();
});

it("renders model text as text, never as HTML", () => {
  const node = renderAnswer(ANSWER.answer, ANSWER.citations);
  expect(node.querySelector("img")).toBeNull();
  expect(node.textContent).toContain("<img src=x onerror=alert(1)>");
  expect(node.querySelector("code")?.textContent).toBe("dedupe_s");
  expect(node.querySelectorAll("li")).toHaveLength(2);
});

it("starts a bullet list when the model runs bullets on after a sentence", () => {
  const node = renderAnswer("Intro [1]. - First point. - Second point with a - b range.", ANSWER.citations);
  expect([...node.querySelectorAll("li")].map((li) => li.textContent)).toEqual([
    "First point.", "Second point with a - b range."]);
  expect(node.querySelector("p")?.textContent).toBe("Intro 1.");
});

it("only links citation markers that exist and only to https GitHub URLs", () => {
  const node = renderAnswer("See [1] and [7].", [{ path: "a.py", start: 1, end: 2, url: "javascript:alert(1)" }]);
  expect(node.querySelector("a")).toBeNull();
  expect(node.textContent).toBe("See [1] and [7].");
});

it("sends earlier turns as history for a follow-up, and New chat clears it", async () => {
  const fetcher = vi.fn(async (_url: string, _options: RequestInit) => Response.json(ANSWER));
  vi.stubGlobal("fetch", fetcher);
  const { root } = mount();
  const input = root.querySelector<HTMLTextAreaElement>("textarea")!;
  const form = root.querySelector<HTMLFormElement>("form")!;
  input.value = "First?";
  form.requestSubmit();
  await vi.waitFor(() => expect(root.querySelectorAll(".ask-assistant")).toHaveLength(1));
  input.value = "And then?";
  input.dispatchEvent(new KeyboardEvent("keydown", { key: "Enter", bubbles: true }));
  await vi.waitFor(() => expect(root.querySelectorAll(".ask-assistant")).toHaveLength(2));
  const second = JSON.parse(String(fetcher.mock.calls[1][1].body));
  expect(second.question).toBe("And then?");
  expect(second.history).toEqual([
    { role: "user", text: "First?" }, { role: "assistant", text: ANSWER.answer },
  ]);
  root.querySelector<HTMLButtonElement>(".pqa-new")!.click();
  expect(root.querySelectorAll(".ask-message")).toHaveLength(0);
  input.value = "Fresh";
  form.requestSubmit();
  await vi.waitFor(() => expect(fetcher).toHaveBeenCalledTimes(3));
  expect(JSON.parse(String(fetcher.mock.calls[2][1].body)).history).toEqual([]);
});

it("shows a friendly error and keeps the question when the server is busy", async () => {
  vi.stubGlobal("fetch", vi.fn(async () => Response.json({ detail: "Busy" }, { status: 429 })));
  const { root } = mount();
  const input = root.querySelector<HTMLTextAreaElement>("textarea")!;
  input.value = "Why?";
  root.querySelector<HTMLFormElement>("form")!.requestSubmit();
  await vi.waitFor(() => expect(root.querySelector(".pqa-error")?.textContent).toMatch(/busy|limit/i));
  expect(input.value).toBe("Why?");
  expect(root.querySelector('[role="alert"]')).not.toBeNull();
});

it("shows a loading state while waiting", async () => {
  let release!: (r: Response) => void;
  vi.stubGlobal("fetch", vi.fn(() => new Promise<Response>((r) => { release = r; })));
  const { root } = mount();
  root.querySelector<HTMLButtonElement>(".ask-suggestions button")!.click();
  await vi.waitFor(() => expect(root.querySelector(".pqa-loading")).not.toBeNull());
  expect(root.querySelector<HTMLButtonElement>("button[type=submit]")!.disabled).toBe(true);
  release(Response.json(ANSWER));
  await vi.waitFor(() => expect(root.querySelector(".pqa-loading")).toBeNull());
});
