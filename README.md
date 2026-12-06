# Spot On

**A silent second pair of ears for frontline calls.** Spot On listens to both sides of a call, checks what the rep says against the company's own records, and puts a quiet note on the rep's screen while the customer is still on the line. When the rep is right, it says nothing.

Built for the Build with Gemini hackathon, Challenge 3 (customer and frontline voice agents). All stores, customers, prices and calls in this project are invented.

**[Try the live app](https://spot-on-build-with-gemini.vercel.app)** · [Design spec](docs/superpowers/specs/2026-12-04-spot-on-design.md) · [Results](#results)

## What it does

- **Catches wrong answers live.** It picks out the factual claims a rep makes (price, offers, stock, delivery, exchange value, warranty, returns, specs, facts about the customer) and checks each against the source of truth. A wrong claim becomes a note with the right fact, where it came from and a line to say.
- **Stays quiet when the rep is right.** A tool that cries wolf gets ignored, so correct statements produce nothing.
- **Escalates serious mistakes.** If a serious error is not fixed within 20 seconds, a manager gets an alert.
- **Works from any policy PDF (document mode).** Upload a warranty guide or fee schedule. An AI customer phones in with questions about it, in English or Hinglish, and you play the rep. If you dodge a question, Spot On shows what the document says, down to the page.
- **Does the paperwork after the call.** A summary plus three drafts (CRM note, review case, follow-up message) that a human approves with one click.
- **Gives managers a trail.** Every statement, whether it was wrong and whether it was fixed, is queryable in Gemini Enterprise.

## Why it matters

A wrong quote costs real money. If a rep quotes the Nova X 5G at 39,999 rupees and the price is 42,999, the gap is 3,000 rupees: the store eats it or loses an annoyed customer. A wrong exchange value, a made-up offer or a wrong return window works the same way. Spot On catches these in the moment and leaves a record. This is arithmetic on invented store data, not a market claim.

## Try it

1. Open the [live app](https://spot-on-build-with-gemini.vercel.app).
2. Pick **Be the rep yourself**, allow the microphone and read the lines shown (or say anything). Hold the button or Space to ask a private question. Or upload a PDF and take a document call.
3. Or pick **Watch a recorded call** (English or Hinglish). Optionally set **Store-floor noise** (Normal or Noisy) first.
4. Afterwards open **Ask about the project** (answers from the code, with links to the lines) and **Results** (measured numbers).

Each visitor gets 20 calls per hour on the live deployment, and at most 8 calls run at once. If a limit is hit, the page says so and points to the recorded demo video.

## How it works

```
Browser (Vercel, Vite + TypeScript)
  ── WebSocket ──>  Cloud Run, asia-south1 (FastAPI, one asyncio task group per call)
                      2 x Gemini Live sessions (rep, customer): input transcription only
                      turn grouper -> spotter -> checker -> decide -> note / manager alert
                      ask mode: short-lived Live session, audio goes only to the rep
                      logger -> Firestore (call record) and BigQuery (one row per statement)
                    Firestore: invented store data    Vertex AI Search: spec sheets, policy PDF
                    Agent Engine: after-call agent, call-analyst agent (read-only BigQuery)
                    Gemini Enterprise: the call analyst is registered there
```

| Stage | What it does |
|---|---|
| **Spotter** (`gemini-3.5-flash-lite`) | Finds statements in a closed turn and returns JSON. |
| **Checker** (`agents/checker/`) | Looks up the records a statement needs in code, then one model call returns the verdict as JSON with sources. A fast regional model answers first; if it fails or takes over 1 s, `gemini-3.8-flash` is asked too and the first valid reply wins. A result with no source is retried once, otherwise it becomes "can't tell". The earlier ADK tool loop is still available (`CHECK_ENGINE=adk`) but was too slow (6 to 12 s). |
| **Decide** (plain code) | Correct is quiet. Partly right, or "can't tell" with high seriousness, is yellow. Wrong or against the rules is red. A later correct statement on the same thing turns the note green. |

- Everything electronics-specific lives in `config/packs/electronics.yaml` (statement types, seriousness, vocabulary, domain prompt).
- Model IDs are set only in `config/settings.py`.

### Document mode

An uploaded PDF is split into chunks, embedded with `text-embedding-005` and stored in Firestore. The model writes a profile for it (title, domain, vocabulary, customer questions and situations). An AI customer, a Gemini Live session, then asks those questions. The same spotter, checker and decide stages check the rep's replies against the retrieved passages, with page numbers.

### After the call

The after-call agent on Vertex AI Agent Engine writes the summary and drafts. Approving a draft writes a record to a Firestore `actions` collection and nothing else; no real CRM is connected.

## Gemini Enterprise

The call-analyst agent runs on Agent Engine and is registered as "Spot On Call Analyst" in a Gemini Enterprise app in the same project. Judges cannot sign in to that app, so the screenshot below shows it. The agent may only run `SELECT` on the `calls` and `statements` tables and never returns raw transcript text from talk or live calls.

The after-call agent is deliberately not registered there: it works only inside a call's own session, so in a general chat it could only answer "record unavailable". The live call path runs on Cloud Run because a streaming phone call cannot go through a chat app; Gemini Enterprise is the managers' and analysts' workspace for the call data.

![Spot On Call Analyst answering inside Gemini Enterprise](docs/media/gemini-enterprise.png)

*The agent answering "Which calls promised no-cost EMI on any card?" over the scripted test calls.*

## Ask about the project

The **Ask about the project** page (`/ask`) answers questions about Spot On's own code and tech stack, and every answer must come from the repository.

- `scripts/build_project_index.py` reads the code and docs, drops any line that looks like a secret (and any file holding a private key; `.env` files are never read), splits the files into chunks of about 50 lines and embeds them. The result is committed as `backend/project_index.json`.
- `POST /api/project-ask` (`backend/project_qa.py`) finds the closest chunks (embedding similarity plus a boost for identifiers and file names) and asks the model (`project_qa_model`) to answer only from those excerpts, citing every claim as `[path:start-end]`. A citation is kept only if it points into lines the model was shown. An answer left without a valid citation is replaced by "I could not find that in Spot On's code". Citations link to the lines on GitHub.
- Limits: the web app's origin only, questions up to 600 characters with up to 4 earlier turns, 30 questions per visitor per hour, 4 at once per instance, 25 s per answer.
- Rebuild the index after changing the code (only changed chunks are embedded again): `set -a; . ./.env; set +a; PYTHONPATH=. python scripts/build_project_index.py`. A test fails while the index is stale, and `deploy/cloudrun.sh` rebuilds it before every deploy.

## Results

Measured on 12 scripted calls (18 planted mistakes, 6 of them later fixed by the rep), 4 Dec 2026, by replaying each call through the backend's WebSocket (`scripts/replay.py`) and scoring with `scripts/score.py`. Raw numbers: `web/public/results.json`.

| | Normal | Noisy (20 dB) |
|---|---|---|
| Mistakes found | 18 / 18 | 11 / 18 |
| Right result | 18 / 18 | 11 / 18 |
| False alarms per call | 0.25 | 0.17 |
| Latency typical (p50) | 3.0 s | 2.5 s |
| Latency slowest 10% (p90) | 4.4 s | 3.7 s |
| Fixes noticed | 6 / 6 | 2 / 6 |
| Cost per minute (estimate) | Rs 3.52 | Rs 3.52 |

How to read this:

- Latency runs from the end of the sentence to the note being created on the server, not including network time to the browser.
- The noisy level (20 dB) is a signal-to-noise ratio against the RMS of the whole clip including silences, so the ratio over speech alone is lower than the label says.
- The noisy level loses mistakes mainly because Live transcription turns background chatter into extra speech attributed to the rep, which corrupts the turns the planted mistakes sit in. Its lower latency is partly because fewer notes are produced; it does not mean noise makes Spot On faster.
- The target is about 3 s: normal p50 meets it, p90 does not.
- Cost is an estimate, not a meter: about $0.04 of model cost per call-minute at 88 INR per USD. The backend does not count tokens.
- Notes are matched to script turns by word overlap and timing. A "false alarm" is a red or yellow note on a turn with no planted mistake. A wrong fact about the customer is yellow by design.
- The test calls are scripted, so these numbers say little about real phone audio.

## Run it locally

Needs Python 3.12, Node, and a Google Cloud project with Vertex AI enabled and application-default credentials (`gcloud auth application-default login`).

```bash
python -m venv .venv && .venv/Scripts/pip install -r requirements.txt   # Windows; use .venv/bin on Linux/macOS
cp .env.example .env                  # fill in GOOGLE_CLOUD_PROJECT etc.; scripts do not load .env themselves
python -m pytest -W error -q          # offline tests; live ones need credentials: pytest -m live
set -a; . ./.env; set +a              # export the variables for scripts and the server
python scripts/seed.py --dry-run      # without --dry-run it writes the invented data to Firestore, BigQuery and Vertex AI Search
uvicorn backend.main:app --port 8080
cd web && cp .env.example .env        # VITE_BACKEND_URL=ws://localhost:8080
npm install && npm run dev            # http://localhost:5173
```

For a local run, set `ALLOWED_ORIGIN=http://localhost:5173` for the backend.

**Deploy:** `bash deploy/cloudrun.sh <PROJECT_ID> <ALLOWED_ORIGIN>` (Cloud Run, min 1 instance, max 3) and Vercel with root `web/`. Agents: `python deploy/agents.py --agent after_call` and `--agent call_analyst`.

**Test calls and noise** are rendered with Gemini TTS: `python scripts/tts_calls.py all` and `python scripts/make_noise.py`. The harness: `python scripts/replay.py --url wss://<host> --call all --noise off` (also `busy`, `very_busy`), then `python scripts/score.py runs/`.

## Testing document calls

`scripts/run_cases.py` runs the written rep replies in `tests/cases/answers.yaml` through a real document call (real spotter, checker and decider; the rep's reply is fed in as if transcribed). It needs Google credentials, as above.

- While fixing something, run the cases you touched: `python scripts/run_cases.py --ids laptop_vague_price,bank_off_topic`.
- Before calling a change done, run the full gate, every case three times, where no case may flip: `python scripts/run_cases.py --repeat 3`. Cases run `--jobs 3` at a time by default.
- The runner pins each sample's profile from `tests/cases/profiles/<pdf name>.json` instead of asking the model at ingest, because a profile written live (temperature 0.4) goes into the prompts and alone made the same code pass one run and fail the next. Chunking, embedding and retrieval stay real.
- `--fresh-profile` writes the profile live, as a real upload does, to probe that variance on purpose (expect about one flip in 87 case runs). `--save-profiles` does the same and saves the new profiles as the pinned ones; review the diff and rerun the gate before committing them.
- The microphone is the only input on a real call; the typed input used during development was removed.

## Abuse limits

- **Per visitor:** 20 calls per hour on the live deployment (`CALLS_PER_IP_HOUR`, code default 3), shared by all modes. At most 8 calls at once (`MAX_CONCURRENT`, code default 5), 5 minutes per call, and CORS and WebSocket origin restricted to the web app.
- **Budget alert:** `deploy/bootstrap.sh` tries to create a $60 budget alert and skips it if no billing account is found, so check with `gcloud billing budgets list`.
- **Approximate ceilings:** limits live in memory per Cloud Run instance and the service may run up to 3, so real ceilings are approximate. Slots free when the WebSocket closes, not after the after-call summary.
- **Client identity:** the visitor is the X-Forwarded-For entry that Cloud Run appends (the last one), not the first, because the first can be forged (`TRUSTED_PROXY_HOPS` if a load balancer is added).
- **Judge link:** if the backend has a `JUDGE_TOKEN` secret (`JUDGE_TOKEN_SECRET` in `deploy/cloudrun.sh`), opening the app as `/?judge=<token>` lifts the per-visitor rate limit for that tab. The page keeps the token in `sessionStorage`, removes it from the address bar and sends it only in the call's start message. It does not lift the concurrent-call limit or change what is logged. With no `JUDGE_TOKEN`, the feature is off.
- **When refused,** the page says why (with the wait in minutes) and shows a button to the demo video if `VITE_DEMO_VIDEO_URL` is set at build time.
- **Test harness:** it has its own secret (`SPOT_ON_TEST_TOKEN`) that skips the per-visitor limit and marks calls as `test`; it still counts against the concurrent limit.
- **Other `deploy/cloudrun.sh` knobs:** `MIN_INSTANCES` (default 1), `CALLS_PER_IP_HOUR`, `MAX_CONCURRENT`.

## What is real and what is not

- All data is invented: products, prices, offers, customers, store rules, the policy PDFs and the 12 scripted calls (voiced with Gemini text-to-speech). Any resemblance to a real store is accidental.
- The "CRM" is a Firestore collection; no real CRM is connected.
- Spot On never speaks into the call. Ask-mode audio is played only to the rep.
- Talk and live calls are transcribed live. The transcript is kept in Firestore for the after-call summary, the BigQuery `text` column is empty for them, and audio is never stored.
- The colours and type are a Google-style design made for the hackathon. Spot On is not an official Google product and uses no Google or Gemini logos.
- **Not done:** telephony, user accounts, multiple stores, a second vertical pack. Live-call mode (tab capture) works only in desktop Chrome and has not been verified against a real meeting.

## Repository map

| Path | What is in it |
|---|---|
| `backend/` | FastAPI app: call pipeline, Live sessions, spotter, decide, limits, document mode, project Q&A |
| `agents/` | Checker, after-call agent, call-analyst agent |
| `config/` | Settings (all model IDs) and the electronics pack |
| `web/` | Vite + TypeScript front end |
| `scripts/` | Seeding, TTS, replay and scoring, case runner, project index |
| `deploy/` | Cloud Run, bootstrap and Agent Engine deployment |
| `tests/` | Offline and live tests, document-call cases and pinned profiles |
| `docs/` | Design spec, plans, media |
