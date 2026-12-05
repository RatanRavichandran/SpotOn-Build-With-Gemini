import type { NoteColor } from "../types";

const GLYPH: Record<NoteColor, string> = { red: "ico-status-error", yellow: "ico-status-warning", green: "ico-status-ok" };

/** The leading status glyph for a note (from the shared sprite), so colour is never the only signal. Decorative: the title says it. */
export function statusIcon(color: NoteColor): SVGSVGElement {
  const ns = "http://www.w3.org/2000/svg";
  const svg = document.createElementNS(ns, "svg");
  svg.setAttribute("class", `note-icon is-${color}`);
  svg.setAttribute("viewBox", "0 0 24 24");
  svg.setAttribute("aria-hidden", "true");
  svg.setAttribute("focusable", "false");
  const use = document.createElementNS(ns, "use");
  use.setAttribute("href", `#${GLYPH[color] ?? GLYPH.yellow}`);
  svg.append(use);
  return svg;
}
