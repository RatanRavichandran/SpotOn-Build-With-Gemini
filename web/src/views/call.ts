import { liveCaptureSupport, micErrorMessage, micSupport, tabAudioMissingMessage, tabErrorMessage } from "../audio/capture";
import {
  micSource, NoTabAudioError, NotBrowserTabError, startReplay, tabSource, wavSource, type Capture, type Replay, type WavClip,
} from "../audio/sources";
import { el, fill, type View } from "../dom";
import { loadNoise, noisyClip, noisyFrames, SNR_DB } from "../audio/noise";
import type { RouteContext } from "../router";
import { actionUrl, backendProblem, backendUrl, CallSocket } from "../ws";
import { createAlertPanel } from "./alert-panel";
import { advance, currentView, initTalk, parseScript, type TalkEffect, type TalkEvent, type TalkScript, type TalkState } from "./talk-steps";
import { pickNoteTurn } from "./turns";
import type { CallInfo, Lang, Mode, Note, NoiseLevel, ServerEvent, Side } from "../types";
import { loadCalls } from "./landing";
import { renderSummary } from "./summary";
import { listSamples, storedUpload } from "../kb";
import { qaDrawer } from "./kb-qa";
import { statusIcon } from "./status-icon";

const END_MESSAGES: Record<string, string> = {
  user: "The call was ended.",
  cap: "This demo call reached its time limit.",
  disconnect: "The connection to the call was lost.",
  live_failed: "The speech service could not be reached, so the call had to stop.",
  busy: "Spot On is busy right now (call limit reached).",
  rate_limited: "You have used the hourly call allowance that each visitor gets.",
  kb_unavailable: "That document is no longer available (documents are deleted after 24 hours). Choose or upload one again.",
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

/** How long the "checking" shimmer may run when a turn produces no note (most correct turns do not). */
const CHECKING_MAX_MS = 6000;

const PRIVACY =
  "Spot On transcribes your speech for live checks and keeps the transcript for the post-call summary. Spot On does not store audio or include your statement text in analytics.";
const HEADPHONES =
  "Use headphones: the customer's voice plays on your speakers, and a microphone can pick it up and confuse the checks.";

function mmss(s: number): string {
  return `${String(Math.floor(s / 60)).padStart(2, "0")}:${String(Math.floor(s % 60)).padStart(2, "0")}`;
}

/** An error whose message is already written for the person using the app. */
class UserFacingError extends Error {}

function liveSupport() {
  const mic = micSupport(navigator);
  return mic.ok ? liveCaptureSupport(navigator.userAgent, navigator) : mic;
}

interface Row {
  bubble: HTMLElement;
  text: HTMLElement;
  partial: string;
}

interface AskTurn {
  phase: "holding" | "answering" | "cancelled" | "finishing";
  playback: AudioContext;
  nextAudioAt: number;
  lastSource?: AudioBufferSourceNode;
  capture?: Capture;
  startup: AbortController;
}

/** "Source: FamilySpan guide · page 2" for a document, "Source: offers · OFF-12" for the store. */
export function sourceLine(src: { from: string; record: string }, docTitle: string): string {
  if (src.from === "document" && /^p\d+$/.test(src.record)) {
    return `Source: ${docTitle || "your document"} · page ${src.record.slice(1)}`;
  }
  return `Source: ${src.from} · ${src.record}`;
}

export function renderCall({ root, query }: RouteContext): View {
  const mode = (query.get("mode") ?? "replay") as Mode;
  const lang = (query.get("lang") ?? "en") as Lang;
  const noiseParam = query.get("noise") ?? "off";
  const noise: NoiseLevel = noiseParam === "busy" || noiseParam === "very_busy" ? noiseParam : "off";
  const scriptId = query.get("script");
  const customerId = query.get("customer") ?? "CUS-001";

  if (mode !== "replay" && mode !== "talk" && mode !== "live" && mode !== "kb") {
    root.append(
      el("main", { class: "page narrow" },
        el("h1", {}, "Unknown call mode"),
        el("p", { class: "muted" }, "Choose how to start the call from the start page."),
        el("p", {}, el("a", { href: "/", "data-link": true }, "Back to the start"))),
    );
    return {};
  }
  const interactive = mode !== "replay"; // talk and live need the mic (and the tab) first
  const talkScriptId = scriptId ?? (lang === "hi-en" ? "talk-hi" : "talk-en");
  // A document call: `doc=upload` is this tab's own upload (its key is in sessionStorage, not the URL),
  // `doc=sample-...` is a shared sample. The AI customer replaces the scripted one.
  const docParam = query.get("doc") ?? "";
  const upload = mode === "kb" && docParam === "upload" ? storedUpload() : null;
  const kbId = mode === "kb" ? (upload?.kb_id ?? (docParam.startsWith("sample-") ? docParam : "")) : "";
  let docTitle = upload?.title ?? query.get("t") ?? "";

  // Replay starts on navigation. Interactive calls create their context on each start attempt.
  let ctx: AudioContext;
  if (!interactive) ctx = new AudioContext();
  let replay: Replay | undefined;
  let socket: CallSocket | undefined;
  let timer = 0;
  let ended = false;
  let ending = false;
  let captureStartup: AbortController | undefined;
  let customerName = customerId;
  const captures: Capture[] = []; // microphone / tab capture, all released on every exit path
  let streaming = false; // mic and tab frames are only sent between the start message and the end
  let repMic: Capture | undefined;
  let ask: AskTurn | undefined;
  let askInput: "space" | number | null = null; // the gesture can outlast the provider session
  const askListeners = new AbortController();
  const approvalRequests = new AbortController();
  let clipPlay: Replay | undefined;
  let clipId = 0;
  const callId = crypto.randomUUID();

  const title = el("span", { class: "title" },
    mode === "kb" ? "Spot On · Your document" : mode === "talk" ? "Spot On · Talk as the rep" : mode === "live" ? "Spot On · Live call" : "Spot On · Call with …");
  const clock = el("span", { class: "clock" }, "00:00");
  const liveDot = el("span", { class: "livedot" }, "● CONNECTING");
  const chip = el("span", { class: "chip" }, "Connecting");
  const transcript = el("div", { class: "transcript", "aria-live": "polite" });
  const notesCol = el("div", { class: "notes" });
  const empty = el("p", { class: "muted empty" }, "Notes appear here when Spot On catches something.");
  notesCol.append(empty);
  const banner = el("div", { class: "banner hidden", role: "alert" });
  const summaryStatus = el("p", { class: "hidden", role: "status" });
  const holdBtn = el("button", {
    type: "button", class: "btn hold-ask", disabled: true,
    title: "Hold this button or the Space bar to ask", "aria-keyshortcuts": "Space", "aria-pressed": "false",
  }, "Hold to ask");
  const askStatus = el("span", { class: "ask-status" });
  const askText = el("p", { class: "ask-text" });
  const askPanel = el("section", { class: "ask-panel hidden", "aria-live": "polite" },
    el("strong", {}, el("span", { "aria-hidden": "true" }, "🎧 "), "Only you hear this"), askStatus, askText);
  const endBtn = el("button", { type: "button", class: "btn danger", disabled: true }, "End call");
  const skipBtn = el("button", { type: "button", class: "btn", disabled: true, title: "Move on to the next customer line" }, "Skip");
  const scriptPanel = el("section", { class: `script-panel${mode === "talk" ? "" : " hidden"}`, "aria-live": "polite" });
  const hintBar = el("p", { class: `notice small${interactive ? "" : " hidden"}` },
    mode === "live" ? "Use headphones. Before holding to ask, mute your microphone in the separate meeting." : HEADPHONES,
    " ", PRIVACY);
  const qaSlot = el("span", { class: mode === "kb" ? "kb-call-qa" : "hidden" }); // questions with correct answers
  if (mode === "kb") {
    const show = (qa: import("../kb").KbQa[] | undefined) => { if (qa?.length) qaSlot.replaceChildren(qaDrawer(qa)); };
    if (upload) show(upload.qa);
    else listSamples().then((all) => show(all.find((s) => s.kb_id === kbId)?.qa), () => {});
  }
  const setupCard = el("div", { class: "setup-card" });
  const setupOverlay = el("div", { class: `overlay${interactive ? "" : " hidden"}` }, setupCard);
  const managerLink = el("a", { class: "btn", href: `/manager/${callId}`, target: "_blank", rel: "noopener" }, "Open manager view");
  const alertPanel = createAlertPanel({
    variant: "slide",
    get audio() { return ctx; },
    onMarkSeen: (id) => socket?.send({ type: "mark_seen", note_id: id }) ?? false,
  });
  const startOverlay = el("div", { class: "overlay hidden" },
    el("button", { type: "button", class: "btn primary big" }, "Click to start the call"));

  root.append(
    el("main", { class: "call" },
      el("header", { class: "call-head" }, title, mode === "replay" && SNR_DB[noise] ? el("span", { class: "chip warn noise-chip" }, `Store-floor noise: ${noise === "busy" ? "busy" : "very busy"} (${SNR_DB[noise]} dB)`) : null, qaSlot, clock, liveDot, chip),
      banner,
      summaryStatus,
      hintBar,
      scriptPanel,
      el("div", { class: "cols" },
        el("section", { class: "col" }, el("h2", {}, "Transcript"), transcript),
        el("section", { class: "col" }, el("h2", { class: "notes-head" }, "Notes"), notesCol)),
      askPanel,
      el("footer", { class: "call-foot" }, el("span", { class: "foot-left" }, holdBtn, mode === "talk" ? skipBtn : null, managerLink), endBtn),
      alertPanel.element,
      startOverlay,
      setupOverlay),
  );

  // ---- motion state on the call root (the CSS only animates it when reduced motion is off) ----
  const callMain = root.querySelector<HTMLElement>("main.call")!;
  let checkingTimer = 0;
  /** A rep turn is being checked: on from the turn closing until a note arrives, or a few seconds when none does. */
  const setChecking = (on: boolean) => {
    window.clearTimeout(checkingTimer);
    callMain.classList.toggle("is-checking", on);
    if (on) checkingTimer = window.setTimeout(() => callMain.classList.remove("is-checking"), CHECKING_MAX_MS);
  };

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

  // ---- private press-to-talk audio, independent of call audio and transcripts ----
  function releaseAskMic(turn: AskTurn): void {
    turn.startup.abort();
    turn.capture?.stop();
    turn.capture = undefined;
  }

  function releaseAskGesture(): void {
    if (askInput === null) return;
    askInput = null;
    holdBtn.setAttribute("aria-pressed", "false");
    if (!ask) repMic?.resetFrames?.();
  }

  function stopAskPlayback(turn: AskTurn): void {
    turn.lastSource = undefined;
    if (turn.playback.state !== "closed") void turn.playback.close().catch(() => {});
    replay?.setVolume(1);
  }

  function finishAsk(turn: AskTurn): void {
    releaseAskMic(turn);
    stopAskPlayback(turn);
    ask = undefined;
    if (askInput === null) repMic?.resetFrames?.(); // discard any partly filled frame from the private turn
  }

  function cancelAsk(message = "", keepGesture = false): void {
    const turn = ask;
    const held = askInput !== null;
    if (!keepGesture) releaseAskGesture();
    if (!turn) {
      if (held) socket?.send({ type: "ask_end", cancel: true });
      return;
    }
    if (turn.phase === "cancelled") return;
    if (turn.phase === "finishing" || !socket?.send({ type: "ask_end", cancel: true })) {
      finishAsk(turn);
    } else {
      turn.phase = "cancelled"; // ignore in-flight output until the server acknowledges the cancel
      releaseAskMic(turn);
      stopAskPlayback(turn);
    }
    askText.textContent = "";
    askStatus.textContent = message;
    askPanel.classList.toggle("hidden", !message);
  }

  function startAsk(input: "space" | number): boolean {
    if (holdBtn.disabled || ask || askInput !== null || !socket) return false;
    askInput = input;
    repMic?.resetFrames?.();
    holdBtn.setAttribute("aria-pressed", "true");
    askPanel.classList.remove("hidden");
    askText.textContent = "";
    let playback: AudioContext;
    try {
      playback = new AudioContext();
    } catch {
      askStatus.textContent = "Could not start private audio.";
      return true;
    }
    if (!socket.send({ type: "ask_start" })) {
      void playback.close().catch(() => {});
      askStatus.textContent = "The call is disconnected.";
      return true;
    }
    const turn: AskTurn = { phase: "holding", playback, nextAudioAt: 0, startup: new AbortController() };
    ask = turn;
    replay?.setVolume(0.2);
    askStatus.textContent = interactive ? "Listening…" : "Opening microphone…";
    void playback.resume().catch(() => {
      if (ask === turn) cancelAsk("Could not play the private answer.", true);
    });
    if (!interactive) {
      void micSource(ctx, (pcm) => {
        if (ask === turn && turn.phase === "holding") socket?.sendAudio(2, pcm);
      }, turn.startup.signal).then((capture) => {
        if (ask !== turn || turn.phase !== "holding") return capture.stop();
        turn.capture = capture;
        askStatus.textContent = "Listening…";
      }, (error: unknown) => {
        if (ask === turn && turn.phase === "holding") cancelAsk(micErrorMessage(error), true);
      });
    }
    return true;
  }

  function endAsk(input: "space" | number): void {
    if (askInput !== input) return;
    releaseAskGesture();
    if (!ask) {
      socket?.send({ type: "ask_end" });
      return;
    }
    if (ask.phase === "cancelled") return;
    ask.phase = "answering";
    releaseAskMic(ask);
    if (socket?.send({ type: "ask_end" })) askStatus.textContent = "Getting an answer…";
    else cancelAsk("The call is disconnected.");
  }

  function onAskAudio(pcm: ArrayBuffer): void {
    const turn = ask;
    if (!turn || turn.phase !== "answering") return;
    const audio = turn.playback;
    const view = new DataView(pcm);
    const buffer = audio.createBuffer(1, pcm.byteLength / 2, 24000);
    const samples = buffer.getChannelData(0);
    for (let i = 0; i < samples.length; i++) samples[i] = view.getInt16(i * 2, true) / 32768;
    const source = audio.createBufferSource();
    source.buffer = buffer;
    source.connect(audio.destination);
    source.onended = () => {
      if (ask !== turn || turn.lastSource !== source) return;
      turn.lastSource = undefined;
      if (turn.phase === "finishing") {
        askStatus.textContent = "";
        finishAsk(turn);
      }
    };
    turn.lastSource = source;
    const start = Math.max(audio.currentTime, turn.nextAudioAt);
    source.start(start);
    turn.nextAudioAt = start + buffer.duration;
    askStatus.textContent = "Playing answer…";
  }

  // ---- the AI customer of a document call: its voice arrives as 24 kHz PCM frames ----
  let customerNextAt = 0;
  const customerSources = new Set<AudioBufferSourceNode>();
  function playCustomer(pcm: ArrayBuffer): void {
    if (ended || !ctx) return;
    const view = new DataView(pcm);
    const buffer = ctx.createBuffer(1, pcm.byteLength / 2, 24000);
    const samples = buffer.getChannelData(0);
    for (let i = 0; i < samples.length; i++) samples[i] = view.getInt16(i * 2, true) / 32768;
    const source = ctx.createBufferSource();
    source.buffer = buffer;
    source.connect(ctx.destination);
    source.onended = () => {
      customerSources.delete(source);
      callMain.classList.toggle("is-customer-speaking", customerSources.size > 0);
    };
    customerSources.add(source);
    callMain.classList.add("is-customer-speaking");
    const start = Math.max(ctx.currentTime, customerNextAt);
    source.start(start);
    customerNextAt = start + buffer.duration;
  }
  function stopCustomer(): void {
    for (const s of customerSources) {
      try { s.stop(); } catch { /* already stopped */ }
    }
    customerSources.clear();
    customerNextAt = 0;
    callMain.classList.remove("is-customer-speaking");
  }
  const onCustomer = (ev: Extract<ServerEvent, { type: "customer" }>) => {
    if (ev.state === "interrupted") stopCustomer();
    else if (ev.state === "unavailable") {
      banner.className = "banner info";
      fill(banner,
        el("strong", {}, "The AI customer could not start. "),
        "Read these questions aloud yourself, one at a time, and Spot On still checks your answers:",
        el("ol", { class: "questions" }, ...(ev.questions ?? []).map((q) => el("li", {}, q))));
    }
  };

  function onRepFrame(pcm: Int16Array): void {
    if (!streaming) return;
    if (ask?.phase === "holding") socket?.sendAudio(2, pcm);
    else if (!ask && askInput === null) socket?.sendAudio(0, pcm);
  }

  holdBtn.addEventListener("pointerdown", (ev) => {
    if (ev.button === 0 && startAsk(ev.pointerId)) holdBtn.setPointerCapture(ev.pointerId);
  });
  holdBtn.addEventListener("pointerup", (ev) => endAsk(ev.pointerId));
  function cancelPointer(ev: PointerEvent): void {
    if (askInput === ev.pointerId) cancelAsk();
  }
  holdBtn.addEventListener("pointercancel", cancelPointer);
  holdBtn.addEventListener("lostpointercapture", cancelPointer);
  holdBtn.addEventListener("contextmenu", (ev) => ev.preventDefault());
  const askListenerOptions = { signal: askListeners.signal };
  window.addEventListener("keydown", (ev) => {
    if (ev.code !== "Space" || ev.ctrlKey || ev.altKey || ev.metaKey || ev.defaultPrevented) return;
    if (ev.target !== holdBtn && ev.target instanceof HTMLElement &&
        (ev.target.isContentEditable || ev.target.closest("button, a, input, textarea, select"))) return;
    if (askInput === "space" || (!ev.repeat && startAsk("space"))) ev.preventDefault();
  }, askListenerOptions);
  window.addEventListener("keyup", (ev) => {
    if (ev.code === "Space" && askInput === "space") {
      ev.preventDefault();
      endAsk("space");
    }
  }, askListenerOptions);
  window.addEventListener("blur", () => cancelAsk(), askListenerOptions);
  document.addEventListener("visibilitychange", () => {
    if (document.hidden) cancelAsk();
  }, askListenerOptions);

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
    if (!ev.final && !ev.text) {
      // "The rep started talking": hold their place in the transcript until the words arrive.
      if (!row.partial) {
        row.text.textContent = "…";
        window.setTimeout(() => {
          if (!row.partial && row.bubble.classList.contains("partial")) {
            row.bubble.remove();
            rows.delete(ev.turn_id);
          }
        }, 6000);
      }
      return;
    }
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
        statusIcon(note.color),
        el("h3", {}, noteTitle(note)),
        el("span", { class: "latency", title: "From the end of the sentence to this note" }, `${(note.latency_ms / 1000).toFixed(1)} s`)),
      field("REP SAID", c.text),
      field(mode === "kb" ? "DOCUMENT SAYS" : "STORE DATA", c.right_fact),
      field("SAY THIS", c.say_this, "say"),
      src ? el("div", { class: "source" }, sourceLine(src, docTitle)) : null,
      src && src.from === "document" && src.value ? el("blockquote", { class: "quote" }, `“${src.value}”`) : null,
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
        if (ev.side === "rep") {
          lastClosedRep = ev.turn_id;
          if (!ended) setChecking(true);
          dispatch({ type: "rep_turn_closed" });
        }
        break;
      }
      case "note":
        setChecking(false);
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
        setChecking(false);
        notesById.set(ev.note.id, ev.note);
        onNote(ev.note, true);
        alertPanel.add(ev.note, ev.unfixed_s);
        break;
      case "ask_transcript":
        if (ask?.phase === "answering") askText.append(ev.text);
        break;
      case "customer":
        onCustomer(ev);
        break;
      case "ask_done":
        if (!ask) break;
        if (ask.phase === "answering" && ev.reason === "complete" && ask.lastSource) {
          ask.phase = "finishing";
        } else {
          if (ask.phase !== "cancelled") {
            askStatus.textContent = ev.reason === "empty" ? "Hold the button while you speak."
              : ev.reason === "timeout" ? "The question timed out. Try again."
              : ev.reason === "error" ? "Could not get a private answer. Try again." : "";
          }
          finishAsk(ask);
        }
        break;
      case "status":
        onStatus(ev);
        break;
      case "summary": {
        const action = ev.action;
        const view = renderSummary(ev.summary, action ? async (kind, body) => {
          const response = await fetch(actionUrl(action.call_id, kind), {
            method: "POST",
            headers: { "Content-Type": "application/json", Authorization: `Bearer ${action.token}` },
            body: JSON.stringify({ body }),
            signal: approvalRequests.signal,
          });
          if (!response.ok) throw new Error("Draft was not saved");
        } : undefined);
        root.replaceChildren(view);
        const heading = view.querySelector("h1")!;
        heading.tabIndex = -1;
        heading.focus();
        break;
      }
    }
  };

  const showEnded = (message: string, reason: string | null) => {
    if (ended) return;
    ended = true;
    askListeners.abort();
    alertPanel.setConnected(false);
    window.clearInterval(timer);
    replay?.stop();
    releaseAudio();
    liveDot.textContent = "● ENDED";
    liveDot.className = "livedot off";
    setChecking(false);
    callMain.classList.remove("is-rep-live", "is-customer-speaking");
    chip.textContent = "Ended";
    chip.className = "chip off";
    endBtn.disabled = true;
    skipBtn.disabled = true;
    setupOverlay.classList.add("hidden");
    const demoUrl = import.meta.env.VITE_DEMO_VIDEO_URL;
    banner.className = "banner";
    fill(banner,
      el("strong", {}, message),
      reason === "busy" || reason === "rate_limited"
        ? el("span", {}, demoUrl ? " The recorded demo shows the whole thing." : " Try again later, or watch the recorded demo video.")
        : null,
      (reason === "busy" || reason === "rate_limited") && demoUrl
        ? el("p", { class: "demo-video" },
            el("a", { class: "btn primary big", href: demoUrl, target: "_blank", rel: "noopener" }, "Watch the recorded demo video"))
        : null,
      " ",
      el("a", { class: "btn", href: "/", "data-link": true }, "Back to the start"),
    );
    closeAudioContext();
  };

  const onStatus = (ev: Extract<ServerEvent, { type: "status" }>) => {
    if (ev.state === "ended") {
      const wait = ev.reason === "rate_limited" && ev.retry_after_min ? ` You can call again in about ${ev.retry_after_min} minutes.` : "";
      showEnded((END_MESSAGES[ev.reason ?? ""] ?? `The call ended (${ev.reason ?? "unknown reason"}).`) + wait, ev.reason);
      if (ev.reason !== "busy" && ev.reason !== "rate_limited") {
        summaryStatus.className = "muted";
        summaryStatus.textContent = "Preparing the call summary…";
      }
      return;
    }
    if (ending || ended) return;
    if (ev.state === "reconnecting") {
      if (ev.reason) reconnecting.add(ev.reason);
    } else if (ev.reason) {
      reconnecting.delete(ev.reason);
    } else if (!t0) {
      wentLive = true;
      holdBtn.disabled = false;
      t0 = Date.now();
      timer = window.setInterval(tickClock, 1000);
    }
    liveDot.textContent = "● LIVE";
    liveDot.className = "livedot";
    callMain.classList.toggle("is-rep-live", interactive); // the rep's microphone is open in talk, document and live calls
    setChip();
  };

  // ---- talk-as-rep step engine (pure state machine in talk-steps.ts) ----
  let talk: TalkState | undefined;
  let talkClips: Array<WavClip | undefined> = [];

  const renderScript = () => {
    if (!talk) return;
    const v = currentView(talk);
    if (v.done) {
      fill(scriptPanel,
        el("h2", {}, "Script complete"),
        el("p", { class: "prompt" }, "That was the last line. Press End call when you are ready to finish."),
        ended ? null : el("button", { type: "button", class: "btn danger" }, "End call"));
      scriptPanel.querySelector("button")?.addEventListener("click", () => endCall());
      skipBtn.disabled = true;
      return;
    }
    fill(scriptPanel,
      el("h2", {}, "Read this (or say anything)"),
      v.caption ? el("p", { class: "customer-line" }, el("span", { class: "who" }, "Customer says: "), `"${v.caption}"`) : null,
      el("p", { class: "prompt" }, v.prompt ?? "Say whatever you like, then wait for the customer."),
      el("p", { class: "step-meta" },
        `Step ${v.position} of ${v.total}`,
        v.planted
          ? el("span", { class: "planted", title: "This line contains a deliberate mistake for Spot On to catch" },
              el("span", { class: "dot" }), `planted mistake: ${v.planted}`)
          : null));
  };

  const runEffects = (effects: TalkEffect[]) => {
    for (const e of effects) {
      if (e.type === "stop_clip") {
        clipPlay?.stop();
        clipPlay = undefined;
      } else if (socket && talkClips[e.index]) {
        const clip = talkClips[e.index]!;
        // The customer clip is both played on the speakers and streamed as channel 1.
        const id = ++clipId;
        const sock = socket;
        const r = startReplay(ctx, [{ channel: 1, clip }], (ch, pcm) => streaming && sock.sendAudio(ch, pcm));
        clipPlay = r;
        void r.done.then(() => {
          if (id === clipId && !ended) dispatch({ type: "clip_ended" });
        });
      }
    }
  };

  function dispatch(event: TalkEvent): void {
    if (!talk || !streaming || ended) return;
    const r = advance(talk, event);
    talk = r.state;
    runEffects(r.effects);
    renderScript();
  }
  skipBtn.addEventListener("click", () => dispatch({ type: "skip" }));

  /** Stops every microphone/tab track, the customer clip and the pacing timers. Safe to call twice. */
  function releaseAudio(): void {
    streaming = false;
    holdBtn.disabled = true;
    releaseAskGesture();
    if (ask) finishAsk(ask);
    askPanel.classList.add("hidden");
    askText.textContent = "";
    captureStartup?.abort();
    stopCustomer();
    clipId++;
    clipPlay?.stop();
    clipPlay = undefined;
    for (const c of captures.splice(0)) c.stop();
    repMic = undefined;
  }

  function closeAudioContext(): void {
    if (ctx && ctx.state !== "closed") void ctx.close();
  }

  // ---- connect ----
  const connect = (): CallSocket | null => {
    const url = backendUrl(callId);
    const problem = backendProblem(url, location.protocol);
    if (problem) {
      showEnded(problem, null);
      return null;
    }
    let sock: CallSocket;
    try {
      sock = new CallSocket(url);
    } catch (e) {
      showEnded(`Could not open the connection: ${e instanceof Error ? e.message : String(e)}`, null);
      return null;
    }
    socket = sock;
    for (const type of ["transcript", "turn_closed", "note", "note_update", "alert", "status", "summary", "ask_transcript", "ask_done", "customer"] as const) {
      sock.on(type, (event) => { if (socket === sock) onEvent(event); });
    }
    sock.on("ask_audio", ({ pcm }) => { if (socket === sock) onAskAudio(pcm); });
    sock.on("customer_audio", ({ pcm }) => { if (socket === sock) playCustomer(pcm); });
    sock.on("close", (ev) => {
      if (socket !== sock) return;
      if (ended && summaryStatus.textContent) summaryStatus.textContent = "The call summary is unavailable.";
      // Browsers report a rejected handshake (wrong ALLOWED_ORIGIN, server down) as 1006, not 1008.
      const msg = ev.code === 1008 || !wentLive
        ? "Could not connect to the Spot On server. Check that VITE_BACKEND_URL is right and that the backend's ALLOWED_ORIGIN is this site's origin."
        : "Lost the connection to the Spot On server.";
      showEnded(msg, null);
    });
    return sock;
  };

  function endCall(): void {
    if (ending || ended) return;
    ending = true;
    socket?.send({ type: "end" });
    window.clearInterval(timer);
    replay?.stop(); // the server answers with status "ended"
    releaseAudio();
    closeAudioContext();
    endBtn.disabled = true;
    skipBtn.disabled = true;
  }
  endBtn.addEventListener("click", endCall);

  const run = async () => {
    const sock = socket!;
    const entry: CallInfo | undefined = (await loadCalls().catch(() => [])).find((c) => c.id === scriptId);
    customerName = entry?.customer_name ?? customerId;
    title.textContent = `Spot On · Call with ${customerName}`;
    if (!entry || !scriptId) throw new Error(`Unknown call script "${scriptId}"`);
    const base = `/calls/${scriptId}`;
    let [rep, customer] = await Promise.all([wavSource(ctx, `${base}/rep.wav`), wavSource(ctx, `${base}/customer.wav`)]);
    const snr = SNR_DB[noise];
    if (snr !== null && snr !== undefined) {
      // Store-floor noise goes into both streams, so the backend hears what a noisy shop sounds like.
      // The speakers play it once (on the rep's track): mixing it into both would double it.
      const bed = await loadNoise(ctx);
      customer = { buffer: customer.buffer, frames: noisyFrames(customer, bed, snr) };
      rep = noisyClip(ctx, rep, bed, snr);
    }
    await sock.opened();
    if (ctx.state !== "running") {
      // Opened by URL (no click on this page yet): browsers keep audio suspended until a gesture.
      startOverlay.classList.remove("hidden");
      await new Promise<void>((go) => startOverlay.querySelector("button")!.addEventListener("click", () => go(), { once: true }));
      startOverlay.classList.add("hidden");
      await ctx.resume();
    }
    if (ended) return;
    sock.start({ type: "start", mode: "replay", script_id: scriptId, customer_id: customerId, lang, noise });
    endBtn.disabled = false;
    replay = startReplay(ctx, [{ channel: 0, clip: rep }, { channel: 1, clip: customer }], (ch, pcm) => sock.sendAudio(ch, pcm));
    await replay.done;
    if (!ending && !ended) {
      banner.className = "banner info";
      banner.replaceChildren("The recording has finished playing. Notes still being checked may arrive; press End call when you are done.");
    }
  };

  // ---- talk / live: permission step, then devices, then the socket ----
  const setup = (
    heading: string, intro: string, support: ReturnType<typeof micSupport>,
    onGo: (startup: AbortController) => Promise<void>,
  ) => {
    const go = el("button", { type: "button", class: "btn primary big" }, mode === "live" ? "Choose the tab and start" : "Allow microphone and start");
    const msg = el("p", { class: "setup-msg", role: "alert" });
    if (!support.ok) {
      go.disabled = true;
      msg.textContent = support.message;
      msg.className = "setup-msg notice";
    }
    fill(setupCard,
      el("h2", {}, heading),
      el("p", {}, intro),
      el("p", { class: "notice" }, HEADPHONES),
      el("p", { class: "muted small" }, PRIVACY),
      msg,
      el("div", { class: "setup-actions" }, go, el("a", { class: "btn", href: "/", "data-link": true }, "Back to the start")));
    go.addEventListener("click", () => {
      go.disabled = true;
      go.textContent = "Starting…";
      msg.className = "setup-msg";
      msg.textContent = "";
      const attempt = async () => {
        ctx = new AudioContext();
        captureStartup = new AbortController();
        await onGo(captureStartup);
      };
      attempt().catch((e: unknown) => {
        releaseAudio(); // a granted mic or share must not stay open if the call never starts
        closeAudioContext();
        if (ended) return;
        go.disabled = false;
        go.textContent = "Try again";
        msg.className = "setup-msg notice";
        msg.textContent = e instanceof UserFacingError ? e.message : e instanceof Error ? e.message : String(e);
      });
    });
  };

  const beginCall = (sock: CallSocket, script?: TalkScript) => {
    if (ended) return;
    sock.start({
      type: "start", mode, script_id: script ? talkScriptId : null,
      customer_id: script?.customer_id ?? customerId, lang: script?.lang ?? lang, noise,
      ...(mode === "kb" ? { kb_id: kbId } : {}),
    });
    setupOverlay.classList.add("hidden");
    endBtn.disabled = false;
    streaming = true;
  };

  const onTabEnded = () => {
    if (ending || ended) return;
    banner.className = "banner info";
    banner.replaceChildren(
      "Tab sharing stopped, so the customer's audio has ended. Your microphone is still being checked; press End call when you are done.");
  };

  const talkGo = async ({ signal }: AbortController) => {
    await ctx.resume();
    // Fetch the script first: nothing is opened if it is broken.
    let script;
    try {
      const res = await fetch(`/calls/${talkScriptId}/script.json`);
      if (!res.ok) throw new Error(`HTTP ${res.status}`);
      script = parseScript(await res.json());
    } catch (e) {
      throw new UserFacingError(`Could not load the call script: ${e instanceof Error ? e.message : String(e)}`);
    }
    if (ended) return;
    let mic: Capture;
    try {
      mic = await micSource(ctx, onRepFrame, signal);
    } catch (e) {
      throw new UserFacingError(micErrorMessage(e));
    }
    if (ended) return void mic.stop();
    repMic = mic;
    captures.push(mic);
    talkClips = await Promise.all(
      script.steps.map((st) => (st.customer_clip ? wavSource(ctx, st.customer_clip) : Promise.resolve(undefined))));
    if (ended) return;
    const sock = connect();
    if (!sock) return;
    talk = initTalk(script.steps);
    renderScript();
    await sock.opened();
    if (!ended) {
      beginCall(sock, script);
      skipBtn.disabled = false;
      dispatch({ type: "start" });
    }
  };

  // A document call: the microphone, then the socket. The AI customer speaks first, from the server.
  const kbGo = async ({ signal }: AbortController) => {
    await ctx.resume();
    if (!kbId) throw new UserFacingError("There is no document to call about. Go back and choose or upload one.");
    let mic: Capture;
    try {
      mic = await micSource(ctx, onRepFrame, signal);
    } catch (e) {
      throw new UserFacingError(micErrorMessage(e));
    }
    if (ended) return void mic.stop();
    repMic = mic;
    captures.push(mic);
    const sock = connect();
    if (!sock) return;
    await sock.opened();
    if (!ended) beginCall(sock);
  };

  const liveGo = async (startup: AbortController) => {
    const stopped = new UserFacingError("Tab sharing stopped before the call started. Press Try again and share the tab with audio.");
    let sharingStopped = false;
    let signalShareStopped: () => void = () => {};
    const shareStopped = new Promise<void>((resolve) => { signalShareStopped = resolve; });
    let tab: Capture;
    try {
      // Request the share before any await so the picker receives the start click's activation.
      tab = await tabSource(ctx, (pcm) => streaming && socket?.sendAudio(1, pcm), () => {
        if (streaming) onTabEnded();
        else {
          sharingStopped = true;
          startup.abort(stopped);
          signalShareStopped();
        }
      }, startup.signal);
    } catch (e) {
      if (sharingStopped) throw stopped;
      if (e instanceof NotBrowserTabError) throw new UserFacingError(e.message);
      throw new UserFacingError(e instanceof NoTabAudioError ? tabAudioMissingMessage() : tabErrorMessage(e));
    }
    if (ended) return void tab.stop();
    captures.push(tab);
    if (sharingStopped) throw stopped;
    await Promise.race([ctx.resume(), shareStopped]);
    if (ended) return;
    if (sharingStopped) throw stopped;
    let mic: Capture | void;
    try {
      const openingMic = micSource(ctx, onRepFrame, startup.signal).then((capture) => {
        if (ended || sharingStopped) return void capture.stop();
        return capture;
      });
      mic = await Promise.race([openingMic, shareStopped]);
    } catch (e) {
      if (sharingStopped) throw stopped;
      throw new UserFacingError(micErrorMessage(e));
    }
    if (ended) return void mic?.stop();
    if (!mic) throw stopped;
    repMic = mic;
    captures.push(mic);
    if (sharingStopped) throw stopped;
    const sock = connect();
    if (!sock) return;
    await Promise.race([sock.opened(), shareStopped]);
    if (ended) return;
    if (sharingStopped) {
      socket = undefined;
      sock.close();
      throw stopped;
    }
    beginCall(sock);
  };

  if (mode === "replay") {
    if (!connect()) return { dispose: () => void (ended = true) };
    run().catch((e: unknown) => {
      if (!ended) showEnded(e instanceof Error ? e.message : String(e), null);
    });
  } else if (mode === "kb") {
    setup("Your document", "You are the rep. An AI customer phones in and asks questions about the document; answer them out loud. Spot On listens to you and shows a note when something you say does not match the document.",
      micSupport(navigator), kbGo);
  } else if (mode === "talk") {
    setup("Talk as the rep", "You are the rep. Spot On plays the customer, listens to you through your microphone, and shows a note when something you say does not match store data. Read the lines shown, or say anything.",
      micSupport(navigator), talkGo);
  } else {
    setup("Live call (tab audio)", "Share the browser tab that plays the call: Spot On hears the customer from that tab and you through your microphone. In Chrome's picker choose the tab and tick 'Share tab audio'.",
      liveSupport(), liveGo);
  }

  return {
    dispose() {
      ended = true;
      approvalRequests.abort();
      askListeners.abort();
      window.clearInterval(timer);
      window.clearTimeout(checkingTimer);
      alertPanel.dispose();
      replay?.stop();
      releaseAudio();
      socket?.close();
      closeAudioContext();
    },
  };
}
