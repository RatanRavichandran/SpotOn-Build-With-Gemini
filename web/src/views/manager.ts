import { el, type View } from "../dom";
import type { RouteContext } from "../router";
import type { ServerEvent } from "../types";
import { backendProblem, CallSocket, managerUrl } from "../ws";
import { createAlertPanel } from "./alert-panel";

/** /manager/:id: the alert panel full-screen, for a second tab or device. Only Mark seen is sent. */
export function renderManager({ root, params }: RouteContext): View {
  const callId = params.id;
  const idle = `Waiting for alerts on call ${callId}`;
  let closed = false;
  let socket: CallSocket | undefined;

  // Alerts can chime only after a user gesture; until then the context stays suspended and silent.
  let ctx: AudioContext | undefined;
  try {
    ctx = new AudioContext();
  } catch {
    ctx = undefined; // no WebAudio: no chime
  }
  const audioHint = el("p", { class: "muted small" }, "Click anywhere on this page to turn the alert sound on.");
  const resume = () => {
    void ctx?.resume().then(() => audioHint.classList.add("hidden"));
  };
  if (ctx) document.addEventListener("click", resume, { once: true });
  else audioHint.classList.add("hidden");

  const chip = el("span", { class: "chip" }, "Connecting");
  const banner = el("div", { class: "banner hidden", role: "alert" });
  const panel = createAlertPanel({
    variant: "full",
    idleText: idle,
    audio: ctx,
    onMarkSeen: (id) => socket?.send({ type: "mark_seen", note_id: id }) ?? false,
  });

  root.append(
    el("main", { class: "manager" },
      el("header", { class: "call-head" }, el("span", { class: "title" }, `Spot On · Manager view · call ${callId}`), chip),
      banner,
      panel.element,
      audioHint),
  );

  const fail = (message: string) => {
    if (closed) return;
    closed = true;
    chip.textContent = "Disconnected";
    chip.className = "chip off";
    banner.className = "banner";
    banner.replaceChildren(el("strong", {}, message), " ", el("a", { class: "btn", href: "/", "data-link": true }, "Back to the start"));
    panel.setIdleText("Not connected, so no alerts can arrive.");
    panel.setConnected(false);
  };

  const url = managerUrl(callId);
  const problem = backendProblem(url, location.protocol);
  if (problem) {
    fail(problem);
  } else {
    try {
      socket = new CallSocket(url);
    } catch (e) {
      fail(`Could not open the connection: ${e instanceof Error ? e.message : String(e)}`);
    }
  }

  let everOpened = false;
  if (socket) {
    const sock = socket;
    sock.opened().then(() => {
      everOpened = true;
      if (closed) return;
      chip.textContent = "Connected";
      chip.className = "chip ok";
    }, () => undefined); // the close handler below reports it
    sock.on("alert", (ev: Extract<ServerEvent, { type: "alert" }>) => panel.add(ev.note, ev.unfixed_s));
    sock.on("note_update", (ev: Extract<ServerEvent, { type: "note_update" }>) => panel.update(ev.note_id, ev.status));
    sock.on("summary", () => {
      if (closed) return;
      chip.textContent = "Call ended";
      chip.className = "chip off";
      panel.setIdleText(`Call ${callId} has ended. No more alerts will arrive.`);
      panel.markEnded();
    });
    sock.on("close", (ev) => {
      // Browsers report a rejected handshake (wrong ALLOWED_ORIGIN, server down) as 1006, not 1008.
      fail(ev.code === 1008 || !everOpened
        ? "Could not connect to the Spot On server. Check that VITE_BACKEND_URL is right and that the backend's ALLOWED_ORIGIN is this site's origin."
        : "Lost the connection to the Spot On server. Reload this page to reconnect.");
    });
  }

  return {
    dispose() {
      closed = true;
      document.removeEventListener("click", resume);
      panel.dispose();
      socket?.close();
      if (ctx && ctx.state !== "closed") void ctx.close();
    },
  };
}
