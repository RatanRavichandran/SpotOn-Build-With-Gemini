import { judgeToken } from "./judge";
import type { Channel, ServerEvent, SocketEvent, StartMessage } from "./types";

/** Binary client frame: byte 0 = channel, then PCM16LE 16 kHz mono. */
export function encodeAudioFrame(channel: Channel, pcm: Int16Array): ArrayBuffer {
  const buf = new ArrayBuffer(1 + pcm.length * 2);
  const view = new DataView(buf);
  view.setUint8(0, channel);
  for (let i = 0; i < pcm.length; i++) view.setInt16(1 + i * 2, pcm[i], true);
  return buf;
}

/** Why the configured URL cannot work from this page, or null if it looks usable. */
export function backendProblem(url: string, pageProtocol: string): string | null {
  if (!/^wss?:\/\/[^/]/.test(url)) return "VITE_BACKEND_URL is missing or invalid: set it to ws://host or wss://host.";
  if (pageProtocol === "https:" && url.startsWith("ws:")) {
    return "This page is served over https, so the browser blocks a ws:// backend. Use a wss:// URL in VITE_BACKEND_URL.";
  }
  return null;
}

function backendBase(): string {
  return (import.meta.env.VITE_BACKEND_URL ?? "").replace(/\/+$/, "");
}

export function backendUrl(callId: string): string {
  return `${backendBase()}/ws/call/${callId}`;
}

export function actionUrl(callId: string, kind: string): string {
  const httpBase = backendBase().replace(/^ws/, "http");
  return `${httpBase}/api/actions/${encodeURIComponent(callId)}/${encodeURIComponent(kind)}`;
}

export function analystUrl(): string {
  return `${backendBase().replace(/^ws/, "http")}/api/analyst`;
}

/** The manager socket: receives only alert, note_update and summary; may send only mark_seen. */
export function managerUrl(callId: string): string {
  return `${backendBase()}/ws/manager/${encodeURIComponent(callId)}`;
}

const OPEN = 1; // WebSocket.OPEN
/** Audio frames are dropped (never queued) while this many bytes are waiting to be sent. */
export const MAX_BUFFERED_BYTES = 256 * 1024;

type Handler<T extends SocketEvent["type"]> = (ev: Extract<SocketEvent, { type: T }>) => void;

export class CallSocket {
  private readonly ws: WebSocket;
  private readonly handlers = new Map<string, Array<(ev: never) => void>>();

  constructor(url: string, open: (url: string) => WebSocket = (u) => new WebSocket(u)) {
    this.ws = open(url);
    this.ws.binaryType = "arraybuffer";
    this.ws.onmessage = (m) => {
      if (m.data instanceof ArrayBuffer) {
        if (m.data.byteLength > 1 && m.data.byteLength % 2 === 1) {
          const channel = new Uint8Array(m.data)[0];
          if (channel === 3) this.emit({ type: "ask_audio", pcm: m.data.slice(1) });
          else if (channel === 4) this.emit({ type: "customer_audio", pcm: m.data.slice(1) });
        }
        return;
      }
      if (typeof m.data !== "string") return;
      try {
        const ev = JSON.parse(m.data) as ServerEvent;
        this.emit(ev);
      } catch {
        /* ignore malformed frames */
      }
    };
    this.ws.onclose = (e) => this.emit({ type: "close", code: e.code, clean: e.wasClean });
  }

  on<T extends SocketEvent["type"]>(type: T, handler: Handler<T>): void {
    const list = this.handlers.get(type) ?? [];
    list.push(handler as (ev: never) => void);
    this.handlers.set(type, list);
  }

  /** Resolves once the socket is open; rejects if it closes first. */
  opened(): Promise<void> {
    if (this.ws.readyState === OPEN) return Promise.resolve();
    return new Promise((resolve, reject) => {
      this.ws.addEventListener("open", () => resolve(), { once: true });
      this.ws.addEventListener("close", () => reject(new Error("socket closed before opening")), { once: true });
    });
  }

  start(msg: StartMessage): void {
    const judge = judgeToken();
    this.send(judge ? { ...msg, judge_token: judge } : msg);
  }

  /** Returns whether the message was actually sent (the socket is open). */
  send(msg: object): boolean {
    if (this.ws.readyState !== OPEN) return false;
    this.ws.send(JSON.stringify(msg));
    return true;
  }

  /** Test hook: a typed line stands in for the rep's speech. */
  sendRepText(text: string): void {
    this.send({ type: "rep_text", text });
  }

  /** Returns false when the frame was dropped because the socket is backed up or not open. */
  sendAudio(channel: Channel, pcm: Int16Array): boolean {
    if (this.ws.readyState !== OPEN || this.ws.bufferedAmount > MAX_BUFFERED_BYTES) return false;
    this.ws.send(encodeAudioFrame(channel, pcm));
    return true;
  }

  close(): void {
    this.ws.close();
  }

  private emit(ev: SocketEvent): void {
    for (const h of this.handlers.get(ev.type) ?? []) (h as (e: SocketEvent) => void)(ev);
  }
}
