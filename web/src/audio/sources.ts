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
  setVolume(volume: number): void;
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
  const gain = ctx.createGain();
  gain.connect(ctx.destination);
  const nodes = clips.map(({ clip }) => {
    const node = ctx.createBufferSource();
    node.buffer = clip.buffer;
    node.connect(gain);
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
    setVolume(volume) { gain.gain.value = volume; },
    stop() {
      window.clearTimeout(timer);
      for (const n of nodes) {
        try {
          n.stop();
        } catch {
          /* already finished */
        }
      }
      gain.disconnect();
      finish();
    },
  };
}

export interface Capture {
  resetFrames?(): void;
  stop(): void;
}

/** Routes a MediaStream through the PCM worklet. stop() releases every track and node. */
async function streamSource(
  ctx: AudioContext,
  stream: MediaStream,
  onFrame: (pcm: Int16Array) => void,
  signal?: AbortSignal,
): Promise<Capture> {
  let tracksStopped = false;
  const stopTracks = () => {
    if (tracksStopped) return;
    tracksStopped = true;
    stream.getTracks().forEach((track) => track.stop());
  };
  let onAbort: (() => void) | undefined;
  try {
    signal?.throwIfAborted();
    const loadModule = ctx.audioWorklet.addModule(workletUrl);
    if (signal) {
      const cancelled = new Promise<never>((_, reject) => {
        onAbort = () => {
          stopTracks();
          reject(signal.reason);
        };
        signal.addEventListener("abort", onAbort, { once: true });
      });
      await Promise.race([loadModule, cancelled]);
      signal.throwIfAborted();
    } else {
      await loadModule;
    }
    const node = new AudioWorkletNode(ctx, "pcm-framer");
    let generation = 0;
    node.port.onmessage = (e: MessageEvent<{ pcm: Int16Array; generation: number }>) => {
      if (e.data.generation === generation) onFrame(e.data.pcm);
    };
    const src = ctx.createMediaStreamSource(stream);
    // Some browsers only pull a worklet that reaches the destination; a muted gain keeps it silent.
    const mute = ctx.createGain();
    mute.gain.value = 0;
    src.connect(node);
    node.connect(mute);
    mute.connect(ctx.destination);
    return {
      resetFrames() { node.port.postMessage(++generation); },
      stop() {
        node.port.onmessage = null;
        src.disconnect();
        node.disconnect();
        mute.disconnect();
        stopTracks();
      },
    };
  } catch (e) {
    stopTracks();
    throw e;
  } finally {
    if (onAbort) signal?.removeEventListener("abort", onAbort);
  }
}

/** The rep's microphone as PCM frames. Echo cancellation stays on: the customer clip plays on the speakers. */
export async function micSource(
  ctx: AudioContext,
  onFrame: (pcm: Int16Array) => void,
  signal?: AbortSignal,
): Promise<Capture> {
  signal?.throwIfAborted();
  const stream = await navigator.mediaDevices.getUserMedia({
    audio: { echoCancellation: true, noiseSuppression: true, autoGainControl: true, channelCount: 1 },
  });
  return streamSource(ctx, stream, onFrame, signal);
}

/** Thrown by tabSource when the share has no audio track ("Share tab audio" was not ticked). */
export class NoTabAudioError extends Error {
  constructor() {
    super("no tab audio");
    this.name = "NoTabAudioError";
  }
}

export class NotBrowserTabError extends Error {
  constructor() {
    super("Choose the Chrome tab that plays the call, tick 'Share tab audio', then press Try again.");
    this.name = "NotBrowserTabError";
  }
}

/**
 * Audio of a browser tab (Chrome): getDisplayMedia needs video:true to show the picker, but only
 * the audio track is kept; the video track is stopped at once. `onEnded` fires if the user stops
 * sharing later.
 */
export async function tabSource(
  ctx: AudioContext,
  onFrame: (pcm: Int16Array) => void,
  onEnded: () => void,
  signal?: AbortSignal,
): Promise<Capture> {
  signal?.throwIfAborted();
  // Keep the Spot On tab's private answer out of the customer capture picker.
  const options = { audio: true, video: true, selfBrowserSurface: "exclude" } as const;
  const stream = await navigator.mediaDevices.getDisplayMedia(options);
  if (signal?.aborted) {
    stream.getTracks().forEach((track) => track.stop());
    signal.throwIfAborted();
  }
  const video = stream.getVideoTracks();
  const audio = stream.getAudioTracks();
  const isBrowserTab = video[0]?.getSettings().displaySurface === "browser";
  if (!isBrowserTab || audio.length === 0) {
    stream.getTracks().forEach((track) => track.stop());
    if (!isBrowserTab) throw new NotBrowserTabError();
    throw new NoTabAudioError();
  }
  for (const v of video) {
    v.stop();
    stream.removeTrack(v);
  }
  const track = audio[0];
  let endReported = false;
  const reportEnded = () => {
    if (endReported) return;
    endReported = true;
    onEnded();
  };
  track.addEventListener("ended", reportEnded, { once: true });
  let cap: Capture;
  try {
    if (track.readyState === "ended") reportEnded();
    cap = await streamSource(ctx, stream, onFrame, signal);
  } catch (error) {
    track.removeEventListener("ended", reportEnded);
    throw error;
  }
  if (track.readyState === "ended") reportEnded();
  return {
    stop() {
      track.removeEventListener("ended", reportEnded);
      cap.stop();
    },
  };
}
