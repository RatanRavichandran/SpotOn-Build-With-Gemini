# Spot On — One-Day Build Design

**Date:** 4 Dec 2026 · **Owner:** Ratan Ravichandran (solo) · **Status:** approved by Ratan, 4 Dec 2026
**Inputs:** `HANDOFF.md` (spec), `Spot_On_Idea_Submission.pdf` (what was promised to judges)

---

## 1. Intent and why

Spot On has been shortlisted for Build with Gemini, Challenge 3 (Customer and Frontline Voice Agents). The goal is to **win**. To do that, the prototype must:

1. **Deliver every feature promised in the idea deck**, live on a public URL that judges open and use themselves, with no login and no second person.
2. **Make the deck's architecture real.** It promised Cloud Run, ADK, Agent Engine, Firestore, Vertex AI Search, BigQuery and Gemini Enterprise. Gemini Enterprise capability is 25% of the score, and the stack is how we earn it.
3. **Show multiple languages.** Hinglish is in scope, as the answer to the regional-language requirement.

Judging weights: use case 20% · Gemini Enterprise capability 25% · product quality 25% · innovation and presentation 20% · LinkedIn UGC 10%.

**Time:** one working day, solo with Claude Code. **Money:** a GCP billing account with $100 of credit.

## 2. Goals

Each goal is tied to the deck slide that promised it.

| # | Goal | Deck |
|---|---|---|
| G1 | Public URL on **Vercel**; landing page with two ways in: **Replay a scripted call** or **Talk as the rep** | — (user requirement) |
| G2 | Live two-column transcript, product names spelled right (custom vocabulary) | s4, s6 |
| G3 | Spotter finds 9 statement types | s4 |
| G4 | ADK checker agent with 6 tools over Firestore, plus Vertex AI Search; JSON output with a source; no source → retry | s5, s9 |
| G5 | Plain-code decide: correct → quiet; partly right / can't tell (HIGH) → yellow; wrong / against rules → red; fixed → green | s5 |
| G6 | Manager hand-off: a HIGH note unfixed for 20 s → alert on the manager screen | s4, s11 |
| G7 | Ask mode: hold a button, ask by voice, hear the spoken answer | s4, s11 |
| G8 | After-call agent on **Agent Engine**: summary, plus a CRM note, review case and follow-up message, each approved by a click | s5, s9, s11 |
| G9 | Call-analyst agent on **Agent Engine**, reading **BigQuery**, **registered in a Gemini Enterprise app**, and also reachable from a public "Ask about all calls" page | s4, s9 |
| G10 | English and **Hinglish** calls | s11 |
| G11 | **12 scripted test calls** (with office/street noise and talk-over variants), scored for mistakes found, false alarms, speed, fixes and cost per minute; results shown on a public page | s11 |
| G12 | One engine; everything electronics-specific lives in a config pack | s3 |
| G13 | About 3 s from the end of a sentence to its note (target; measured and shown honestly) | s5 |

## 3. Non-goals

Telephony, a real CRM, user accounts, multi-store, and a second vertical config pack. The engine supports a second pack, but we don't build one.

## 4. Anti-goals

Any of these makes it a failure even if the rest works:

- **The customer side ever speaks**, or Spot On ever speaks into the call. Ask-mode audio goes only to the rep.
- **Notes on correct statements.** False alarms ruin the "silent unless wrong" USP.
- **API keys or credentials in the browser.**
- **The demo breaks while judges are using it** (evaluation runs 7–13 Dec): cold starts, an expired token, or the quota running out.
- **A stranger burns the $100.**
- **Claiming something in the deck that isn't actually running.** If something can't run, we say so plainly in the UI or video.

## 5. Constraints

- Models: `gemini-3.8-live`, `gemini-3.5-flash-lite` (spotter), `gemini-3.8-flash` (checker, after-call, analyst). **Never** `gemini-live-2.5-*` (retires 13 Dec, during judging). Model IDs and API shapes are checked against current docs before coding.
- Live audio in: 16 kHz, 16-bit little-endian mono PCM, sent in 20–100 ms chunks. Out: 24 kHz. `response_modalities` can't be TEXT.
- Tab-audio capture works only in desktop Chrome. The two judge modes don't depend on it.
- All demo data is invented. Code is written from scratch.

