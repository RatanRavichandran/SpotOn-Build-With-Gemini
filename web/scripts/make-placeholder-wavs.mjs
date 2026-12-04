// Writes two short synthetic WAVs (16 kHz, mono, 16-bit, ~3 s) so replay mode has something to play.
// These are PLACEHOLDERS: Task 15 renders the real scripted calls over them.
// Usage: node scripts/make-placeholder-wavs.mjs
import { mkdirSync, writeFileSync } from "node:fs";
import { dirname, join } from "node:path";
import { fileURLToPath } from "node:url";

const RATE = 16000;
const SECONDS = 3;
const out = join(dirname(fileURLToPath(import.meta.url)), "..", "public", "calls", "demo-en");

// Each side speaks in tone bursts [start s, end s], at its own pitch, so the two are distinguishable.
const sides = {
  "rep.wav": { freq: 440, bursts: [[0.2, 1.0], [1.8, 2.5]] },
  "customer.wav": { freq: 330, bursts: [[1.1, 1.7], [2.6, 2.9]] },
};

function wav(samples) {
  const data = Buffer.alloc(samples.length * 2);
  samples.forEach((s, i) => data.writeInt16LE(s, i * 2));
  const head = Buffer.alloc(44);
  head.write("RIFF", 0);
  head.writeUInt32LE(36 + data.length, 4);
  head.write("WAVEfmt ", 8);
  head.writeUInt32LE(16, 16); // fmt chunk size
  head.writeUInt16LE(1, 20); // PCM
  head.writeUInt16LE(1, 22); // mono
  head.writeUInt32LE(RATE, 24);
  head.writeUInt32LE(RATE * 2, 28); // byte rate
  head.writeUInt16LE(2, 32); // block align
  head.writeUInt16LE(16, 34); // bits
  head.write("data", 36);
  head.writeUInt32LE(data.length, 40);
  return Buffer.concat([head, data]);
}

mkdirSync(out, { recursive: true });
for (const [name, { freq, bursts }] of Object.entries(sides)) {
  const samples = new Int16Array(RATE * SECONDS);
  for (const [a, b] of bursts) {
    for (let i = Math.floor(a * RATE); i < Math.floor(b * RATE); i++) {
      const t = i / RATE;
      const fade = Math.min(1, (t - a) / 0.05, (b - t) / 0.05); // 50 ms fade in/out avoids clicks
      samples[i] = Math.round(0.3 * 32767 * fade * Math.sin(2 * Math.PI * freq * t));
    }
  }
  writeFileSync(join(out, name), wav(samples));
  console.log(`wrote ${join(out, name)}`);
}
