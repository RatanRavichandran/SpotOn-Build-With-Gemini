import { startReplay, wavSource, type Replay } from "../audio/sources";
import { el, fill, type View } from "../dom";
import type { RouteContext } from "../router";
import { backendProblem, backendUrl, CallSocket } from "../ws";
import { createAlertPanel } from "./alert-panel";
import { pickNoteTurn } from "./turns";
import type { CallInfo, Lang, Mode, Note, NoiseLevel, ServerEvent, Side } from "../types";
import { loadCalls } from "./landing";

const END_MESSAGES: Record<string, string> = {
  user: "The call was ended.",
  cap: "This demo call reached its time limit.",
  disconnect: "The connection to the call was lost.",
  live_failed: "The speech service could not be reached, so the call had to stop.",
  busy: "Spot On is busy right now (call limit reached).",
  error: "Something went wrong on the server and the call stopped.",
  cancelled: "The call stopped.",
};

const CHECKED = { WRONG: "Wrong", PARTLY_RIGHT: "Partly right", AGAINST_RULES: "Against rules", CANT_TELL: "Can't verify" } as const;

/** "Wrong offer", "Against rules: returns", "Can't verify stock". */
export function noteTitle(n: Note): string {
  const kind = n.check.type.toLowerCase().replace("_", " ");
  const verdict = CHECKED[n.check.result as keyof typeof CHECKED] ?? n.check.result;
  return n.check.result === "WRONG" ? `Wrong ${kind}` : `${verdict}: ${kind}`;
}

function mmss(s: number): string {
  return `${String(Math.floor(s / 60)).padStart(2, "0")}:${String(Math.floor(s % 60)).padStart(2, "0")}`;
}

interface Row {
  bubble: HTMLElement;
  text: HTMLElement;
  partial: string;
}

