// Bring your own document: the browser side. An uploaded document's key (kb_id) lives in this
// tab's sessionStorage only, never in a URL, and is sent to the server in headers or the start message.
const KEY = "spoton.kb";

export interface KbQa {
  question: string;
  answer: string; // empty when no answer could be verified against the document
  page: number;
}
export interface KbSummary {
  title: string;
  pages: number;
  business: string;
  sample_questions: string[];
  question_count?: number;
  qa?: KbQa[];
}
export interface KbUpload extends KbSummary {
  kb_id: string;
}
export interface KbSample extends KbSummary {
  kb_id: string;
}

export const byodEnabled = (): boolean => import.meta.env.VITE_ENABLE_BYOD === "true";

function httpBase(): string {
  return (import.meta.env.VITE_BACKEND_URL ?? "").replace(/\/+$/, "").replace(/^ws/, "http");
}

export function storedUpload(win: Window = window): KbUpload | null {
  try {
    const raw = win.sessionStorage.getItem(KEY);
    return raw ? (JSON.parse(raw) as KbUpload) : null;
  } catch {
    return null; // storage can be blocked
  }
}

/** A shared sample's PDF, served by the web app itself. */
export const samplePdfUrl = (kbId: string): string => `/samples/${kbId.replace(/^sample-/, "")}.pdf`;

export function rememberUpload(doc: KbUpload | null, win: Window = window): void {
  try {
    if (doc) win.sessionStorage.setItem(KEY, JSON.stringify(doc));
    else win.sessionStorage.removeItem(KEY);
  } catch {
    /* without storage the upload still works for this page view */
  }
}

/** The server's error message for a refused request, in plain words. */
export async function errorMessage(res: Response): Promise<string> {
  try {
    const body = (await res.json()) as { detail?: { message?: string } | string };
    const d = body.detail;
    if (d && typeof d === "object" && d.message) return d.message;
    if (typeof d === "string") return d;
  } catch {
    /* not JSON */
  }
  return `The server answered ${res.status}.`;
}

export async function listSamples(fetcher: typeof fetch = fetch): Promise<KbSample[]> {
  const res = await fetcher(`${httpBase()}/api/kb/samples`);
  if (!res.ok) throw new Error(await errorMessage(res));
  return ((await res.json()) as { samples: KbSample[] }).samples;
}

export async function uploadPdf(file: File, fetcher: typeof fetch = fetch): Promise<KbUpload> {
  const res = await fetcher(`${httpBase()}/api/kb`, {
    method: "POST",
    headers: { "Content-Type": "application/pdf", "X-Filename": file.name.slice(0, 120) },
    body: file,
  });
  if (!res.ok) throw new Error(await errorMessage(res));
  return (await res.json()) as KbUpload;
}

export async function forgetUpload(kbId: string, fetcher: typeof fetch = fetch): Promise<void> {
  await fetcher(`${httpBase()}/api/kb/forget`, { method: "POST", headers: { Authorization: `Bearer ${kbId}` } });
}

/** Client-side check before sending: the server checks again, from the bytes. */
export function pdfProblem(file: { name: string; size: number; type: string }, maxMb = 10): string | null {
  if (!/\.pdf$/i.test(file.name) && file.type !== "application/pdf") return "Choose a PDF file.";
  if (file.size > maxMb * 1024 * 1024) return `The file is over ${maxMb} MB.`;
  if (file.size === 0) return "That file is empty.";
  return null;
}
