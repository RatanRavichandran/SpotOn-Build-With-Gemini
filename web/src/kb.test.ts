// @vitest-environment happy-dom
import { afterEach, beforeEach, expect, it, vi } from "vitest";
import { forgetUpload, pdfProblem, rememberUpload, storedUpload, uploadPdf } from "./kb";
import { talkCard } from "./views/landing";
import { sourceLine } from "./views/call";
import { CallSocket } from "./ws";

const DOC = { kb_id: "K".repeat(22), title: "Guide", pages: 3, business: "Acme", sample_questions: ["What is the premium?"] };

beforeEach(() => sessionStorage.clear());
afterEach(() => { vi.unstubAllGlobals(); vi.unstubAllEnvs(); });

it("keeps an upload's key in sessionStorage only", () => {
  rememberUpload(DOC);
  expect(storedUpload()?.kb_id).toBe(DOC.kb_id);
  expect(location.href).not.toContain(DOC.kb_id);
  rememberUpload(null);
  expect(storedUpload()).toBeNull();
});

it("checks the file before sending it", () => {
  expect(pdfProblem({ name: "a.pdf", size: 100, type: "application/pdf" })).toBeNull();
  expect(pdfProblem({ name: "a.png", size: 100, type: "image/png" })).toMatch(/PDF/);
  expect(pdfProblem({ name: "a.pdf", size: 11 * 1024 * 1024, type: "application/pdf" })).toMatch(/10 MB/);
  expect(pdfProblem({ name: "a.pdf", size: 0, type: "application/pdf" })).toMatch(/empty/);
});

it("sends the PDF as the raw body and the key only in a header when forgetting", async () => {
  const fetcher = vi.fn().mockResolvedValue({ ok: true, json: async () => DOC });
  await uploadPdf(new File(["%PDF-1.4"], "g.pdf", { type: "application/pdf" }), fetcher as unknown as typeof fetch);
  const [url, init] = fetcher.mock.calls[0];
  expect(url).toContain("/api/kb");
  expect(init.headers["Content-Type"]).toBe("application/pdf");
  await forgetUpload(DOC.kb_id, fetcher as unknown as typeof fetch);
  const [forgetUrl, forgetInit] = fetcher.mock.calls[1];
  expect(forgetUrl).not.toContain(DOC.kb_id);
  expect(forgetInit.headers.Authorization).toBe(`Bearer ${DOC.kb_id}`);
});

it("shows the server's refusal in words", async () => {
  const fetcher = vi.fn().mockResolvedValue({
    ok: false, status: 429, json: async () => ({ detail: { code: "rate_limited", message: "You can upload 5 documents a day." } }),
  });
  await expect(uploadPdf(new File(["%PDF-"], "g.pdf"), fetcher as unknown as typeof fetch)).rejects.toThrow("5 documents a day");
});

it("starts the scripted store call by default, and an upload's key is never in the URL", async () => {
  vi.stubEnv("VITE_ENABLE_BYOD", "true");
  vi.stubGlobal("fetch", vi.fn().mockResolvedValue({ ok: true, json: async () => ({ samples: [{ ...DOC, kb_id: "sample-guide" }] }) }));
  const card = talkCard();
  const start = card.querySelector<HTMLAnchorElement>("a.btn.primary")!;
  expect(start.getAttribute("href")).toContain("mode=talk");
  rememberUpload(DOC);
  const again = talkCard();
  const href = again.querySelector<HTMLAnchorElement>("a.btn.primary")!.getAttribute("href")!;
  expect(href).toContain("doc=upload");
  expect(href).not.toContain(DOC.kb_id);
  await vi.waitFor(() => expect(again.querySelector('input[value="sample-guide"]')).not.toBeNull());
  const sample = again.querySelector<HTMLInputElement>('input[value="sample-guide"]')!;
  sample.checked = true;
  sample.dispatchEvent(new Event("change"));
  expect(again.querySelector<HTMLAnchorElement>("a.btn.primary")!.getAttribute("href")).toContain("doc=sample-guide");
  const store = again.querySelector<HTMLInputElement>('input[value="store"]')!;
  store.checked = true;
  store.dispatchEvent(new Event("change"));
  expect(again.querySelector<HTMLAnchorElement>("a.btn.primary")!.getAttribute("href")).toContain("mode=talk");
});

it("cites a document by title and page, and the store by collection and record", () => {
  expect(sourceLine({ from: "document", record: "p4" }, "FamilySpan guide")).toBe("Source: FamilySpan guide · page 4");
  expect(sourceLine({ from: "offers", record: "OFF-12" }, "")).toBe("Source: offers · OFF-12");
});

it("turns channel-4 frames into customer audio and leaves channel 3 as ask audio", () => {
  let sock!: { onmessage: (m: { data: ArrayBuffer }) => void };
  const fake = { binaryType: "", readyState: 1, addEventListener() {}, send() {}, close() {} } as unknown as WebSocket;
  const s = new CallSocket("ws://x", () => { sock = fake as never; return fake; });
  const got: string[] = [];
  s.on("customer_audio", () => got.push("customer"));
  s.on("ask_audio", () => got.push("ask"));
  const frame = (ch: number) => { const b = new Uint8Array(5); b[0] = ch; return b.buffer; };
  sock.onmessage({ data: frame(4) });
  sock.onmessage({ data: frame(3) });
  expect(got).toEqual(["customer", "ask"]);
});
