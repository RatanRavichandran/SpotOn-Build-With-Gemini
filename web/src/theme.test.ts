// @vitest-environment happy-dom
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import hearthly from "./hearthly/hearthly.css?raw";
import styles from "./styles.css?raw";
import html from "../index.html?raw";
import sprite from "./hearthly/sprite.svg?raw";
import { getTheme, setTheme, themeToggle } from "./theme";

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
  ["--hy-muted", "--hy-blue-tint"],
  ["--hy-yellow-text", "--hy-blue-tint"],
  ["--hy-night-muted", "--hy-night"],
  ["--hy-night-muted", "--hy-dark"],
  ["--hy-night-text", "--hy-night-bubble"],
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
      expect(contrast(resolve(set, "--hy-night-focus"), resolve(set, "--hy-dark"))).toBeGreaterThanOrEqual(3);
      expect(contrast(resolve(set, "--hy-night-focus"), resolve(set, "--hy-night"))).toBeGreaterThanOrEqual(3);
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

  it("has a footer toggle that cycles system, light and dark", () => {
    const button = themeToggle();
    expect(button.dataset.testid).toBe("theme-toggle");
    expect(button.textContent).toContain("System");
    button.click();
    expect(document.documentElement.dataset.theme).toBe("light");
    expect(button.textContent).toContain("Light");
    button.click();
    expect(document.documentElement.dataset.theme).toBe("dark");
    expect(localStorage.getItem("spot-on-theme")).toBe("dark");
    expect(button.textContent).toContain("Dark");
    button.click();
    expect(document.documentElement.dataset.theme).toBeUndefined();
    expect(localStorage.getItem("spot-on-theme")).toBeNull();
    expect(button.textContent).toContain("System");
  });

  it("starts the toggle from the stored choice", () => {
    localStorage.setItem("spot-on-theme", "dark");
    expect(themeToggle().textContent).toContain("Dark");
  });

  it("ignores a stored value it does not know", () => {
    localStorage.setItem("spot-on-theme", "sepia");
    expect(getTheme()).toBe("system");
  });
});

describe("Material 3 foundations", () => {
  const all = hearthly + "\n" + styles;

  it("loads Google Sans and Roboto, and no Instrument fonts", () => {
    expect(html).toMatch(/fonts\.googleapis\.com\/css2\?[^"]*family=Google\+Sans/);
    expect(html).toMatch(/family=Roboto/);
    expect(html).not.toMatch(/Instrument/);
  });

  it("sets a theme colour for each scheme and an inline four-dot favicon", () => {
    expect(html).toMatch(/<meta name="theme-color" content="#FFFFFF" media="\(prefers-color-scheme: light\)"/);
    expect(html).toMatch(/<meta name="theme-color" content="#131314" media="\(prefers-color-scheme: dark\)"/);
    const icon = html.match(/<link rel="icon"[^>]*href="data:image\/svg\+xml,([^"]+)"/);
    expect(icon).not.toBeNull();
    expect(decodeURIComponent(icon![1]).match(/<circle/g)).toHaveLength(4);
  });

  it("drops the serif accents, the grain and the old fonts from the stylesheets", () => {
    expect(all).not.toMatch(/Instrument/);
    expect(all).not.toMatch(/--hy-grain/);
    expect(all).not.toMatch(/--hy-font-serif|--hy-font-hand/);
  });

  it("defines the type scale and shape tokens", () => {
    for (const t of ["--md-display", "--md-headline", "--md-title", "--md-body", "--md-label"]) expect(light[t], t).toBeDefined();
    const radii = { "--md-r-xs": "4px", "--md-r-sm": "8px", "--md-r-md": "12px", "--md-r-lg": "16px", "--md-r-xl": "28px" };
    for (const [t, v] of Object.entries(radii)) expect(light[t], t).toBe(v);
    expect(light["--md-r-full"]).toBeDefined();
  });

  it("keeps shadow tokens to a light tonal elevation (no blur or offset above 8px)", () => {
    for (const t of ["--md-elev-1", "--md-elev-2", "--hy-shadow-card", "--hy-shadow-chip"]) {
      let v = light[t];
      const ref = v?.match(/^var\((--[\w-]+)\)$/);
      if (ref) v = light[ref[1]];
      expect(v, t).toBeDefined();
      for (const px of v.matchAll(/(-?\d*\.?\d+)px/g)) expect(Math.abs(Number(px[1])), t).toBeLessThanOrEqual(8);
    }
  });

  it("gives buttons a state layer for hover, focus and pressed", () => {
    for (const sel of [".btn", ".hy-btn"]) {
      const s = sel.replace(".", String.raw`\.`);
      const rule = (state: string, layer: string) => new RegExp(String.raw`${s}:${state}[^{]*\{[^}]*--md-state:\s*var\(--md-state-${layer}\)`);
      expect(all, `${sel}:hover`).toMatch(rule("hover", "hover"));
      expect(all, `${sel}:focus-visible`).toMatch(rule("focus-visible", "focus"));
      expect(all, `${sel}:active`).toMatch(rule("active", "press"));
    }
    expect(light["--md-state-hover"]).toBe(".08");
    expect(light["--md-state-focus"]).toBe(".1");
    expect(light["--md-state-press"]).toBe(".1");
  });

  it("fills the primary button with the primary role", () => {
    expect(styles).toMatch(/\.btn\.primary\s*\{[^}]*background:\s*var\(--hy-primary\)[^}]*color:\s*var\(--hy-on-primary\)/);
  });
});

