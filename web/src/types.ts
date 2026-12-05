// Wire types. They mirror backend/models.py and the events emitted by backend/call.py.

export type Side = "rep" | "customer";
export type Channel = 0 | 1 | 2; // 0 rep, 1 customer, 2 ask
export type NoiseLevel = "off" | "busy" | "very_busy";
export type Lang = "en" | "hi-en";
export type Mode = "replay" | "talk" | "live" | "kb";

export interface StartMessage {
  type: "start";
  mode: Mode;
  script_id: string | null;
  customer_id: string;
  lang: Lang;
  noise: NoiseLevel;
  /** Document calls only: the key of the uploaded or sample document. */
  kb_id?: string;
}

export type Result = "CORRECT" | "PARTLY_RIGHT" | "WRONG" | "AGAINST_RULES" | "CANT_TELL";

export interface Source {
  from: string;
  record: string;
  field: string;
  value: string;
}

export interface CheckResult {
  id: string;
  speaker: string;
  type: string;
  text: string;
  details: Record<string, unknown>;
  result: Result;
  confidence: number;
  seriousness: "LOW" | "MEDIUM" | "HIGH";
  sources: Source[];
  right_fact: string | null;
  say_this: string | null;
}

export type NoteColor = "red" | "yellow" | "green";
export type NoteStatus = "open" | "fixed" | "seen";

export interface Note {
  id: string;
  seq: number;
  color: NoteColor;
  status: NoteStatus;
  check: CheckResult;
  latency_ms: number;
  created_at: number;
  timings: Record<string, number>;
  turn_id?: string | null;
}

/** Reasons the server gives when a call ends (status.state === "ended"). */
export type EndReason = "busy" | "rate_limited" | "cap" | "disconnect" | "live_failed" | "kb_unavailable" | "user" | "error" | "cancelled";

export interface Draft {
  kind: "crm_note" | "review_case" | "follow_up";
  title: string;
  body: string;
  status: string;
}

export interface AfterCall {
  summary: string;
  checked: number;
  fixed: number;
  open: string[];
  drafts: Draft[];
}

export type ServerEvent =
  | { type: "transcript"; side: Side; turn_id: string; text: string; final: boolean }
  | { type: "turn_closed"; side: Side; turn_id: string }
  | { type: "note"; note: Note }
  | { type: "note_update"; note_id: string; status: NoteStatus }
  | { type: "alert"; note: Note; unfixed_s: number }
  | { type: "ask_transcript"; text: string }
  | { type: "customer"; state: "ready" | "interrupted" | "unavailable"; questions?: string[] }
  | { type: "ask_done"; reason: "complete" | "timeout" | "empty" | "error" | "cancelled" }
  | { type: "status"; state: "live" | "reconnecting" | "ended"; reason: string | null; retry_after_min?: number }
  | { type: "summary"; summary: AfterCall; action?: { call_id: string; token: string } };

export interface CloseInfo {
  type: "close";
  code: number;
  clean: boolean;
}

export type SocketEvent = ServerEvent | CloseInfo | { type: "ask_audio"; pcm: ArrayBuffer } | { type: "customer_audio"; pcm: ArrayBuffer };

export interface CallInfo {
  id: string;
  title: string;
  lang: Lang;
  customer_id: string;
  customer_name?: string;
  kind: "demo" | "test";
}
