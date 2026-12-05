# Spot On frontend redesign: design and implementation plan

Status: awaiting Ratan's approval (5 Dec 2026). Nothing is built. Design system: Hearthly, `hearthly@1.0.0` (InstaLanding), chosen by Ratan.

## Intent

Judges have about 30 seconds. The moment that sells Spot On is a live note appearing on a wrong statement. Today the start page is a menu of cards the visitor has to decode first. The redesign gets a visitor to a call in two or three obvious clicks, makes the note the visual hero, and gives every page one look. All functionality stays.

Goals: guided start; one visual language; note-first call screen; a real after-call page; works on a phone-width screen; accessible (focus, labels, reduced motion).
Non-goals: backend or protocol changes, new features, a framework, accounts, new data.
Anti-goals: a start flow that hides the PDF upload or sample PDFs; slowing the call path; anything that changes Nova behaviour when no `kb_id` is sent.

## Approach (chosen by me, Ratan delegated the how)

Restyle in place. Keep the vanilla TypeScript views, the router and all call logic. Vendor Hearthly (CSS, sprite, fonts) and rebuild each view's markup from its components. Rejected: a React or Svelte rewrite (new toolchain, the 956-line call view would be ported, too risky before the cutoff) and a CSS-only skin (cannot deliver the guided flow).

## The experience

**Shell (all pages).** Hearthly header: logo "Spot On", links Analyst and Results, a green "live" status chip only when a call is running. Dark pine footer with one line (invented data, Built with Gemini) and the Gemini Enterprise note.

**Start, guided in three steps** (route `/`, step kept in history so Back works):
1. *Choose.* "How do you want to *see it?*" Two folder-tab cards: Watch a recorded call, Be the rep yourself. A "Quick demo" link under them starts the best scripted call at once. Above the cards sits one real example note (wrong price) as the hook.
2. *Topic.*
   - Watch: English or Hinglish toggle, the list of recorded calls, store-noise toggle (off, busy, very busy).
   - Talk: tiles for Nova X store (scripted customer), the four sample PDFs, and Upload your own. Choosing a PDF shows its preview and sample questions. Upload keeps the size/privacy note and the Forget button. Language toggle shows only for the Nova store. A small link "Use a live meeting instead (Chrome)" appears when supported.
3. *Go.* A "what will happen" card ("An AI customer will ask about bank terms. Speak as the rep; Spot On flags anything wrong"), the headphones and mic notes, and one Start button.

**During the call** (`/call`): slim top bar (mode chip, noise chip, clock, status, End call). Left, a pine-dark chat panel (customer left, rep amber, partial lines dimmed). Right, notes as tone cards: ember = wrong or against rules, amber = partly right or can't tell, sage = fixed or correct restatement; each shows the said-vs-actual rows, source, latency, and the "manager alerted" tag. In Talk mode, a "Read this line" card sits above the chat. Ask mode: a floating "Hold Space to ask privately" pill, and the private answer panel. Manager view is a small link. The mic/tab setup overlay and the limit and error banners become Hearthly cards; the demo-video button stays on refusals.

**After the call.** The summary becomes its own panel: counts (checked, fixed, still open), the open items, and three draft cards with Approve and Edit exactly as today.

**Other pages.** Ask the analyst (chat plus evidence), Results (table and stage bars), Manager alerts: same shell, Hearthly cards, chat, chips and buttons. No layout invention.

## Constraints

- Preserve all behaviour: audio, WebSocket events, ask mode, judge token, limits, KB upload and forget, `VITE_ENABLE_BYOD`, `VITE_DEMO_VIDEO_URL`.
- Keep the hook classes and elements the 97 vitest tests query (`.call-list a`, `.setup-msg`, `.setup-actions button`, `.banner`, `.transcript`, `.noise-chip`, `.demo-video`, `.results-table`, `.stage-bar`, `.ask-answer`, and similar); add Hearthly classes beside them. Update tests only where the start flow changes (landing and the Talk card).
- Tokens only (`var(--hy-...)`); no new colours. Hearthly keeps green for "live" only, so correct and fixed use sage. Reuse its icons (orb, spark, shield) since Spot On has none of its own.
- Vercel redeploys on push to `main`. Work on a new branch off `feature/user-kb`; nothing merges to `main` before the checks below pass. No backend deploy needed.
- Fonts come from Google Fonts (Instrument Sans and Serif).

## Implementation plan

1. **Branch and vendor.** `feature/redesign` off `feature/user-kb`. Copy `hearthly.css` and the sprite into `web/src/hearthly/` with a version comment; link the fonts and load the sprite in `index.html`; wrap `#app` in `.hy`. Retire `styles.css` rules as each view moves over.
2. **Shell.** Header, footer and status chip as a shared helper used by every view.
3. **Start flow.** Rebuild `landing.ts` and `talkCard` as the three-step flow, reusing `loadCalls`, `callUrl`, the `kb.ts` functions and `kb-qa`. Add the Quick demo link. Update `landing.test.ts` and the Talk card tests.
4. **Call screen.** Restyle `call.ts` markup and `styles` only (top bar, chat, notes, script card, ask pill, overlays, banners). No logic changes.
5. **Summary, manager, Ask, Results.** Restyle with the same components.
6. **Verify.** `npm test`, `npm run build`, and the Python suite untouched. In the browser: run a replay and a Talk call at desktop and phone width, an upload, a limit banner, keyboard focus and reduced motion. Screenshot the main screens.
7. **Ship.** Preview deployment from the branch first; merge to `main` only after Ratan has seen it, and keep the `VITE_ENABLE_BYOD` flag behaviour as it is.

## Left to the builder

Exact copy on the "what will happen" card; step transitions; how the stepper looks on a phone; whether the Quick demo uses `demo-en` or a mistakes call (default `demo-en`).
