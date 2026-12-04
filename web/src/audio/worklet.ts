// PCM16 16 kHz framing. The pure classes below are unit-tested; the AudioWorklet processor at the
// bottom is a thin wrapper around them. Vite bundles this file as its own worker entry through
// `import workletUrl from "./worklet.ts?worker&url"` (see sources.ts), so it needs no shared blob.

export const TARGET_RATE = 16000;
export const FRAME_SAMPLES = 640; // 40 ms at 16 kHz

/** Streaming box-filter resampler: each output sample is the mean of its input window. */
export class Resampler {
  private readonly ratio: number;
  private buf: Float32Array = new Float32Array(0);
  private pos = 0; // start of the next output window, in samples relative to buf[0]

  constructor(inRate: number, outRate: number = TARGET_RATE) {
    this.ratio = inRate / outRate;
  }

  process(input: Float32Array): Float32Array {
    const merged = new Float32Array(this.buf.length + input.length);
    merged.set(this.buf);
    merged.set(input, this.buf.length);
    const out: number[] = [];
    let pos = this.pos;
    while (pos + this.ratio <= merged.length + 1e-9) {
      const end = pos + this.ratio;
      let sum = 0;
      for (let i = Math.floor(pos); i < end && i < merged.length; i++) {
        sum += merged[i] * (Math.min(i + 1, end) - Math.max(i, pos));
      }
      out.push(sum / this.ratio);
      pos = end;
    }
    const drop = Math.min(Math.floor(pos), merged.length);
    this.buf = merged.slice(drop);
    this.pos = pos - drop;
    return Float32Array.from(out);
  }
}

/**
 * Any input rate in, 640-sample Int16 frames at 16 kHz out. A trailing partial frame (under 40 ms)
 * stays pending and is discarded when the framer is dropped; a mic stream must not rely on it.
 */
export class PcmFramer {
  private readonly resampler: Resampler;
  private pending: number[] = [];

  constructor(inRate: number) {
    this.resampler = new Resampler(inRate, TARGET_RATE);
  }

  push(input: Float32Array): Int16Array[] {
    for (const v of this.resampler.process(input)) {
      this.pending.push(Math.round(Math.max(-1, Math.min(1, v)) * 32767));
    }
    const frames: Int16Array[] = [];
    while (this.pending.length >= FRAME_SAMPLES) {
      frames.push(Int16Array.from(this.pending.splice(0, FRAME_SAMPLES)));
    }
    return frames;
  }
}

// ---- AudioWorklet wrapper (only exists inside the AudioWorkletGlobalScope) ----
declare abstract class AudioWorkletProcessor {
  readonly port: MessagePort;
  abstract process(inputs: Float32Array[][]): boolean;
}
declare function registerProcessor(name: string, ctor: new () => AudioWorkletProcessor): void;
declare const sampleRate: number;

if (typeof registerProcessor === "function") {
  class PcmProcessor extends AudioWorkletProcessor {
    private framer = new PcmFramer(sampleRate);
    private generation = 0;

    constructor() {
      super();
      this.port.onmessage = (e: MessageEvent<number>) => {
        this.generation = e.data;
        this.framer = new PcmFramer(sampleRate);
      };
    }

    process(inputs: Float32Array[][]): boolean {
      const channel = inputs[0]?.[0];
      if (channel) {
        for (const pcm of this.framer.push(channel)) {
          this.port.postMessage({ pcm, generation: this.generation }, [pcm.buffer]);
        }
      }
      return true;
    }
  }
  registerProcessor("pcm-framer", PcmProcessor);
}