### Starting state (4 Dec)

| Have | Missing (Ratan does these, with exact steps from Claude, before the build needs them) |
|---|---|
| GCP project with billing and the $100 credit; gcloud CLI installed | gcloud signed in (`gcloud auth login` + `gcloud auth application-default login`) |
| Vercel account | Gemini API key (backup path only; create in AI Studio on the same project) |
| GitHub account | Gemini Live concurrent-session quota: check it, and request an increase early if it's under ~15 |

No code or GCP resources exist yet.

## 6. Approaches considered

| | Approach | Trade-off |
|---|---|---|
| **A (chosen)** | **Vercel front end + Cloud Run back end + Agent Engine agents** | Matches slide 7 exactly and keeps every deck claim true. The most moving parts for one day. |
| B | Everything on Vercel; browser connects to Gemini Live with short-lived tokens; Vercel functions check | Fastest, but drops Cloud Run, Agent Engine and Gemini Enterprise, which guts the 25% criterion and contradicts the deck. |
| C | Vercel front end; browser connects directly to Gemini Live; Cloud Run for checking and agents | Less lag, but depends on short-lived tokens on the Gemini API and on `gemini-3.8-live` being offered there, neither of which is confirmed. Kept as a fallback for the live path only. |

**Ratan picked A.**

## 7. Design

### 7.1 System

```
Judge's browser (Vercel: Vite + TypeScript)
  ├─ Landing → choose Replay (English/Hinglish call) or Talk as rep
  ├─ Rep screen ── WebSocket wss://<cloud-run>/ws/call/{id} ── binary PCM frames tagged rep|customer
  │                                                         ◄─ JSON events: transcript, note, note_update, alert, ask_audio, summary
  ├─ Manager panel (same page, slide-out) + /manager/{id} route for a second tab
  ├─ After-call screen (summary + 3 drafts with Approve)
  ├─ Ask about all calls (chat → backend → call-analyst on Agent Engine)
  └─ Results (test-set numbers + architecture diagram)

Cloud Run (FastAPI, asia-south1, one asyncio TaskGroup per call)
  ├─ 2× Gemini Live sessions (rep / customer): input transcription + custom vocabulary
  ├─ Turn grouper (700 ms silence or turn-complete; join if spotter says needs_more_context, max 2)
  ├─ Spotter (flash-lite, JSON schema)
  ├─ Checker (ADK agent, in-process; 6 tools + search_docs) → Firestore, Vertex AI Search
  ├─ Decide (plain code; dedupe 60 s; 20 s manager timers; fix detection)
  ├─ Ask mode (short-lived Live session with the same read-only tools; audio back to the browser only)
  ├─ Logger → Firestore (call record) + BigQuery (one row per statement)
  └─ At hang-up → after-call agent (Agent Engine) → summary event

Agent Engine: after_call agent, call_analyst agent (BigQuery tool) → registered in Gemini Enterprise app
```

The checker runs **inside Cloud Run** rather than on Agent Engine because it is on the latency-critical path. It is still an ADK agent. This matches slide 7, where only the after-call and call-analyst agents sit on Agent Engine.

### 7.2 The two ways in

**Replay a scripted call.** The judge picks a call: "Demo call (English)", "Demo call (Hinglish)", or one from the test set. The browser loads two pre-rendered WAVs (rep and customer) from Vercel's static files. It plays them mixed through the speakers so the judge hears the call, and streams each as 16 kHz PCM to the backend in real time. The pipeline is fully live: only the audio is pre-recorded.

**Talk as the rep.** The judge allows the mic. A script panel shows the next rep line to read, which steers them through the planted mistakes, though they can say anything. The customer side is a sequence of pre-recorded clips. When the backend reports a closed rep turn, the next customer clip plays and is streamed as the customer stream. Ask mode works here with the real mic. An English and a Hinglish script are both offered.

