import type { Channel, ServerEvent, SocketEvent, StartMessage } from "./types";

/** Binary client frame: byte 0 = channel, then PCM16LE 16 kHz mono. */
export function encodeAudioFrame(channel: Channel, pcm: Int16Array): ArrayBuffer {
  const buf = new ArrayBuffer(1 + pcm.length * 2);
  const view = new DataView(buf);
  view.setUint8(0, channel);
  for (let i = 0; i < pcm.length; i++) view.setInt16(1 + i * 2, pcm[i], true);
  return buf;
}

export function backendUrl(callId: string): string {
  const base = (import.meta.env.VITE_BACKEND_URL ?? "").replace(/\/+$/, "");
  return `${base}/ws/call/${callId}`;
}

type Handler<T extends SocketEvent["type"]> = (ev: Extract<SocketEvent, { type: T }>) => void;

export class CallSocket {
  private readonly ws: WebSocket;
  private readonly handlers = new Map<string, Array<(ev: never) => void>>();

  constructor(url: string) {
    this.ws = new WebSocket(url);
    this.ws.binaryType = "arraybuffer";
    this.ws.onmessage = (m) => {
      if (typeof m.data !== "string") return; // ask-mode audio (byte 0 = 3) arrives in Task 12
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
    if (this.ws.readyState === WebSocket.OPEN) return Promise.resolve();
    return new Promise((resolve, reject) => {
      this.ws.addEventListener("open", () => resolve(), { once: true });
      this.ws.addEventListener("close", () => reject(new Error("socket closed before opening")), { once: true });
    });
  }

  start(msg: StartMessage): void {
    this.send(msg);
  }

  send(msg: object): void {
    if (this.ws.readyState === WebSocket.OPEN) this.ws.send(JSON.stringify(msg));
  }

  sendAudio(channel: Channel, pcm: Int16Array): void {
    if (this.ws.readyState === WebSocket.OPEN) this.ws.send(encodeAudioFrame(channel, pcm));
  }

  close(): void {
    this.ws.close();
  }

  private emit(ev: SocketEvent): void {
    for (const h of this.handlers.get(ev.type) ?? []) (h as (e: SocketEvent) => void)(ev);
  }
}
