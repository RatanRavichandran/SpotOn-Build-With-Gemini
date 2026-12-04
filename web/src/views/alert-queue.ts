import type { Note, NoteStatus } from "../types";

/** One manager alert as the panel tracks it. */
export interface AlertItem {
  note: Note;
  /** Seconds the note was already unfixed when the alert arrived (the server's `unfixed_s`). */
  baseSeconds: number;
  /** Local clock (ms) when the alert arrived; only local time is compared, never server clocks. */
  receivedAt: number;
  /** "fixed" is a short-lived state: the panel says the rep fixed it, then removes the alert. */
  state: "open" | "fixed";
  /** Mark seen progress: the alert closes only when the server's note_update echo arrives. */
  send: SendState;
  /** The call has ended: the alert stays visible but can no longer be marked seen. */
  ended: boolean;
}

export type SendState = "idle" | "sending" | "failed" | "timeout";

/** Whole seconds unfixed now: the server's figure at receipt plus local time since receipt. */
export function elapsedSince(receivedAtMs: number, nowMs: number, baseSeconds: number): number {
  return baseSeconds + Math.max(0, Math.floor((nowMs - receivedAtMs) / 1000));
}

/** Adds an alert (oldest first, newest last). A repeated alert for the same note replaces it. */
export function addAlert(queue: AlertItem[], note: Note, unfixedS: number, nowMs: number): AlertItem[] {
  const item: AlertItem = { note, baseSeconds: unfixedS, receivedAt: nowMs, state: "open", send: "idle", ended: false };
  return [...queue.filter((a) => a.note.id !== note.id), item];
}

/** The alert the panel shows: the newest one. */
export function currentAlert(queue: AlertItem[]): AlertItem | undefined {
  return queue[queue.length - 1];
}

/**
 * Applies a note_update. "seen" removes the alert; "fixed" keeps it in the "fixed" state so the
 * panel can say so before removing it. Updates for notes that are not queued change nothing.
 */
export function applyUpdate(queue: AlertItem[], noteId: string, status: NoteStatus): AlertItem[] {
  if (!queue.some((a) => a.note.id === noteId)) return queue;
  if (status === "seen") return removeAlert(queue, noteId);
  if (status === "fixed") return queue.map((a) => (a.note.id === noteId ? { ...a, state: "fixed" } : a));
  return queue;
}

export function removeAlert(queue: AlertItem[], noteId: string): AlertItem[] {
  return queue.filter((a) => a.note.id !== noteId);
}

const patch = (queue: AlertItem[], noteId: string, change: (a: AlertItem) => AlertItem): AlertItem[] =>
  queue.map((a) => (a.note.id === noteId ? change(a) : a));

/** Mark seen was pressed: the message was sent (waiting for the echo) or could not be sent. */
export function markSendResult(queue: AlertItem[], noteId: string, sent: boolean): AlertItem[] {
  return patch(queue, noteId, (a) => ({ ...a, send: sent ? "sending" : "failed" }));
}

/** No echo arrived in time. Only an alert still waiting for one times out. */
export function markSendTimeout(queue: AlertItem[], noteId: string): AlertItem[] {
  return patch(queue, noteId, (a) => (a.send === "sending" ? { ...a, send: "timeout" } : a));
}

/** The call ended: every open alert stays on screen but is flagged as from an ended call. */
export function markEnded(queue: AlertItem[]): AlertItem[] {
  return queue.map((a) => ({ ...a, ended: true }));
}
