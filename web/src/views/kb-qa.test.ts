// @vitest-environment happy-dom
import { expect, it } from "vitest";
import { samplePdfUrl } from "../kb";
import { qaDrawer } from "./kb-qa";

const QA = [
  { question: "What is the premium?", answer: "Rs. 9,990.", page: 1 },
  { question: "Is it covered?", answer: "", page: 3 },
];

it("opens as a side panel and closes again, without touching the page around it", () => {
  const wrap = qaDrawer(QA);
  const [toggle, close] = [wrap.querySelector<HTMLButtonElement>(".btn")!, wrap.querySelector<HTMLButtonElement>(".qa-head button")!];
  const panel = wrap.querySelector("aside")!;
  expect(panel.classList.contains("hidden")).toBe(true);
  toggle.click();
  expect(panel.classList.contains("hidden")).toBe(false);
  expect(toggle.getAttribute("aria-expanded")).toBe("true");
  close.click();
  expect(panel.classList.contains("hidden")).toBe(true);
});

it("shows an answer only after its question is clicked, and says when none was verified", () => {
  const wrap = qaDrawer(QA);
  const items = wrap.querySelectorAll("li");
  const q1 = items[0].querySelector<HTMLButtonElement>(".qa-question")!;
  const a1 = items[0].querySelector(".qa-answer")!;
  expect(a1.classList.contains("hidden")).toBe(true);
  q1.click();
  expect(a1.classList.contains("hidden")).toBe(false);
  expect(a1.textContent).toContain("Rs. 9,990.");
  expect(items[1].textContent).toContain("No verified answer");
});

it("maps a sample id to the PDF the web app serves", () => {
  expect(samplePdfUrl("sample-nivrelta-familyspan")).toBe("/samples/nivrelta-familyspan.pdf");
});
