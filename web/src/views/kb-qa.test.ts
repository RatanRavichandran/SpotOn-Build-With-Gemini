// @vitest-environment happy-dom
import { describe, expect, it } from "vitest";
import { samplePdfUrl } from "../kb";
import { qaPanel } from "./kb-qa";

describe("document questions and answers", () => {
  it("hides each answer behind a toggle and says when none was verified", () => {
    const box = qaPanel([
      { question: "What is the premium?", answer: "Rs. 9,990.", page: 1 },
      { question: "Is it covered?", answer: "", page: 3 },
    ]);
    const items = box.querySelectorAll("li");
    expect(items).toHaveLength(2);
    expect(items[0].querySelector("details")?.hasAttribute("open")).toBe(false);
    expect(items[0].querySelector("details p")?.textContent).toBe("Rs. 9,990.");
    expect(items[1].querySelector("details")).toBeNull();
    expect(items[1].textContent).toContain("See page 3");
  });
  it("maps a sample id to the PDF the web app serves", () => {
    expect(samplePdfUrl("sample-nivrelta-familyspan")).toBe("/samples/nivrelta-familyspan.pdf");
  });
});
