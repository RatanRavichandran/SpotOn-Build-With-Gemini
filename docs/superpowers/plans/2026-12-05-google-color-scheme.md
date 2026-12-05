# Google-style redesign Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** Re-skin the whole Spot On web app in a Google-style (Material 3) look for the Build with Gemini hackathon: Google palette and type, light and dark themes, status-icon note cards, Gemini-style motion and a "Powered by Gemini" section, with no behaviour change and no Google or Gemini brand assets.

**Architecture:** Colour already flows from tokens: `--hy-*` in `web/src/hearthly/hearthly.css`, aliased in `web/src/styles.css`. Re-point the tokens first (light and dark sets), then rebuild shape, type and state styling on top of them, then sweep the colour literals that bypass tokens (icon sprite, illustration gradients, the architecture diagram SVG, fonts, tab colour). Contrast tests pin both themes. Motion and the new landing section come last, after the look is stable.

**Tech Stack:** Vite + TypeScript, plain CSS custom properties, vitest, built-in browser for visual checks.

**Spec:** none written; the design calls are in "Decisions" below (Ratan asked for a plan, then asked for everything except brand-asset reuse). Confirm them before building.

## Decisions (my calls, change any before building)

- **Scope (Ratan, 5 Dec):** full Material 3 pass, dark mode, Gemini-style motion, note cards with status icons, a "Powered by Gemini" landing section. **Excluded: reusing any Google or Gemini brand asset** (logos, wordmarks, the Gemini sparkle).
- **Palette** (Google core colours, with accessible text variants):

| Role | Light | Dark |
|---|---|---|
| Blue (primary) | `#4285F4`, text and borders `#1967D2` | `#8AB4F8` |
| Red (wrong) | `#EA4335`, text `#C5221F`, tint `#FCE8E6` | text `#F28B82`, tint `#3C1F1D` |
| Yellow (doubtful) | `#FBBC04`, text `#B06000`, tint `#FEF7E0` | text `#FDD663`, tint `#3A3217` |
| Green (correct, live) | `#34A853`, text `#137333`, tint `#E6F4EA` | text `#81C995`, tint `#1B3324` |
| Blue tint | `#E8F0FE`, rep bubble `#D3E3FD` | `#1F3354`, rep bubble `#2B4A7C` |
| Page / surface / line | `#FFFFFF` / `#F8F9FA` / `#DADCE0` | `#131314` / `#1E1F20` / `#444746` |
| Ink / secondary text | `#202124` / `#5F6368` | `#E3E3E3` / `#BDC1C6` |
| Accent gradient | `#4285F4` to `#9B72CB` to `#D96570` (our own approximation; never a logo) | same |

- **Theme switching:** follows `prefers-color-scheme`, plus a small toggle in the footer stored in `localStorage` (`spot-on-theme` = `light` | `dark` | absent for system). Implemented as `data-theme` on `<html>`; tokens defined once per theme.
- **Material 3 pass replaces the Hearthly folder-tab look:** Material type scale, corner radii (4, 8, 12, 16, 28, full), tonal elevation instead of shadows and grain, state layers (hover 8%, focus 10%, pressed 10%) on every button, chip and card. DOM changes are allowed on the landing page where the folder tabs are replaced; class names that tests or views use stay.
- **Notes:** tinted containers with a leading status icon (error, warning, check, our own simple 24 px glyphs in the sprite), plus the existing title, so colour is never the only signal.
- **Motion:** a soft gradient shimmer on "checking", a gradient ring that breathes while the AI customer speaks and while the rep's mic is live, and a note entrance fade and rise. All of it off under `prefers-reduced-motion`. It is an abstract ring or orb, not the Gemini sparkle.
- **"Powered by Gemini" section:** a landing section with a diagram of the live flow, built from tokens, using only claims already in the README (two Gemini Live sessions, the spotter, the checker, decide, after-call and analyst agents on Agent Engine, the analyst in Gemini Enterprise). It names product names as text; no logos.
- **Type:** Google Sans (display, UI) and Google Sans Text (body) if Google Fonts serves them, else Outfit and Roboto. The serif italic accents (`Instrument Serif`, `em.hy-s`, `.hy-sign`) are removed.
- **Branding safety:** no wording that says or implies a Google product. Text credit only. The hackathon Terms doc (handoff section 3, unread) may set brand rules: read it before publishing.
- **Deploy:** this plan ends on a branch. Handoff guidance is not to deploy risky changes during 7 to 13 Dec, so deploying is a separate decision for Ratan.
- **Cut line:** Tasks 1 to 6 are a complete re-skin on their own and can ship alone. Tasks 7 to 9 are additions. If time runs short, stop after Task 6.

