import { chime, type ChimeContext } from "../audio/chime";
import { el, fill } from "../dom";
import type { Note, NoteStatus } from "../types";
import { addAlert, applyUpdate, currentAlert, elapsedSince, removeAlert, type AlertItem } from "./alert-queue";

const FIXED_SHOW_MS = 2500;

export interface AlertPanelOptions {
  /** "slide" is the slide-out on the rep's call screen; "full" is the /manager/:id page body. */
  variant: "slide" | "full";
  /** Called with the note id when the manager presses Mark seen. */
  onMarkSeen: (noteId: string) => void;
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
  dispose(): void;
}

/** The one alert panel, used by both the call screen's slide-out and the manager page. */
export function createAlertPanel(opts: AlertPanelOptions): AlertPanel {
  const now = opts.now ?? (() => Date.now());
  let queue: AlertItem[] = [];
  let idleText = opts.idleText ?? "";
  let tickTimer = 0;
  const fixedTimers = new Set<number>();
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
    const markSeen = el("button", { type: "button", class: "btn primary" }, "Mark seen");
    markSeen.addEventListener("click", () => {
      opts.onMarkSeen(cur.note.id);
      queue = removeAlert(queue, cur.note.id); // closes at once; the server's note_update confirms
      render();
    });
    fill(element,
      el("div", { class: "alert-head" },
        el("h2", {}, fixed ? "Fixed by the rep" : `Unfixed for ${cur.baseSeconds} s`),
        queue.length > 1 ? el("span", { class: "alert-badge", title: "Alerts waiting" }, `+${queue.length - 1} more`) : null),
      fixed ? null : el("div", { class: "alert-live" }, el("span", { class: "k" }, "UNFIXED FOR"), counter),
      field("REP SAID", c.text),
      field("STORE DATA", c.right_fact),
      fixed ? null : markSeen,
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
    dispose() {
      window.clearInterval(tickTimer);
      tickTimer = 0;
      for (const t of fixedTimers) window.clearTimeout(t);
      fixedTimers.clear();
    },
  };
}
