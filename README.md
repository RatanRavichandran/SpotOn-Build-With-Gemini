# Spot On

Spot On is a silent second pair of ears for retail phone calls. It listens to both sides of a call, picks out the factual claims the rep makes (price, offers, stock, delivery, exchange value, warranty, returns, specs and facts about the customer), checks each one against the store's own data, and puts a note on the rep's screen while the customer is still on the line. It stays quiet when the rep is right. If a serious mistake is not fixed within 20 seconds, a manager gets an alert. After the call it produces a summary and three drafts (CRM note, review case, follow-up message) that a human approves with a click.

Built for Build with Gemini, Challenge 3 (customer and frontline voice agents). All store data, customers and calls are invented.

- Live app: https://spot-on-build-with-gemini.vercel.app
- Design: `docs/superpowers/specs/2026-12-04-spot-on-design.md`

## Why it matters

A wrong quote costs real money. If a rep quotes the Nova X 5G at 39,999 rupees and the price is 42,999, the gap is 3,000 rupees: the store either eats it or loses an annoyed customer. A wrong exchange value, a made-up offer or a wrong return window works the same way. Spot On catches these while the customer is still on the line, and gives managers a trail of what was said, what was wrong and whether it was fixed. This is arithmetic on invented store data, not a market claim; no real cost figure is asserted here.

## How to use it (judges)

1. Open the live app and pick **Be the rep yourself**, allow the microphone, and read the lines shown (or say anything). Hold the button or Space to ask a private question.
2. Or pick **Watch a recorded call** (English or Hinglish). Optionally set **Store-floor noise** first (off, busy, very busy). Watch notes appear on the planted mistakes and stay quiet on correct statements.
3. Afterwards open **Ask about the project** (questions about how Spot On is built, answered from its code with links to the lines) and **Results** (measured numbers).

Each visitor gets 20 calls per hour on the live deployment, and at most 8 calls run at once. If a limit is hit, the page says so and points to the recorded demo video.

## What runs where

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

- **Spotter** (`gemini-3.5-flash-lite`): finds statements in a closed turn and returns JSON.
- **Checker** (`agents/checker/`): the records a statement needs are looked up in code from Firestore, then one model call returns the verdict as JSON with sources. A fast regional model (`gemini-3.5-flash-lite`) answers first; if it fails or takes over 1 s, `gemini-3.8-flash` is asked too and the first valid reply wins. The earlier ADK tool loop is still available (`CHECK_ENGINE=adk`) but was too slow (6 to 12 s). A result with no source is retried once and otherwise becomes "can't tell".
- **Decide** (plain code): correct is quiet; partly right and "can't tell" with high seriousness are yellow; wrong and against-the-rules are red; a later correct statement on the same thing turns the note green.
- **Everything electronics-specific lives in `config/packs/electronics.yaml`** (statement types, seriousness, vocabulary, domain prompt).
- Model IDs are only set in `config/settings.py`.

## Gemini Enterprise

The call-analyst agent runs on Agent Engine and is registered as "Spot On Call Analyst" in a Gemini Enterprise app in the same project. Judges cannot sign in to that app; the screenshot below shows it there. It may only run `SELECT` on the `calls` and `statements` tables and never returns raw transcript text from talk or live calls.

The after-call agent is deliberately not registered in Gemini Enterprise: it only works inside a call's own session (it checks the call id against session state), so in a general chat it could only answer "record unavailable". The live call path runs on Cloud Run because a streaming phone call cannot go through a chat app; Gemini Enterprise is the managers' and analysts' workspace for the call data.

The agent answering "Which calls promised no-cost EMI on any card?" inside Gemini Enterprise, over the scripted test calls:

![Spot On Call Analyst answering inside Gemini Enterprise](docs/media/gemini-enterprise.png)

## Ask about the project

The **Ask about the project** page (`/ask`) answers questions about Spot On's own code and tech stack. Every answer must come from the repository:

