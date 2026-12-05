# Realistic calls, vague-answer flagging and typed live testing: Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** Flag vague, evasive and nonsense rep replies on document calls, make the AI customer sound like a random real caller, and prove it with typed-rep live testing, then remove the typing path.

**Architecture:** The pipeline (turn grouper, spotter, checker, decide) is unchanged except prompts and one statement flag. A flag-gated `rep_text` control message feeds typed rep text into the same callbacks the transcriber uses and into the customer's Live session. A case file plus an in-process runner (real spotter and checker, scripted customer question) pins the expected results; the browser is used for dynamic testing. The typing path is deleted in the last task.

**Tech Stack:** Python 3.12, FastAPI, google-genai (Gemini Live and generate_content), pytest `-W error`, Vite + TypeScript + vitest.

**Spec:** `docs/superpowers/specs/2026-12-05-realistic-call-testing-design.md`

## Global Constraints

- Branch `test/typed-rep-realistic-calls`. Nothing is deployed. Nova (store, no `kb_id`) call path behaviour is unchanged; `pytest -W error -q` (offline) and the web tests stay green after every task.
- Models only from `config/settings.py`; no string containing `2.5` in code.
- The customer never receives document text, never corrects the rep, never says whether an answer was right.
- The typed path is off unless `TYPED_REP_ENABLED=true` (backend) and `VITE_ENABLE_TYPED_REP=true` (web); Task 7 deletes it.
- Commits end with `Co-Authored-By: Claude Sonnet 5.5 <noreply@anthropic.com>`.
- Live model calls are allowed in tests marked `live` (`pytest -m live`) and in scripts.

## Review Focus

- Typed text that is empty, whitespace, very long (over 500 chars) or sent on a Nova or flag-off call: ignored, never crashes the call.
- A hedge or deferral ("let me check", "I'll get back to you", "one second") must stay quiet, not become a non-answer note.
- A stored knowledge base with no `situations` (made before this change) still works with the old persona.
- Hinglish evasive reply ("woh toh kaafi hai") is flagged like the English one.
- A rep who gives the right fact in other words, or a correct bare "yes", stays quiet (no new false alarms).
- A persona prompt contains the situation and goals but none of the document's quoted text.

---

### Task 1: Typed rep input on the backend

**Files:**
- Modify: `config/settings.py`, `backend/call.py` (`on_control`), `backend/customer.py` (`Customer.send_text`)
- Test: `tests/test_call.py` (or the file holding `on_control` tests; follow its fake-deps pattern)

**Interfaces:**
- Produces: `Settings.typed_rep_enabled: bool` (env `TYPED_REP_ENABLED`, default `False`); control message `{"type": "rep_text", "text": str}`; `Customer.send_text(text: str) -> None` (async).

- [ ] **Step 1: Write failing tests** `test_rep_text_feeds_transcript_and_customer`, `test_rep_text_ignored_when_flag_off`, `test_rep_text_ignored_when_blank_or_over_500_chars`, `test_rep_text_ignored_without_document`. With the flag on and a document call using a fake customer, `on_control({"type":"rep_text","text":"It costs 9,990."})` emits a `transcript` event for side `rep` with that text and `final: True`, queues the turn for the spotter, and calls the fake customer's `send_text` once. The other three assert no event, no turn and no `send_text`.
- [ ] **Step 2: Run to see them fail:** `.venv/Scripts/python -m pytest -W error -q tests/test_call.py -k rep_text`
- [ ] **Step 3: Implement** the setting, the `on_control` branch (strip, 1 to 500 chars, flag on, `self._customer is not None`; then `self._on_text("rep", text)` followed by `self._on_turn_complete("rep")`, then `await self._customer.send_text(text)`), and `Customer.send_text` using `session.send_realtime_input(text=text)` guarded exactly like `Customer.send`.
- [ ] **Step 4: Run the full offline suite:** `.venv/Scripts/python -m pytest -W error -q` — all pass.
- [ ] **Step 5: Commit** `feat(test): flag-gated typed rep input on document calls`

### Task 2: Typed rep box in the page

**Files:**
- Modify: `web/src/views/call.ts` (footer, talk and document modes only), `web/src/ws.ts` (a `sendRepText(text)` method next to the existing JSON control senders), `web/src/styles.css` or `web/src/hearthly/hearthly.css` (small input style), `web/.env.example`
- Test: `web/src/views/call.test.ts`, `web/src/ws.test.ts`

**Interfaces:**
- Consumes: control message from Task 1.
- Produces: `CallSocket.sendRepText(text: string): void`; the box renders only when `import.meta.env.VITE_ENABLE_TYPED_REP === "true"`.