## Global Constraints

- No change to behaviour, routes, copy (except the new section) or the WebSocket protocol. Existing vitest tests and `npm --prefix web run build` stay green after every task; class names used by views or tests stay.
- Every text and background pair meets WCAG AA (4.5:1 normal text, 3:1 large text and UI borders) in both themes. Never use `#FBBC04` or `#34A853` as text on white.
- Note colours keep their meaning: red wrong, yellow doubtful, green fixed.
- No Google or Gemini logos, wordmarks or sparkle; no new dependency; fonts load from Google Fonts like today.
- Work on a new branch `feature/google-theme` off `feature/redesign`, after the typed-test branch is merged or set aside, to avoid conflicts in `call.ts` and `styles.css`.

## Review Focus

- Text on yellow and green tints (note body, the LIVE and Connected pills) in both themes.
- Dark surfaces inside light theme (transcript panel, footer, ask panel) and their focus rings and links.
- A user who flips the system theme mid-call: nothing flashes, no stuck colours, the toggle wins over the system once set.
- Reduced motion: no animation runs, nothing relies on animation to show state.
- Mobile width (375 px) of landing, call and results, both themes.
- Old palette leaks: any remaining `#E8693C`, `#F2B544`, `#B9D3B0`, `#9CC6DC`, `#1F4D43`, `#F6F2EA`, `#14130F`, `Instrument` fonts anywhere in `web/src` and `web/index.html`.

---

### Task 1: Light and dark tokens with contrast tests

**Files:**
- Modify: `web/src/hearthly/hearthly.css` (`:root` colour tokens, lines 6 to 27), `web/src/styles.css` (`:root` aliases, lines 3 to 19)
- Create: `web/src/theme.ts` (theme state), `web/src/theme.test.ts`

**Interfaces:**
- Produces: tokens re-valued per the table, defined under `:root` (light), `:root[data-theme="dark"]` and `@media (prefers-color-scheme: dark) { :root:not([data-theme="light"]) }`; new `--hy-gradient`, `--hy-blue-text`, `--hy-red-text`, `--hy-yellow-text`, `--hy-green-text`, `--hy-on-*` pairs; `getTheme(): "light" | "dark" | "system"`, `setTheme(t)` in `theme.ts` (sets `data-theme`, persists to `localStorage` key `spot-on-theme`; `"system"` removes both). Token names stay so most rules do not change in this task.

- [ ] **Step 1: Write failing tests** in `theme.test.ts`: parse the token blocks from the CSS text and assert contrast at least 4.5 for ink, muted, each status text on its tint, rep text on rep bubble, night text on dark panels, in light and dark sets; `setTheme("dark")` sets `document.documentElement.dataset.theme`, persists, and `setTheme("system")` clears both; no legacy palette hex in the token blocks.
- [ ] **Step 2: Run** `npm --prefix web run test` — fails.
- [ ] **Step 3: Implement** the tokens and `theme.ts`; call `setTheme(getTheme())` at the top of `main.ts` before first paint.
- [ ] **Step 4: Run tests and build** — green. **Step 5: Commit** `feat(theme): light and dark Google-style tokens with contrast tests`

### Task 2: Material 3 foundations

**Files:**
- Modify: `web/src/hearthly/hearthly.css` (buttons `.hy-btn*`, panels, radii `--hy-r*`, type tokens, shadow and grain tokens), `web/src/styles.css`, `web/index.html` (font link, `theme-color` meta for both schemes, inline SVG favicon of four coloured dots, not a Google mark)
- Test: `web/src/theme.test.ts`