- `scripts/build_project_index.py` reads the code and docs (backend, agents, config, scripts, deploy, tests, `web/src`, this README, the Dockerfile, requirements and the design specs), drops any line that looks like a secret (and any file holding a private key; `.env` files are never read), splits the files into chunks of about 50 lines and embeds them with the same embedding model as uploaded documents. The result is committed as `backend/project_index.json`.
- `POST /api/project-ask` (`backend/project_qa.py`) finds the closest chunks (embedding similarity plus a boost for identifiers and file names in the question) and asks the model (`project_qa_model` in `config/settings.py`) to answer only from those excerpts, citing every claim as `[path:start-end]`. In code, a citation is kept only if it points into lines the model was actually shown; an answer left without a valid citation is replaced by "I could not find that in Spot On's code". Off-topic questions get a one-line refusal. Citations link to the lines on GitHub.
- Limits: the web app's origin only, questions up to 600 characters with up to 4 earlier turns, 30 questions per visitor per hour, 4 at once per instance, 25 s per answer.
- Rebuild the index after changing the code (only changed chunks are embedded again): `set -a; . ./.env; set +a; PYTHONPATH=. python scripts/build_project_index.py`. A test fails while the index is stale, and `deploy/cloudrun.sh` rebuilds it before every deploy.

## Results

Measured on 12 scripted calls (18 planted mistakes, 6 of them later fixed by the rep), 4 Dec 2026, by replaying each call through the backend's WebSocket (`scripts/replay.py`) and scoring with `scripts/score.py`. Raw numbers: `web/public/results.json`.

| | Clean | Busy (20 dB) | Very busy (10 dB) |
|---|---|---|---|
| Mistakes found | 18 / 18 | 11 / 18 | 8 / 18 |
| Right result | 18 / 18 | 11 / 18 | 8 / 18 |
| False alarms per call | 0.25 | 0.17 | 0.25 |
| Latency typical (p50) | 3.0 s | 2.5 s | 2.4 s |
| Latency slowest 10% (p90) | 4.4 s | 3.7 s | 3.0 s |
| Fixes noticed | 6 / 6 | 2 / 6 | 2 / 6 |
| Cost per minute (estimate) | Rs 3.52 | Rs 3.52 | Rs 3.52 |

How to read this:

- Latency is from the end of the sentence to the note being created on the server. It does not include network time to the browser. The "push" stage rounds to 0 because it is stamped just before sending.
- The 20 dB and 10 dB levels are signal-to-noise ratios against the RMS of the whole clip including its silences, so the ratio over speech alone is lower than the label says.
- The noisy levels lose mistakes mainly because the Live transcription turns background chatter into extra speech attributed to the rep, which corrupts the turns the planted mistakes sit in. The latency columns for noisy levels are lower partly because fewer notes are produced, so do not read them as noise making Spot On faster.
- The target is about 3 s; the clean p50 meets it and p90 does not.
- Cost is an estimate, not a meter: about $0.04 of model cost per call-minute (the deck's figure) at 88 INR per USD. The backend does not count tokens.
- Notes are matched to script turns by word overlap and timing, and a "false alarm" is a red or yellow note on a turn with no planted mistake. A found mistake counts a red or yellow note; a wrong fact about the customer is yellow by design.

## Run it locally

Needs Python 3.12 and Node, and a Google Cloud project with Vertex AI enabled and application-default credentials (`gcloud auth application-default login`).

```
python -m venv .venv && .venv/Scripts/pip install -r requirements.txt   # Windows; use .venv/bin on Linux/macOS
cp .env.example .env                  # fill in GOOGLE_CLOUD_PROJECT etc.; scripts do not load .env themselves
python -m pytest -W error -q          # offline tests; live ones need credentials: pytest -m live
set -a; . ./.env; set +a              # export the variables for scripts and the server
python scripts/seed.py --dry-run      # without --dry-run it writes the invented data to Firestore, BigQuery and Vertex AI Search
uvicorn backend.main:app --port 8080
cd web && cp .env.example .env        # VITE_BACKEND_URL=ws://localhost:8080
npm install && npm run dev            # http://localhost:5173
```

For a local run, set `ALLOWED_ORIGIN=http://localhost:5173` for the backend. Deployment: `bash deploy/cloudrun.sh <PROJECT_ID> <ALLOWED_ORIGIN>` (Cloud Run, min 1 instance, max 3) and Vercel with root `web/`. Agents: `python deploy/agents.py --agent after_call` and `--agent call_analyst`.

Test calls and noise are rendered with Gemini TTS: `python scripts/tts_calls.py all` and `python scripts/make_noise.py`. The harness: `python scripts/replay.py --url wss://<host> --call all --noise off` (also `busy`, `very_busy`), then `python scripts/score.py runs/`.

## Testing document calls

`scripts/run_cases.py` runs the written rep replies in `tests/cases/answers.yaml` through a real document call (the real spotter, checker and decider; the rep's reply is fed in as if transcribed). It needs Google credentials, as in "Run it locally" (export `.env` first). While fixing something, run one pass of the cases you touched: `python scripts/run_cases.py --ids laptop_vague_price,bank_off_topic`. Before calling a change done, run the full gate, every case three times, where no case may flip: `python scripts/run_cases.py --repeat 3`. Cases run `--jobs 3` at a time by default. A typed rep input used during development was removed: the microphone is the only input on a call.

The runner pins each sample's profile (title, domain sentence, vocabulary, questions) from `tests/cases/profiles/<pdf name>.json` instead of asking the model at ingest: a profile written live (temperature 0.4) goes into the spotter's and checker's prompts, and it alone made the same code pass one run and fail the next. Chunking, embedding and retrieval stay real. `--fresh-profile` writes the profile live as a real upload does, to probe that variance on purpose (expect about one flip in 87 case runs); `--save-profiles` does the same and saves the new profiles as the pinned ones (review the diff and rerun the gate before committing them).

## Abuse limits

- Per visitor: 20 calls per hour on the live deployment (`CALLS_PER_IP_HOUR`, code default 3), shared by all modes. At most 8 calls at once on the live deployment (`MAX_CONCURRENT`, code default 5), 5 minutes per call, and CORS and WebSocket origin restricted to the web app. `deploy/bootstrap.sh` tries to create a $60 budget alert; it skips that step if no billing account is found, so check with `gcloud billing budgets list`.
- Limits live in memory per Cloud Run instance, and the service may run up to 3 instances, so the real ceilings are approximate. Slots free when the WebSocket closes, not after the after-call summary.
- The visitor is identified by the X-Forwarded-For entry that Cloud Run appends (the last one), not the first, because the first can be forged (`TRUSTED_PROXY_HOPS` if a load balancer is added).
- Judge link: if the backend has a `JUDGE_TOKEN` secret (`JUDGE_TOKEN_SECRET` in `deploy/cloudrun.sh`), opening the web app as `/?judge=<token>` lifts the per-visitor rate limit for that browser tab. The page keeps the token in `sessionStorage`, removes it from the address bar and sends it only in the call's start message. It does not lift the concurrent-call limit, and it does not mark calls as test calls or change what is logged. With no `JUDGE_TOKEN` set, the feature is off.
- When a limit refuses a call, the page says why (with the wait in minutes) and shows a button to the recorded demo video if `VITE_DEMO_VIDEO_URL` is set at build time.
- The test harness has its own secret (`SPOT_ON_TEST_TOKEN`) that also skips the per-visitor limit and marks calls as `test`; it still counts against the concurrent limit.
- Other knobs for `deploy/cloudrun.sh`: `MIN_INSTANCES` (default 1; live deployment uses 2), `CALLS_PER_IP_HOUR`, `MAX_CONCURRENT`.

## What is real and what is not

- All data is invented: products, prices, offers, customers, store rules, the policy PDF and the 12 scripted calls (voiced with Gemini text-to-speech). Any resemblance to a real store is accidental.
- The "CRM" is a Firestore `actions` collection. Approving a draft writes a record there and nothing else; no real CRM is connected.
- Spot On never speaks into the call. Ask-mode audio is played only to the rep.
- The colours and type are a Google-style design made for the hackathon; Spot On is not an official Google product, and it uses no Google or Gemini logos.
- Talk and live calls are transcribed live; the transcript is kept in Firestore for the after-call summary, the BigQuery `text` column is empty for them, and audio is never stored.
- Not done: telephony, user accounts, multiple stores, a second vertical pack. Live-call mode (tab capture) works only in desktop Chrome and has not been verified against a real meeting. The test calls are scripted, so the numbers say little about real phone audio.
