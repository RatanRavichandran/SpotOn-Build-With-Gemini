/** The part of AudioContext the chime needs (lets tests pass a stub). */
export interface ChimeContext {
  state: string;
  currentTime: number;
  destination: unknown;
  createOscillator(): any;
  createGain(): any;
}

/**
 * A short two-tone beep, synthesised on the spot (no audio files). Browsers keep an AudioContext
 * suspended until a user gesture; then this does nothing, silently. Returns whether it played.
 */
export function chime(ctx: ChimeContext): boolean {
  if (ctx.state !== "running") return false;
  try {
    const t0 = ctx.currentTime;
    [880, 1175].forEach((freq, i) => {
      const osc = ctx.createOscillator();
      const gain = ctx.createGain();
      const start = t0 + i * 0.16;
      osc.type = "sine";
      osc.frequency.value = freq;
      gain.gain.setValueAtTime(0.0001, start);
      gain.gain.exponentialRampToValueAtTime(0.25, start + 0.02);
      gain.gain.exponentialRampToValueAtTime(0.0001, start + 0.14);
      osc.connect(gain);
      gain.connect(ctx.destination);
      osc.start(start);
      osc.stop(start + 0.15);
    });
    return true;
  } catch {
    return false;
  }
}
