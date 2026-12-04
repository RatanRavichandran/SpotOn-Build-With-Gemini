import type { Channel } from "../types";
import { dueCount } from "./pacing";
import { PcmFramer } from "./worklet";
import workletUrl from "./worklet.ts?worker&url";

export interface WavClip {
  buffer: AudioBuffer; // decoded at the AudioContext rate, for the speakers
  frames: Int16Array[]; // the same audio as 40 ms 16 kHz PCM16 frames, for the socket
}

export async function wavSource(ctx: AudioContext, url: string): Promise<WavClip> {
  const res = await fetch(url);
  if (!res.ok) throw new Error(`could not load ${url} (${res.status})`);
  const buffer = await ctx.decodeAudioData(await res.arrayBuffer());
  const frames = new PcmFramer(buffer.sampleRate).push(buffer.getChannelData(0));
  return { buffer, frames };
}

export interface Replay {
  done: Promise<void>; // resolves when the last frame is sent and the audio has played out
  stop(): void;
}

/**
 * Plays both clips to the speakers through one AudioContext and sends each as its own channel.
 * Frame n of a clip is due at startAt + n * 40 ms on the AudioContext clock; the timer only
 * wakes up to send whatever is due (at most MAX_CATCHUP_FRAMES per tick, so a stalled background
 * tab does not burst), so timer jitter never accumulates into drift.
 */
export function startReplay(
  ctx: AudioContext,
  clips: Array<{ channel: Channel; clip: WavClip }>,
  onFrame: (channel: Channel, pcm: Int16Array) => void,
): Replay {
  const startAt = ctx.currentTime + 0.25;
  const nodes = clips.map(({ clip }) => {
    const node = ctx.createBufferSource();
    node.buffer = clip.buffer;
    node.connect(ctx.destination);
    node.start(startAt);
    return node;
  });
  const next = clips.map(() => 0);
  const endAt = startAt + Math.max(...clips.map(({ clip }) => clip.buffer.duration));
  let timer = 0;
  let finish: () => void = () => {};
  const done = new Promise<void>((resolve) => (finish = resolve));

  const tick = () => {
    const now = ctx.currentTime;
    clips.forEach(({ channel, clip }, i) => {
      const n = dueCount(next[i], clip.frames.length, startAt, now);
      for (let k = 0; k < n; k++) onFrame(channel, clip.frames[next[i]++]);
    });
    if (now >= endAt) finish();
    else timer = window.setTimeout(tick, 10);
  };
  tick();

  return {
    done,
    stop() {
      window.clearTimeout(timer);
      for (const n of nodes) {
        try {
          n.stop();
        } catch {
          /* already finished */
        }
      }
      finish();
    },
  };
}

/** Microphone through the worklet. Wired into the talk-as-the-rep flow in Task 11. */
export async function micSource(
  ctx: AudioContext,
  onFrame: (pcm: Int16Array) => void,
): Promise<{ stop(): void }> {
  const stream = await navigator.mediaDevices.getUserMedia({
    audio: { echoCancellation: true, noiseSuppression: true },
  });
  await ctx.audioWorklet.addModule(workletUrl);
  const node = new AudioWorkletNode(ctx, "pcm-framer");
  node.port.onmessage = (e: MessageEvent<Int16Array>) => onFrame(e.data);
  const src = ctx.createMediaStreamSource(stream);
  src.connect(node);
  return {
    stop() {
      src.disconnect();
      node.disconnect();
      stream.getTracks().forEach((t) => t.stop());
    },
  };
}