**Interfaces:**
- Produces: type scale tokens `--md-display`, `--md-headline`, `--md-title`, `--md-body`, `--md-label`; shape tokens `--md-r-xs .. --md-r-xl, --md-r-full`; a `--md-state` utility: hover, focus and pressed overlay layers on `.btn`, `.hy-btn`, chips and cards; filled, tonal, outlined and text button variants mapped onto the existing button classes; `--hy-grain` and heavy shadows removed (tonal surface tint instead).

- [ ] **Step 1: Extend tests:** `index.html` has the new font link and no `Instrument`; stylesheets contain no `Instrument Serif`, no `--hy-grain` use; a primary button rule has hover and focus-visible state rules; reduced shadow tokens.
- [ ] **Step 2: Run, fail. Step 3: Implement** the foundations. **Step 4: Run tests and build. Step 5: Commit** `feat(theme): Material 3 type, shape, elevation and state layers`

### Task 3: Landing page rebuild in the new language

**Files:**
- Modify: `web/src/views/landing.ts`, `web/src/hearthly/hearthly.css` (`.hy-hero`, `.hy-folder*`, `.hy-plate*`, `.hy-look`, `.hy-shot`, `.hy-process`, `.hy-plan*`, `.hy-foot`), `web/src/views/landing.test.ts`

**Interfaces:**
- Consumes: Task 1 and 2 tokens. Produces: the folder-tab sections become Material cards in a grid (tone colours: red, blue, green, yellow, deep blue containers); hero accent word uses `--hy-gradient` via `background-clip:text`; footer holds the theme toggle (`data-testid="theme-toggle"`, cycles system, light, dark, calls `setTheme`).

- [ ] **Step 1: Failing tests:** landing still renders its entry points and links (existing assertions keep passing); toggle cycles the three states and updates `data-theme`.
- [ ] **Step 2: Run, fail. Step 3: Implement. Step 4: Tests and build. Step 5: Commit** `feat(theme): Material landing page and theme toggle`

### Task 4: Call, manager, ask, results, summary and Q&A views

**Files:**
- Modify: `web/src/styles.css` (shell, call layout, transcript bubbles, panels, pills, drawers, forms, tables), `web/src/views/*.ts` only where an inline style or hard-coded colour exists
- Test: `web/src/theme.test.ts`

- [ ] **Step 1: Test:** no legacy palette hex or `Instrument` in `styles.css`; transcript panel and ask panel tokens meet contrast in both themes.
- [ ] **Step 2: Run, fail. Step 3: Implement** the sweep (bubbles: customer neutral, rep blue tint; LIVE and Connected pills green container; transcript panel `--hy-dark`; focus ring blue on light, light blue on dark; `::selection`). **Step 4: Tests and build. Step 5: Commit** `feat(theme): restyle call, manager, ask, results and summary views`

### Task 5: Note cards with status icons

**Files:**
- Modify: `web/src/views/alert-panel.ts`, `web/src/views/call.ts` (note rendering around `noteTitle`), `web/src/hearthly/sprite.svg` (add `ico-status-error`, `ico-status-warning`, `ico-status-ok`, simple 24 px glyphs drawn here), `web/src/styles.css`
- Test: `web/src/views/alert-panel.test.ts`, `web/src/views/call.test.ts`

**Interfaces:**
- Produces: every note card has a leading `<svg><use href="#ico-status-…"/></svg>` chosen by colour (red error, yellow warning, green check), `aria-hidden`, with the existing title text kept; the card is a tinted container with a 4 px start border in the status colour.

- [ ] **Step 1: Failing tests:** red, yellow and green notes each render the matching icon id and keep their title text; the manager alert card too.
- [ ] **Step 2: Run, fail. Step 3: Implement. Step 4: Tests and build. Step 5: Commit** `feat(theme): status-icon note cards`

### Task 6: Icon sprite, illustration plates and results diagram