export function renderCall({ root, query }: RouteContext): View {
  const mode = (query.get("mode") ?? "replay") as Mode;
  const lang = (query.get("lang") ?? "en") as Lang;
  const noise = (query.get("noise") ?? "off") as NoiseLevel;
  const scriptId = query.get("script");
  const customerId = query.get("customer") ?? "CUS-001";

  if (mode !== "replay") {
    root.append(
      el("main", { class: "page narrow" },
        el("h1", {}, mode === "talk" ? "Talk as the rep" : "Live call"),
        el("p", { class: "muted" }, "Coming in the next step."),
        el("p", {}, el("a", { href: "/", "data-link": true }, "Back to the start"))),
    );
    return {};
  }

  // Created synchronously, inside the click that navigated here, so the browser lets it play.
  const ctx = new AudioContext();
  let replay: Replay | undefined;
  let socket: CallSocket | undefined;
  let timer = 0;
  let ended = false;
  let customerName = customerId;
  const callId = crypto.randomUUID();

  const title = el("span", { class: "title" }, "Spot On · Call with …");
  const clock = el("span", { class: "clock" }, "00:00");
  const liveDot = el("span", { class: "livedot" }, "● CONNECTING");
  const chip = el("span", { class: "chip" }, "Connecting");
  const transcript = el("div", { class: "transcript", "aria-live": "polite" });
  const notesCol = el("div", { class: "notes" });
  const empty = el("p", { class: "muted empty" }, "Notes appear here when Spot On catches something.");
  notesCol.append(empty);
  const banner = el("div", { class: "banner hidden", role: "alert" });
  const holdBtn = el("button", { type: "button", class: "btn", disabled: true, title: "Ask mode arrives in Task 12" }, "Hold to ask");
  const endBtn = el("button", { type: "button", class: "btn danger" }, "End call");
  const managerLink = el("a", { class: "btn", href: `/manager/${callId}`, target: "_blank", rel: "noopener" }, "Open manager view");
  const alertPanel = createAlertPanel({
    variant: "slide",
    audio: ctx,
    onMarkSeen: (id) => socket?.send({ type: "mark_seen", note_id: id }) ?? false,
  });
  const startOverlay = el("div", { class: "overlay hidden" },
    el("button", { type: "button", class: "btn primary big" }, "Click to start the call"));

  root.append(
    el("main", { class: "call" },
      el("header", { class: "call-head" }, title, clock, liveDot, chip),
      banner,
      el("div", { class: "cols" },
        el("section", { class: "col" }, el("h2", {}, "Transcript"), transcript),
        el("section", { class: "col" }, el("h2", {}, "Notes"), notesCol)),
      el("footer", { class: "call-foot" }, el("span", { class: "foot-left" }, holdBtn, managerLink), endBtn),
      alertPanel.element,
      startOverlay),
  );

  // ---- state ----
  const rows = new Map<string, Row>();
  const cards = new Map<string, { card: HTMLElement; turnId: string | null }>();
  const reconnecting = new Set<string>();
  let lastClosedRep: string | null = null;
  let lastRep: string | null = null;
  let t0 = 0;
  let wentLive = false;

  const tickClock = () => (clock.textContent = mmss((Date.now() - t0) / 1000));

  const setChip = () => {
    if (ended) return;
    chip.textContent = reconnecting.size ? `Reconnecting ${[...reconnecting].join(" + ")} audio…` : "Connected";
    chip.className = reconnecting.size ? "chip warn" : "chip ok";
  };

  const rowFor = (side: Side, id: string): Row => {
    let row = rows.get(id);
    if (!row) {
      const text = el("span", {});
      const bubble = el("div", { class: `bubble ${side} partial` }, el("span", { class: "who" }, side === "rep" ? "Rep" : "Customer"), text);
      row = { bubble, text, partial: "" };
      rows.set(id, row);
      const stick = transcript.scrollTop + transcript.clientHeight >= transcript.scrollHeight - 40;
      transcript.append(bubble);
      if (stick) transcript.scrollTop = transcript.scrollHeight;
    }
    return row;
  };

  const onTranscript = (ev: Extract<ServerEvent, { type: "transcript" }>) => {
    const row = rowFor(ev.side, ev.turn_id);
    if (ev.side === "rep") lastRep = ev.turn_id;
    if (ev.final) {
      // The final text of a turn that merged with a held one carries only the new words.
      row.text.textContent = ev.text;
      row.bubble.classList.remove("partial");
      if (!ev.text) row.bubble.remove();
    } else {
      row.partial = `${row.partial} ${ev.text}`.trim(); // partial events are fragments, not the full text
      row.text.textContent = row.partial;
    }
  };

  const colorBubble = (turnId: string | null, color: string) => {
    const row = turnId ? rows.get(turnId) : undefined;
    if (row) row.bubble.dataset.note = color;
  };

  const onNote = (note: Note, alerted = false) => {
    let entry = cards.get(note.id);
    if (!entry) {
      // Tie the card to the turn its statement came from (falls back to the rep's latest turn).
      entry = { card: el("article", {}), turnId: pickNoteTurn(note.turn_id, rows, lastClosedRep, lastRep) };
      cards.set(note.id, entry);
      empty.remove();
      notesCol.prepend(entry.card);
    }
    const c = note.check;
    const field = (label: string, value: string | null | undefined, cls = "") =>
      value ? el("div", { class: `field-row ${cls}` }, el("span", { class: "k" }, label), el("span", { class: "v" }, value)) : null;
    const src = c.sources[0];
    entry.card.className = `note ${note.color} ${note.status}${alerted ? " alerted" : ""}`;
    fill(entry.card,
      el("div", { class: "note-top" },
        el("h3", {}, noteTitle(note)),
        el("span", { class: "latency", title: "From the end of the sentence to this note" }, `${(note.latency_ms / 1000).toFixed(1)} s`)),
      field("REP SAID", c.text),
      field("STORE DATA", c.right_fact),
      field("SAY THIS", c.say_this, "say"),
      src ? el("div", { class: "source" }, `Source: ${src.from} · ${src.record}`) : null,
      alerted ? el("div", { class: "tag alert" }, "Manager alerted: still unfixed") : null,
      note.status === "fixed" ? el("div", { class: "tag" }, "Fixed") : null,
      note.status === "seen" ? el("div", { class: "tag" }, "Seen by manager") : null,
    );
    colorBubble(entry.turnId, note.color);
  };

  const notesById = new Map<string, Note>();

  const onEvent = (ev: ServerEvent) => {
    switch (ev.type) {
      case "transcript":
        onTranscript(ev);
        break;
      case "turn_closed": {
        const row = rows.get(ev.turn_id);
        if (row) {
          row.bubble.classList.remove("partial");
        }
        if (ev.side === "rep") lastClosedRep = ev.turn_id;
        break;
      }
      case "note":
        notesById.set(ev.note.id, ev.note);
        onNote(ev.note);
        break;
      case "note_update": {
        const n = notesById.get(ev.note_id);
        if (!n) break;
        n.status = ev.status;
        if (ev.status === "fixed") n.color = "green";
        onNote(n);
        alertPanel.update(ev.note_id, ev.status);
        break;
      }
      case "alert":
        notesById.set(ev.note.id, ev.note);
        onNote(ev.note, true);
        alertPanel.add(ev.note, ev.unfixed_s);
        break;
      case "status":
        onStatus(ev);
        break;
      case "summary":
        break; // the after-call screen (Task 13) takes this over
    }
  };

  const showEnded = (message: string, reason: string | null) => {
    if (ended) return;
    ended = true;
    alertPanel.setConnected(false);
    window.clearInterval(timer);
    replay?.stop();
    liveDot.textContent = "● ENDED";
    liveDot.className = "livedot off";
    chip.textContent = "Ended";
    chip.className = "chip off";
    endBtn.disabled = true;
    const demoUrl = import.meta.env.VITE_DEMO_VIDEO_URL;
    banner.className = "banner";
    fill(banner,
      el("strong", {}, message),
      reason === "busy"
        ? el("span", {}, demoUrl ? " Watch the recorded demo video instead: " : " Try again in a few minutes, or watch the recorded demo video.")
        : null,
      reason === "busy" && demoUrl ? el("a", { href: demoUrl, target: "_blank", rel: "noopener" }, "demo video") : null,
      " ",
      el("a", { class: "btn", href: "/", "data-link": true }, "Back to the start"),
    );
    if (ctx.state !== "closed") void ctx.close();
  };

  const onStatus = (ev: Extract<ServerEvent, { type: "status" }>) => {
    if (ev.state === "ended") {
      showEnded(END_MESSAGES[ev.reason ?? ""] ?? `The call ended (${ev.reason ?? "unknown reason"}).`, ev.reason);
      return;
    }
    if (ev.state === "reconnecting") {
      if (ev.reason) reconnecting.add(ev.reason);
    } else if (ev.reason) {
      reconnecting.delete(ev.reason);
    } else if (!t0) {
      wentLive = true;
      t0 = Date.now();
      timer = window.setInterval(tickClock, 1000);
    }
    liveDot.textContent = "● LIVE";
    liveDot.className = "livedot";
    setChip();
  };

  // ---- connect and play ----
  const url = backendUrl(callId);
  const problem = backendProblem(url, location.protocol);
  if (problem) {
    showEnded(problem, null);
    return { dispose: () => void (ended = true) };
  }
  try {
    socket = new CallSocket(url);
  } catch (e) {
    showEnded(`Could not open the connection: ${e instanceof Error ? e.message : String(e)}`, null);
    return { dispose: () => void (ended = true) };
  }
  const sock = socket;
  for (const type of ["transcript", "turn_closed", "note", "note_update", "alert", "status", "summary"] as const) {
    sock.on(type, onEvent);
  }
  sock.on("close", (ev) => {
    // Browsers report a rejected handshake (wrong ALLOWED_ORIGIN, server down) as 1006, not 1008.
    const msg = ev.code === 1008 || !wentLive
      ? "Could not connect to the Spot On server. Check that VITE_BACKEND_URL is right and that the backend's ALLOWED_ORIGIN is this site's origin."
      : "Lost the connection to the Spot On server.";
    showEnded(msg, null);
  });

  endBtn.addEventListener("click", () => {
    socket?.send({ type: "end" });
    replay?.stop(); // the server answers with status "ended"
    endBtn.disabled = true;
  });

  const run = async () => {
    const entry: CallInfo | undefined = (await loadCalls().catch(() => [])).find((c) => c.id === scriptId);
    customerName = entry?.customer_name ?? customerId;
    title.textContent = `Spot On · Call with ${customerName}`;
    if (!entry || !scriptId) throw new Error(`Unknown call script "${scriptId}"`);
    const base = `/calls/${scriptId}`;
    const [rep, customer] = await Promise.all([wavSource(ctx, `${base}/rep.wav`), wavSource(ctx, `${base}/customer.wav`)]);
    await sock.opened();
    if (ctx.state !== "running") {
      // Opened by URL (no click on this page yet): browsers keep audio suspended until a gesture.
      startOverlay.classList.remove("hidden");
      await new Promise<void>((go) => startOverlay.querySelector("button")!.addEventListener("click", () => go(), { once: true }));
      startOverlay.classList.add("hidden");
      await ctx.resume();
    }
    sock.start({ type: "start", mode: "replay", script_id: scriptId, customer_id: customerId, lang, noise });
    replay = startReplay(ctx, [{ channel: 0, clip: rep }, { channel: 1, clip: customer }], (ch, pcm) => sock.sendAudio(ch, pcm));
    await replay.done;
    if (!ended) {
      banner.className = "banner info";
      banner.replaceChildren("The recording has finished playing. Notes still being checked may arrive; press End call when you are done.");
    }
  };

  run().catch((e: unknown) => {
    if (!ended) showEnded(e instanceof Error ? e.message : String(e), null);
  });

  return {
    dispose() {
      ended = true;
      window.clearInterval(timer);
      alertPanel.dispose();
      replay?.stop();
      socket?.close();
      if (ctx.state !== "closed") void ctx.close();
    },
  };
}
