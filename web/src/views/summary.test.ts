// @vitest-environment happy-dom
import { expect, it, vi } from "vitest";
import { renderSummary } from "./summary";

it("lets the rep edit and approve a draft and confirms a successful save", async () => {
  const save = vi.fn().mockResolvedValue(undefined);
  const view = renderSummary({
    summary: "One question needs follow-up.", checked: 4, fixed: 2, open: ["Confirm availability"],
    drafts: [{ kind: "follow_up", title: "Follow-up message", body: "I will confirm availability.", status: "pending" }],
  }, save);
  expect(view.textContent).toContain("One question needs follow-up.");
  expect(view.textContent).toContain("Confirm availability");
  const button = (label: string) => [...view.querySelectorAll("button")].find((item) => item.textContent === label)!;
  button("Edit").click();
  const editor = view.querySelector("textarea")!;
  editor.value = "I will confirm availability tomorrow.";
  button("Approve").click();
  await vi.waitFor(() => expect(view.textContent).toContain("Saved to CRM ✓"));
  expect(save).toHaveBeenCalledWith("follow_up", "I will confirm availability tomorrow.");
});