**Files:**
- Modify: `web/src/hearthly/sprite.svg` (126 `fill`/`stroke` values), `web/src/hearthly/hearthly.css` (`.hy-g-*`, `.hy-tone-*` plates), `web/src/views/results.ts` (lines 113 and 116: inline diagram `<style>` and arrowhead)
- Test: `web/src/theme.test.ts`, `web/src/views/results.test.ts`

- [ ] **Step 1: Failing tests:** sprite and CSS contain no legacy palette values; diagram style uses tokens or Google values (`.arch-box.accent` stroke `#1967D2`, fill `#E8F0FE`; `.arch-box.ge` fill `#E6F4EA`, stroke `#137333`; text `#202124` and `#5F6368`), and uses `currentColor` or CSS variables so it follows dark mode.
- [ ] **Step 2: Run, fail. Step 3: Implement** (icons use `currentColor` or tokens where possible; plates map ember to red, amber to yellow, sage to green, sky to blue, pine to deep blue). **Step 4: Tests and build. Step 5: Commit** `feat(theme): recolour sprite, plates and results diagram`

### Task 7: Gemini-style motion

**Files:**
- Modify: `web/src/views/call.ts` (set state classes on the call root), `web/src/styles.css` (keyframes), tests in `web/src/views/call.test.ts`

**Interfaces:**
- Produces: classes `is-checking` (while a note is being computed, from the existing turn-closed to note events), `is-customer-speaking` (while `playCustomer` audio plays) and `is-rep-live` (mic live) on the call root; CSS: gradient shimmer on `.is-checking .notes-head`, a breathing gradient ring on the customer and rep badges, note entrance fade and rise (200 ms); every animation wrapped in `@media (prefers-reduced-motion: no-preference)`.

- [ ] **Step 1: Failing tests:** the classes toggle on the matching events and clear on completion; a test reads the CSS text and asserts every `animation` or `transition` rule sits inside a `prefers-reduced-motion: no-preference` block.
- [ ] **Step 2: Run, fail. Step 3: Implement. Step 4: Tests and build. Step 5: Commit** `feat(theme): Gemini-style motion with reduced-motion support`

### Task 8: "Powered by Gemini" landing section

**Files:**
- Modify: `web/src/views/landing.ts`, `web/src/hearthly/hearthly.css` (or `styles.css`), `web/src/views/landing.test.ts`

**Interfaces:**
- Produces: a section `id="how-it-works"` with a token-coloured SVG flow diagram (Browser, two Gemini Live sessions, spotter, checker, decide, note or manager alert, after-call and analyst agents, Gemini Enterprise) and three short captions. Every statement must already appear in the README; no logos, no model version strings in copy (model ids live in settings only).

- [ ] **Step 1: Failing tests:** the section renders with each named stage as text; no `<image>` or external asset; diagram has a text alternative (`role="img"` with `aria-label`).
- [ ] **Step 2: Run, fail. Step 3: Implement. Step 4: Tests and build. Step 5: Commit** `feat(web): Powered by Gemini section`

### Task 9: Visual QA across the app, both themes

**Files:** whatever fixes the findings need; one line added to the README under "What is real and what is not".

- [ ] **Step 1:** Run the dev server (`.claude/launch.json` entry or `npm --prefix web run dev`) and use the built-in browser to screenshot, in light and dark and at 1440 px and 375 px: landing (every section), start flow, a scripted replay with a red, yellow and green note, a document call with the Q&A drawer and PDF preview, manager view, ask, results, summary, and the busy and rate-limited screens. Also check reduced motion by emulating it.
- [ ] **Step 2:** List anything still in the old palette, unreadable, or visually broken; fix and re-shoot that view.
- [ ] **Step 3:** Run web tests, build, and the legacy-palette grep from Review Focus over `web/src` and `web/index.html` — expected output: nothing.
- [ ] **Step 4:** README line: the colours and type are a Google-style design for the hackathon, not an official Google product.
- [ ] **Step 5: Commit** `feat(theme): visual QA fixes and README note`
