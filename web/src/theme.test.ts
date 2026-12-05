// @vitest-environment happy-dom
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import hearthly from "./hearthly/hearthly.css?raw";
import styles from "./styles.css?raw";
import { getTheme, setTheme } from "./theme";

const LEGACY = ["#E8693C", "#F2B544", "#B9D3B0", "#9CC6DC", "#1F4D43", "#F6F2EA", "#14130F"];

/** The body of the first rule whose selector is exactly `selector`, matched by brace depth. */
function body(css: string, selector: string): string {
  const at = css.indexOf(selector + " {");
  if (at < 0) throw new Error(`no block for ${selector}`);
  const open = css.indexOf("{", at);
  let depth = 0;
  for (let i = open; i < css.length; i++) {
    if (css[i] === "{") depth++;
    else if (css[i] === "}" && --depth === 0) return css.slice(open + 1, i);
  }
  throw new Error(`unclosed block for ${selector}`);
}

/** The custom properties declared in a block. */
function tokens(css: string, selector: string): Record<string, string> {
  const out: Record<string, string> = {};
  for (const m of body(css, selector).replace(/\/\*[\s\S]*?\*\//g, "").matchAll(/(--[\w-]+)\s*:\s*([^;]+);/g)) out[m[1]] = m[2].trim();
  return out;
}

const light = tokens(hearthly, ":root");
const darkAttr = tokens(hearthly, ':root[data-theme="dark"]');
const darkMedia = tokens(body(hearthly, "@media (prefers-color-scheme: dark)"), ':root:not([data-theme="light"])');
const themes = { light, dark: { ...light, ...darkAttr } };

function resolve(set: Record<string, string>, name: string): string {
  let v = set[name];
  for (let n = 0; v && n < 10; n++) {
    const ref = v.match(/^var\((--[\w-]+)\)$/);
    if (!ref) break;
    v = set[ref[1]];
  }
  if (!v || !/^#[0-9a-f]{6}$/i.test(v)) throw new Error(`${name} is not a hex colour: ${v}`);
  return v;
}

function luminance(hex: string): number {
  const [r, g, b] = [1, 3, 5].map((i) => {
    const c = parseInt(hex.slice(i, i + 2), 16) / 255;
    return c <= 0.03928 ? c / 12.92 : ((c + 0.055) / 1.055) ** 2.4;
  });
  return 0.2126 * r + 0.7152 * g + 0.0722 * b;
}

function contrast(a: string, b: string): number {
  const [hi, lo] = [luminance(a), luminance(b)].sort((x, y) => y - x);
  return (hi + 0.05) / (lo + 0.05);
}

// [text, background]: every pair must reach WCAG AA for normal text (4.5:1) in both themes.
const PAIRS: [string, string][] = [
  ["--hy-ink", "--hy-bg"],
  ["--hy-ink", "--hy-surface"],
  ["--hy-ink", "--hy-soft"],
  ["--hy-muted", "--hy-bg"],
  ["--hy-muted", "--hy-surface"],
  ["--hy-muted", "--hy-soft"],
  ["--hy-red-text", "--hy-red-tint"],
  ["--hy-yellow-text", "--hy-yellow-tint"],
  ["--hy-green-text", "--hy-green-tint"],
  ["--hy-blue-text", "--hy-blue-tint"],
  ["--hy-red-text", "--hy-bg"],
  ["--hy-blue-text", "--hy-bg"],
  ["--hy-blue-text", "--hy-soft"],
  ["--hy-ink", "--hy-red-tint"],
  ["--hy-ink", "--hy-yellow-tint"],
  ["--hy-ink", "--hy-green-tint"],
  ["--hy-ink", "--hy-blue-tint"],
  ["--hy-muted", "--hy-red-tint"],
  ["--hy-muted", "--hy-yellow-tint"],
  ["--hy-muted", "--hy-green-tint"],
  ["--hy-ink", "--hy-rep-bubble"],
  ["--hy-ink", "--hy-marker"],
  ["--hy-live", "--hy-soft"],
  ["--hy-live", "--hy-bg"],
  ["--hy-night-text", "--hy-night"],
  ["--hy-night-text", "--hy-dark"],
  ["--hy-on-primary", "--hy-primary"],
  ["--hy-on-danger", "--hy-danger"],
];

describe("colour tokens", () => {
  for (const [name, set] of Object.entries(themes)) {
    for (const [fg, bg] of PAIRS) {
      it(`${name}: ${fg} on ${bg} meets 4.5:1`, () => {
        expect(contrast(resolve(set, fg), resolve(set, bg))).toBeGreaterThanOrEqual(4.5);
      });
    }
    it(`${name}: the focus ring and outline reach 3:1 on the page`, () => {
      expect(contrast(resolve(set, "--hy-focus"), resolve(set, "--hy-bg"))).toBeGreaterThanOrEqual(3);
      expect(contrast(resolve(set, "--hy-outline"), resolve(set, "--hy-bg"))).toBeGreaterThanOrEqual(3);
    });
  }

  it("defines the dark set identically for the attribute and the system preference", () => {
    expect(darkMedia).toEqual(darkAttr);
    expect(Object.keys(darkAttr).length).toBeGreaterThan(10);
  });

  it("gives the dark set a value for every colour token the light set has", () => {
    const colour = Object.keys(light).filter((k) => /^#/.test(light[k]));
    for (const k of colour) expect(darkAttr[k], k).toBeDefined();
  });

  it("has an accent gradient", () => {
    expect(light["--hy-gradient"]).toMatch(/gradient\(/);
  });

  it("keeps no legacy Hearthly palette in the token blocks", () => {
    const text = [body(hearthly, ":root"), body(hearthly, ':root[data-theme="dark"]'), body(styles, ":root")].join("\n").toUpperCase();
    for (const hex of LEGACY) expect(text).not.toContain(hex);
  });
});

describe("theme state", () => {
  // Newer Node versions shadow happy-dom's localStorage with their own (unset) one, so give the tests a plain store.
  beforeEach(() => {
    const store = new Map<string, string>();
    vi.stubGlobal("localStorage", {
      getItem: (k: string) => store.get(k) ?? null,
      setItem: (k: string, v: string) => void store.set(k, String(v)),
      removeItem: (k: string) => void store.delete(k),
      clear: () => store.clear(),
    });
  });
  afterEach(() => {
    vi.unstubAllGlobals();
    delete document.documentElement.dataset.theme;
  });

  it("follows the system when nothing is stored", () => {
    expect(getTheme()).toBe("system");
  });

  it("sets and persists an explicit theme", () => {
    setTheme("dark");
    expect(document.documentElement.dataset.theme).toBe("dark");
    expect(localStorage.getItem("spot-on-theme")).toBe("dark");
    expect(getTheme()).toBe("dark");
    setTheme("light");
    expect(document.documentElement.dataset.theme).toBe("light");
    expect(getTheme()).toBe("light");
  });

  it("clears both the attribute and the stored value for system", () => {
    setTheme("dark");
    setTheme("system");
    expect(document.documentElement.dataset.theme).toBeUndefined();
    expect(localStorage.getItem("spot-on-theme")).toBeNull();
    expect(getTheme()).toBe("system");
  });

  it("ignores a stored value it does not know", () => {
    localStorage.setItem("spot-on-theme", "sepia");
    expect(getTheme()).toBe("system");
  });
});
