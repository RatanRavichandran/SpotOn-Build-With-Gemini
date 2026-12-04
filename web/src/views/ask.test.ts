// @vitest-environment happy-dom
import { afterEach, expect, it, vi } from "vitest";
import { renderAsk } from "./ask";

afterEach(() => {
  document.body.replaceChildren();
  vi.unstubAllGlobals();
});

it("asks a suggested question and discloses the executed query on demand", async () => {
  const fetcher = vi.fn(async (_url: string, _options: RequestInit) => Response.json({
    answer: "The matching test call is test-en-01.",
    sql: "SELECT call_id FROM spot_on.statements LIMIT 200",
  }));
  vi.stubGlobal("fetch", fetcher);
  const root = document.body;
  const view = renderAsk({ root, params: {}, query: new URLSearchParams() });
  const buttons = root.querySelectorAll<HTMLButtonElement>(".ask-suggestions button");
  expect([...buttons].map((button) => button.textContent)).toEqual([
    "Which calls promised no-cost EMI on any card?",
    "What mistake do reps make most often?",
    "How many mistakes were fixed within 20 s?",
    "How do Hinglish calls compare to English?",
  ]);
  buttons[0].click();
  await vi.waitFor(() => expect(root.querySelector(".ask-answer")?.textContent).toContain("test-en-01"));
  expect(fetcher.mock.calls[0][0]).toMatch(/\/api\/analyst$/);
  expect(JSON.parse(String(fetcher.mock.calls[0][1].body)).message).toBe(buttons[0].textContent);
  const disclosure = root.querySelector("details")!;
  expect(disclosure.open).toBe(false);
  expect(disclosure.querySelector("summary")?.textContent).toBe("Show the query");
  expect(disclosure.querySelector("pre")?.textContent).toContain("spot_on.statements");
  expect(root.textContent).toContain("Running inside Gemini Enterprise");
  expect(root.querySelector("img[alt*='Gemini Enterprise']")).not.toBeNull();
  view.dispose?.();
});