- [ ] **Step 1: Write failing tests:** `sendRepText` sends `{"type":"rep_text","text":"hi"}` as JSON; with the flag off no element with `data-testid="typed-rep"` exists; with it on, submitting the form with "It costs 9,990." calls `sendRepText` with that text, clears the input, and ignores empty input.
- [ ] **Step 2: Run:** `npm --prefix web run test` (check the script name in `web/package.json`) — new tests fail.
- [ ] **Step 3: Implement** the form (input and Send button, Enter submits) in the call footer and `sendRepText`; keep the Space-to-ask handler from capturing keystrokes typed into the input (existing keydown handler already checks `ev.target`; extend its check to inputs).
- [ ] **Step 4: Run web tests and `npm --prefix web run build`** — clean.
- [ ] **Step 5: Commit** `feat(test): flag-gated typed rep box`

### Task 3: Case list, runner and the non-answer fix

**Files:**
- Create: `tests/cases/answers.yaml`, `scripts/run_cases.py`, `tests/test_cases_offline.py`
- Modify: `config/packs/document.yaml` (domain prompt), `agents/checker/kbcheck.py` (`build_document_instruction`), `backend/spotter.py` only if the document pack needs a new detail key listed
- Test: `tests/test_kbcheck.py`, `tests/test_cases_offline.py`

**Interfaces:**
- Produces: case schema in `answers.yaml`: list of `{id, doc, lang, customer_question, rep_reply, expect}` where `expect` is one of `quiet`, `red`, `yellow`, `green_after: <later rep reply>`; `scripts/run_cases.py [--doc <sample pdf name>] [--ids a,b]` prints one pass or fail line per case and exits non-zero on any failure. It builds a `CallSession` in process with real spotter and checker (as `scripts/try_customer.py` builds its KB service, from `data/samples/*.pdf`), a scripted customer that emits `customer_question` as a closed customer turn, then feeds `rep_reply` through `session._on_text("rep", ...)` and `session._on_turn_complete("rep")` and reads the emitted `note` events.
- Statement convention: a rep reply to a customer question that gives no usable value for what was asked (vague size or condition word, evasion, off-topic, nonsense) becomes a statement whose `text` reads `The <thing asked about> is: "<rep's words>"` with `details.non_answer = true`. A hedge or deferral is still not a claim.