describe("landing in the new language", () => {
  it("colours the tone containers with the tint tokens, not the old plates", () => {
    const tones = { 1: "red", 2: "blue", 3: "green", 4: "yellow" };
    for (const [n, c] of Object.entries(tones)) {
      expect(hearthly, `tone ${n}`).toMatch(new RegExp(String.raw`\.hy-tone-${n} \{--hy-plate:var\(--hy-${c}-tint\)`));
    }
    expect(hearthly).toMatch(/\.hy-tone-5 \{--hy-plate:var\(--hy-primary\);--hy-on:var\(--hy-on-primary\)/);
  });

  it("paints the hero accent word with the gradient", () => {
    expect(styles).toMatch(/\.start-hero em\.hy-s \{[^}]*background:\s*var\(--hy-gradient\)[^}]*background-clip:\s*text/);
  });

  it("styles the footer toggle", () => {
    expect(styles).toMatch(/\.theme-toggle \{/);
  });
});

describe("call, manager, ask, results and summary views", () => {
  const rules = styles.slice(styles.indexOf("}") + 1); // everything after the :root aliases

  it("keeps the legacy palette and fonts out of styles.css", () => {
    for (const hex of LEGACY) expect(styles.toUpperCase()).not.toContain(hex);
    expect(styles).not.toMatch(/Instrument/);
  });

  it("uses no fixed light or cream colours that would not follow dark mode", () => {
    expect(rules).not.toMatch(/#fff|#ffffff|#eef2f0|rgba\(\s*(238|246|255)\s*,/i);
  });

  it("puts no text on the yellow fill", () => {
    for (const sel of [".bubble.rep", ".ask-user", '.hold-ask[aria-pressed="true"]', ".summary-counts > div:nth-child(3)"]) {
      expect(body(rules, sel), sel).not.toMatch(/var\(--hy-amber\)/);
    }
  });

  it("gives rep bubbles the rep tokens and pills a green container", () => {
    expect(body(rules, ".bubble.rep")).toMatch(/background:\s*var\(--rep-bg\);\s*color:\s*var\(--rep-fg\)/);
    expect(body(rules, ".livedot")).toMatch(/background:\s*var\(--green-bg\)/);
  });

  it("uses the light focus ring on dark panels and styles the selection", () => {
    expect(rules).toMatch(/\.col:first-child[^{]*\{[^}]*--hy-focus:\s*var\(--hy-night-focus\)/);
    expect(rules).toMatch(/::selection\s*\{[^}]*background/);
  });
});

describe("sprite, plates and diagram", () => {
  it("keeps the legacy palette and Instrument fonts out of the sprite and hearthly.css", () => {
    for (const text of [sprite, hearthly]) {
      for (const hex of LEGACY) expect(text.toUpperCase()).not.toContain(hex);
      expect(text).not.toMatch(/Instrument/);
    }
  });

  it("draws the logo mark from theme tokens", () => {
    const logo = sprite.match(/<symbol id="hy-s-logo"[\s\S]*?<\/symbol>/)![0];
    expect(logo).toMatch(/var\(--hy-primary/);
  });

  it("maps the illustration plates onto the Google colours", () => {
    const plate = (tone: string) => hearthly.match(new RegExp(String.raw`\.hy-g-${tone} \{[^}]*\}`))![0].toUpperCase();
    expect(plate("ember")).toContain("#EA4335");
    expect(plate("amber")).toContain("#FBBC04");
    expect(plate("sage")).toContain("#34A853");
    expect(plate("sky")).toContain("#8AB4F8");
    expect(plate("pine")).toContain("#1967D2");
  });
});

describe("motion", () => {
  /** The stylesheet with every prefers-reduced-motion: no-preference block cut out. */
  const outsideMotionBlocks = (css: string) => {
    let out = css;
    for (;;) {
      const at = out.indexOf("@media (prefers-reduced-motion: no-preference) {");
      if (at < 0) return out;
      const open = out.indexOf("{", at);
      let depth = 0, end = open;
      for (let i = open; i < out.length; i++) {
        if (out[i] === "{") depth++;
        else if (out[i] === "}" && --depth === 0) { end = i; break; }
      }
      out = out.slice(0, at) + out.slice(end + 1);
    }
  };

  it("runs every animation and transition only when the visitor has not asked for reduced motion", () => {
    for (const css of [hearthly, styles]) {
      const rest = outsideMotionBlocks(css).replace(/\/\*[\s\S]*?\*\//g, "");
      expect(rest).not.toMatch(/(^|[{;\s])(animation|transition)(-[a-z-]+)?\s*:/);
    }
  });

  it("has the checking shimmer, the breathing ring and the note entrance", () => {
    const motion = styles.slice(styles.indexOf("@media (prefers-reduced-motion: no-preference) {"));
    expect(motion).toMatch(/\.is-checking \.notes-head/);
    expect(motion).toMatch(/\.is-customer-speaking/);
    expect(motion).toMatch(/\.is-rep-live/);
    expect(motion).toMatch(/\.note \{[^}]*animation:\s*note-in 200ms/);
  });
});

describe("visual QA fixes", () => {
  it("keeps fixed and seen notes at full opacity so their text keeps its contrast", () => {
    expect(styles).not.toMatch(/\.note\.fixed[^{]*\{[^}]*opacity/);
  });

  it("lets the call header wrap into a card on phones", () => {
    expect(styles).toMatch(/@media \(max-width: 600px\) \{[^@]*\.call-head \{[^}]*border-radius:\s*var\(--md-r-lg\)/);
  });

  it("draws flow arrows only in the live lane, and none on phones", () => {
    expect(styles).toMatch(/\.pg-lane\.live \.pg-box \+ \.pg-box::before/);
    expect(styles).toMatch(/@media \(max-width: 600px\) \{[^@]*\.pg-box::before \{\s*content:\s*none/);
  });
});
