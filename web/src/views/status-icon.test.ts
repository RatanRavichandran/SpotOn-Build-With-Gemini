import { expect, it } from "vitest";
import sprite from "../hearthly/sprite.svg?raw";

it("draws the three status glyphs in the sprite, in currentColor", () => {
  for (const id of ["ico-status-error", "ico-status-warning", "ico-status-ok"]) {
    const m = sprite.match(new RegExp(String.raw`<symbol id="${id}" viewBox="0 0 24 24">([\s\S]*?)</symbol>`));
    expect(m, id).not.toBeNull();
    expect(m![1]).toMatch(/currentColor/);
  }
});