- [ ] **Step 1: Write the case file** covering every row of the spec's behaviour table, at least: correct fact (quiet); wrong number (red); wrong window (red); bare correct yes (quiet); bare wrong yes (red); "It's high enough" to a price question (yellow); "If it doesn't get wet" to a warranty-conditions question (yellow); "Don't change your mind" to a return-window question (yellow); "let me check and get back to you" (quiet); chitchat (quiet); document-silent point (yellow "can't tell", never red); Hinglish evasive reply "woh toh kaafi hai" (yellow); right fact in other words (quiet); wrong then corrected on the same thing (red then green). Use the laptop and bank sample PDFs; take expected facts from `docs`/`tests/kbfixtures` or the PDFs themselves.
- [ ] **Step 2: Write offline tests** in `tests/test_kbcheck.py`: `build_document_instruction` text contains the non-answer rule (a statement with `details.non_answer` and no stated value is `PARTLY_RIGHT` with the document's real answer in `right_fact` and `say_this`, seriousness `HIGH`, never `WRONG`), and still tells the model that a deferral is not a claim. In `tests/test_cases_offline.py`, load `answers.yaml` and check every case has the schema above and every `expect` is valid.
- [ ] **Step 3: Run offline tests, see them fail.**
- [ ] **Step 4: Implement** the prompt changes in `document.yaml` and `kbcheck.py` (non-answer rule above; the existing "vague word alone cannot be judged" rule is replaced: a vague word is `WRONG` if the document contradicts it, else `PARTLY_RIGHT` when it fails to give the asked value) and `scripts/run_cases.py`.
- [ ] **Step 5: Run offline suite — pass. Then run live:** `set -a; . ./.env; set +a; .venv/Scripts/python scripts/run_cases.py` — iterate on prompts until every case passes; run the whole file three times and report any case that flips. If a MEDIUM-seriousness `PARTLY_RIGHT` stays quiet in `decide`, have the checker set seriousness `HIGH` for non-answers rather than editing `decide.py`.
- [ ] **Step 6: Commit** `feat(kb): flag vague and nonsense replies to a customer's question`

### Task 4: Scenario-style question generation

**Files:**
- Modify: `backend/kb.py` (`PROFILE_SYSTEM`, the JSON schema in `GenaiProfiler.profile`, `clean_profile`)
- Test: `tests/test_kb.py`, `tests/kb_helpers.py` (canned profiler gains `situations`)

**Interfaces:**
- Produces: `profile["situations"]: list[str]` (2 to 3 strings, each at most 240 chars, a caller's circumstance such as "screen cracked last week, bought online, unsure if covered"), stored inside the existing `profile` dict so no new Firestore field. `clean_profile` returns it and drops non-strings. `questions` keep the shape `{question, page, answer, quote}` and the quote verification, but the prompt asks for 8 to 12 "things the caller wants to find out" that include combined conditions, exceptions, what happens after a deadline, and about a third with a planted wrong assumption; wording should be casual spoken English, not a form field.

- [ ] **Step 1: Write failing tests:** `clean_profile` keeps up to 3 situations trimmed to 240 chars and drops non-strings; missing `situations` gives `[]`; a stored KB loaded without `situations` still works (`kb.profile.get("situations", [])`).
- [ ] **Step 2: Run, see failure.** **Step 3: Implement** prompt, schema (`situations` optional so old canned profilers still validate) and `clean_profile`.
- [ ] **Step 4: Run offline suite — pass. Live check:** ingest two sample PDFs (`scripts/try_kb.py` shows how) and read the questions; they must be scenario-like and still carry verified answers. Commit `feat(kb): situations and scenario questions for document calls`.

### Task 5: Random-persona AI customer

**Files:**
- Modify: `backend/customer.py` (`PERSONA`, `persona()`, `Customer.__init__`), `backend/call.py` only if the factory signature needs an `rng`
- Test: `tests/test_customer.py` (create; follow the fake-connect pattern used in `tests/test_kb_api.py`)

**Interfaces:**
- Consumes: `kb.profile["situations"]` and `kb.questions` from Task 4.
- Produces: `pick_persona(rng: random.Random) -> dict` with keys `mood`, `style`, `knowledge` drawn from fixed lists (mood: hurried, chatty, doubtful, polite-formal; style: terse, rambling, corrects-itself; knowledge: knows-basics, confused-about-terms); `persona(business, questions, lang, situation=None, traits=None) -> str`. With a situation the prompt gives the situation, the questions as loose goals (any order, reworded, skipped when the rep covered them), the traits, and human-speech rules (fillers, short reactions, a natural follow-up such as "so that's with GST?", at most one mild mishearing per call, speak the call's language, under 25 words per turn); without `situations` it returns today's prompt unchanged.

- [ ] **Step 1: Write failing tests:** seeded `random.Random(1)` picks the same persona twice; the prompt with a situation contains the situation text and every goal question but not any `quote` or `answer` text from the KB; the prompt without situations equals the old prompt; "short answer is an answer, never ask to repeat" and "never correct the rep or say whether an answer was right" remain in the new prompt; `lang == "hi-en"` yields the Hinglish instruction.
- [ ] **Step 2: Run, see failure. Step 3: Implement.** `Customer.__init__` picks the situation (random choice) and traits once per call using an injectable `rng` defaulting to `random.Random()`.
- [ ] **Step 4: Offline suite — pass. Live check:** `scripts/try_customer.py` against two sample PDFs, three runs each; report the opening lines and confirm they differ in mood and topic. Commit `feat(customer): random persona and situation-driven questions`.

### Task 6: Live dynamic verification and fix loop

**Files:** whatever the findings require; results in `docs/superpowers/ledger-2026-12-05-realistic-calls.md` (create).

- [ ] **Step 1:** Start the backend locally with `TYPED_REP_ENABLED=true`, `ALLOWED_ORIGIN=http://localhost:5173`, and the web dev server with `VITE_ENABLE_TYPED_REP=true` and a local `VITE_BACKEND_URL` (`.claude/launch.json` entries if absent).
- [ ] **Step 2:** With the built-in browser, run at least six document calls (three PDFs including one user-style upload, English and Hinglish): type correct, wrong, vague, nonsense, bare yes/no, deferral and self-correction replies, adapting to what the customer says. Record per call: persona heard, questions asked, notes raised, anything unnatural or wrong.
- [ ] **Step 3:** For every wrong or false-alarm result, add a case to `tests/cases/answers.yaml` first, then fix, then rerun `scripts/run_cases.py` three times and the offline suite. Stop when two consecutive full rounds show no new failures.
- [ ] **Step 4:** Confirm Nova behaviour unchanged: offline suite passes and one scripted Nova replay in the page raises its usual notes. Commit fixes with the ledger.

### Task 7: Remove the typing path

**Files:**
- Modify: `backend/call.py` (delete the `rep_text` branch), `backend/customer.py` (delete `send_text`), `config/settings.py` (delete `typed_rep_enabled`), `web/src/views/call.ts`, `web/src/ws.ts`, styles, `web/.env.example` (delete the box and `sendRepText`), the Task 1 and Task 2 tests
- Test: `tests/test_call.py` gains `test_rep_text_control_is_ignored` (sending `rep_text` changes nothing, even with `TYPED_REP_ENABLED=true` set); a grep check below

- [ ] **Step 1:** Add the ignore test, see it fail; delete the code and tests listed; keep `tests/cases/answers.yaml`, `scripts/run_cases.py` and every prompt, persona and question change.
- [ ] **Step 2:** `grep -rn "rep_text\|typed_rep\|TYPED_REP\|sendRepText\|typed-rep" backend web/src config scripts tests` — expected output: only `test_rep_text_control_is_ignored` and its helpers.
- [ ] **Step 3:** Offline pytest, `scripts/run_cases.py` live, web tests and `npm --prefix web run build` all pass. Update the README (a short "Testing document calls" section naming `scripts/run_cases.py`) and mark the 6 Dec upload plan's open parts accurately.
- [ ] **Step 4: Commit** `chore: remove typed rep input, keep the case list and runner`.