**Live call (bonus, not on the landing page's main path).** Mic plus a captured Chrome tab (Meet or WhatsApp Web), as in the original spec. It's cheap once the pipeline exists, and it's shown in the video.

### 7.3 Statement pipeline

As specified in HANDOFF.md §5, unchanged: turn grouping → spotter → checker → decide. The output schema, result values, seriousness levels, decide table, 0.6 confidence floor, 60 s dedupe, sequence-numbered notes and fix detection (a note turns green and its 20 s timer is cancelled) are all as specified there.

**Hinglish:** custom vocabulary includes Hindi words such as *EMI, kitna, milega, wapas*. The spotter and checker prompts state that input may be code-mixed Hindi-English in either Roman or Devanagari script. `say_this` is written in the language of the rep's turn. All other note fields are English.

**Customer-side Live session:** its system instruction says to transcribe only. Any audio it produces is discarded on the server and never sent to the browser. The builder should check whether the Live config can suppress model turns entirely, to save output tokens.

### 7.4 Screens

The rep screen follows the deck wireframe (slide 6): a header showing "Call with Priya Nair · timer · LIVE"; the transcript on the left (customer in grey, rep in blue, the flagged turn outlined in the note's colour); notes on the right; and **Hold to ask** and **End call** buttons.

The manager panel slides out on the same screen so a solo judge sees the alert land. It shows: alert, said, right fact, seconds unfixed, and a **Mark seen** button.

The after-call screen shows the summary (what was checked, what was fixed, what's still open) and three draft cards (CRM note, review case, follow-up message), each with **Approve** and **Edit**. Approving writes to the Firestore `actions` collection, our stand-in CRM, and shows "Saved to CRM".

### 7.5 Data

As in HANDOFF.md §7: 6 products, 5 offers (incl. OFF-12), exchange grid, stock (Nova X 5G blue 256 GB at Koramangala), delivery by pincode, 5 customers (incl. Priya Nair with no extended warranty), and 6 store rules (incl. 7-day returns with the box unopened). Spec sheets and one store-policy PDF go into a Vertex AI Search datastore.

**BigQuery is pre-seeded with the 12 test-call runs**, so "Ask about all calls" has real history from day one. Every judge's call is appended with a `source` column (`test` | `replay` | `talk` | `live`). The call-analyst agent's tools read only statement-level fields (type, product, result, seriousness, fixed, timestamps) and never return raw transcript text from `talk` or `live` calls, so one judge's own speech never shows up in another visitor's answers.

### 7.6 Gemini Enterprise

The call-analyst agent is deployed on Agent Engine and registered in a Gemini Enterprise app in the same project. Judges can't sign in to that app, so:

- (a) The public **Ask about all calls** page sends questions to the same Agent Engine agent through the backend.
- (b) The video and README show the agent answering inside Gemini Enterprise, with a screenshot.

**Decided (Ratan):** Gemini Enterprise is paid for from the $100 credit if no free trial is offered; one seat is enough. Set it up first thing. If billing shows the credit doesn't cover the licence, stop and tell Ratan before buying anything. The fallback is (a) plus the ADK web UI, stated honestly.

### 7.7 Hosting, security and cost guard

- **Vercel:** static Vite build. Its only setting is `VITE_BACKEND_URL`. It holds no secrets.
- **Cloud Run:** `asia-south1` (Mumbai); WebSocket support; request timeout 3600 s; session affinity on; **min instances 1** during 6–13 Dec so judges never hit a cold start; max instances 3. It authenticates to Vertex AI and Agent Engine as its service account.
- **Models:** Vertex AI via the service account, so there is no key to leak. A Gemini API key in Secret Manager can be switched on with `GOOGLE_GENAI_USE_VERTEXAI=false`, as the fallback if a model isn't available on Vertex in our region. The Live session's Vertex region is whichever is closest to India that serves `gemini-3.8-live`; latency is measured.
- **Abuse limits:** 3 calls per IP per hour; a hard 5-minute cap per call; at most 5 calls at once (others get "busy, try a replay video"); a GCP budget alert at $60. CORS is restricted to the Vercel domain.
- **Expected spend:** about $0.04 per call-minute in model cost (deck slide 10), plus one always-on Cloud Run instance (about $1–2 a day). Well inside $100.

### 7.8 Testing and the numbers

12 call scripts in `tests/calls/*.json`: 4 clean, 6 with 2–4 planted mistakes, 2 all-correct, and at least 2 in Hinglish. They're rendered with Gemini TTS, one WAV per side.

**Store-floor noise (team feedback: test speed and false alarms under realistic store-floor chatter).** Each call is also rendered with **store-floor background**: babble from other shoppers and staff, PA announcements and in-store music, mixed at about 20 dB and 10 dB SNR. There are also 2 talk-over calls. Background *speech* is the hard case, because it can be transcribed as a turn and produce false alarms. The noise is generated: babble is several Gemini-TTS voices with unrelated lines layered together. Calls run **clean versus store-floor** so the gap is visible.

`scripts/replay.py` sends the calls through the same WebSocket the browser uses. `scripts/score.py` reports, **for clean and for each noise level**: mistakes found, right result, **false alarms per call**, **end-to-end latency (typical and worst 10%) from the end of the sentence to the note, split by stage (turn close, spot, check, push)**, fixes noticed, and cost per minute. The results go on the public **Results** page and into the video, whatever they turn out to be.

**Judges can try the noise themselves:** replay mode has a **Store-floor noise** toggle (off / busy / very busy). It mixes the babble track into both streams in the browser before streaming, so a judge can watch the notes still land, and how long they take, in a noisy store. Each note shows its own latency ("2.6 s") in small text.

**Ask mode in an earpiece (team feedback).** Ask-mode audio plays only on the rep's output device. In replay, the call audio ducks while the answer plays, and an earpiece icon marks it as private to the rep. The video shows it with real earphones and the customer audio on a separate device, so it's clear the customer can't hear it. The post-call Gemini Enterprise analytics are G9.

### 7.9 Repo layout

As in HANDOFF.md §13, with `web/` as the Vite + TypeScript app deployed to Vercel, plus `deploy/` for the Cloud Run and Agent Engine scripts.

### 7.10 Build order for the day

The aim is a deployed vertical slice early, then features added onto it:

1. **GCP setup** and a **check for Gemini Enterprise access**; kick off the Vertex AI Search import early (indexing takes time); seed Firestore and BigQuery.
2. **Live path end to end, deployed:** Vercel page → Cloud Run → 2 Live sessions → transcript, in **replay mode**.
3. Spotter, checker, decide, notes, logging → demo moments 1, 4 and 6.
4. Manager alerts, fix detection, customer fact, talk-as-rep mode, Ask mode.
5. Agent Engine: after-call agent, call analyst, Gemini Enterprise registration, Ask about all calls page.
6. TTS of the 12 test calls, the harness and the Results page; Hinglish.
7. Abuse limits, min instances, budget alert, final deploy, README.
8. Video and LinkedIn post. These may spill into the next day.

**If the day runs short, cut in this order:** live-call (tab capture) mode → the 10 dB noise level and talk-over calls → the test set shrinks from 12 to 6. Never cut Gemini Enterprise, Hinglish, either of the judges' two modes, Ask mode, or **store-floor noise testing with latency and false-alarm numbers**. Team feedback asked for all of these by name.

## 8. Calls made by Claude (not decided by Ratan)

- Vite + TypeScript front end (no React). It's two screens plus audio code.
- The checker runs inside Cloud Run, not on Agent Engine, for latency.
- Vertex AI with a service account is the default; the Gemini API key is a switchable fallback.
- The manager view is a slide-out panel plus its own route, so a solo judge sees the hand-off.
- Ask mode uses a separate short-lived Live session.
- "CRM" means a Firestore `actions` collection.
- BigQuery is pre-seeded with the test-call runs.
- Abuse limits: 3 calls per IP per hour, 5-minute cap, 5 calls at once, $60 budget alert.
- `say_this` is in the language of the rep's turn.
- BigQuery rows carry a `source` column; the analyst never returns raw transcripts from judges' own talk or live calls.

## 9. Left to the builder

Prompt wording, visual styling within the wireframe, exact seed values beyond the planted facts, the 12 script texts, TTS voices, and internal module boundaries.
