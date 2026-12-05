import { chime, type ChimeContext } from "../audio/chime";
import { el, fill } from "../dom";
import type { Note, NoteStatus } from "../types";
import {
  addAlert, applyUpdate, currentAlert, elapsedSince, markEnded, markSendResult, markSendTimeout, removeAlert,
  type AlertItem,
} from "./alert-queue";
import { statusIcon } from "./status-icon";

const FIXED_SHOW_MS = 2500;
/** How long Mark seen waits for the server's echo before offering a retry. */
export const CONFIRM_TIMEOUT_MS = 5000;

export interface AlertPanelOptions {
  /** "slide" is the slide-out on the rep's call screen; "full" is the /manager/:id page body. */
  variant: "slide" | "full";
  /** Sends mark_seen; returns true only if the message went out on an open socket. */
  onMarkSeen: (noteId: string) => boolean;
  /** Text shown in the full-screen variant while no alert is open. */
  idleText?: string;
  /** Used for the chime only; a suspended context is skipped silently. */
  audio?: ChimeContext;
  now?: () => number;
}

export interface AlertPanel {
  element: HTMLElement;
  add(note: Note, unfixedS: number): void;
  update(noteId: string, status: NoteStatus): void;
  setIdleText(text: string): void;
  /** False while the socket is closed: Mark seen is disabled. */
  setConnected(connected: boolean): void;
  /** The call has ended: open alerts stay visible, but cannot be marked seen. */
  markEnded(): void;
  dispose(): void;
}

/** The one alert panel, used by both the call screen's slide-out and the manager page. */
export function createAlertPanel(opts: AlertPanelOptions): AlertPanel {
  const now = opts.now ?? (() => Date.now());
  let queue: AlertItem[] = [];
  let idleText = opts.idleText ?? "";
  let tickTimer = 0;
  const fixedTimers = new Set<number>();
  const confirmTimers = new Map<string, number>();
  let connected = true;
  const counter = el("span", { class: "alert-counter" });

  const element = el("aside", {
    class: `alert-panel ${opts.variant}`,
    role: "alert",
    "aria-live": "assertive",
    "aria-label": "Manager alert",
  });

  const tick = () => {
    const cur = currentAlert(queue);
    if (cur && cur.state === "open") counter.textContent = `${elapsedSince(cur.receivedAt, now(), cur.baseSeconds)} s`;
  };

  const field = (label: string, value: string | null | undefined, cls = "") =>
    value ? el("div", { class: `field-row ${cls}` }, el("span", { class: "k" }, label), el("span", { class: "v" }, value)) : null;

  const render = () => {
    const cur = currentAlert(queue);
    element.classList.toggle("open", !!cur);
    if (!cur) {
      window.clearInterval(tickTimer);
      tickTimer = 0;
      fill(element, opts.variant === "full" ? el("p", { class: "alert-idle" }, idleText) : null);
      return;
    }
    const c = cur.note.check;
    const fixed = cur.state === "fixed";
    const markSeen = el("button", { type: "button", class: "btn primary" },
      cur.ended ? "Call ended" : cur.send === "sending" ? "Sending…" : "Mark seen");
    markSeen.disabled = cur.ended || cur.send === "sending" || !connected;
    markSeen.addEventListener("click", () => {
      const id = cur.note.id;
      const sent = opts.onMarkSeen(id);
      queue = markSendResult(queue, id, sent); // the alert stays until the server confirms
      window.clearTimeout(confirmTimers.get(id));
      confirmTimers.delete(id);
      if (sent) {
        const t = window.setTimeout(() => {
          confirmTimers.delete(id);
          queue = markSendTimeout(queue, id);
          render();
        }, CONFIRM_TIMEOUT_MS);
        confirmTimers.set(id, t);
      }
      render();
    });
    const problem = cur.ended ? "This call has ended." : !connected || cur.send === "failed" ? "Not sent — connection lost."
      : cur.send === "timeout" ? "Not confirmed — try again." : null;
    fill(element,
      el("div", { class: "alert-head" },
        statusIcon(fixed ? "green" : cur.note.color),
        el("h2", {}, fixed ? "Fixed by the rep" : `Unfixed for ${cur.baseSeconds} s`),
        queue.length > 1 ? el("span", { class: "alert-badge", title: "Alerts waiting" }, `+${queue.length - 1} more`) : null),
      fixed ? null : el("div", { class: "alert-live" }, el("span", { class: "k" }, "UNFIXED FOR"), counter),
      field("REP SAID", c.text),
      field("STORE DATA", c.right_fact),
      fixed ? null : markSeen,
      !fixed && problem ? el("p", { class: "alert-problem", role: "status" }, problem) : null,
    );
    if (!fixed && !tickTimer) tickTimer = window.setInterval(tick, 250);
    tick();
  };

  render();

  return {
    element,
    add(note, unfixedS) {
      queue = addAlert(queue, note, unfixedS, now());
      render();
      if (opts.audio) chime(opts.audio);
    },
    update(noteId, status) {
      const before = queue;
      queue = applyUpdate(queue, noteId, status);
      if (queue === before) return;
      if (status === "seen" || status === "fixed") {
        window.clearTimeout(confirmTimers.get(noteId));
        confirmTimers.delete(noteId);
      }
      render();
      if (status === "fixed") {
        const t = window.setTimeout(() => {
          fixedTimers.delete(t);
          queue = removeAlert(queue, noteId);
          render();
        }, FIXED_SHOW_MS);
        fixedTimers.add(t);
      }
    },
    setIdleText(text) {
      idleText = text;
      if (!currentAlert(queue)) render();
    },
    setConnected(c) {
      connected = c;
      render();
    },
    markEnded() {
      queue = markEnded(queue);
      render();
    },
    dispose() {
      for (const t of confirmTimers.values()) window.clearTimeout(t);
      confirmTimers.clear();
      window.clearInterval(tickTimer);
      tickTimer = 0;
      for (const t of fixedTimers) window.clearTimeout(t);
      fixedTimers.clear();
    },
  };
}
