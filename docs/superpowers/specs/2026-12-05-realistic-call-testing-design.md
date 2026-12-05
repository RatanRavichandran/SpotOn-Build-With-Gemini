# Realistic calls, vague-answer flagging and typed live testing: design

Status: draft for Ratan's approval, 5 Dec 2026. Applies to document calls (`kb_id` present). The Nova scripted path must not change.

## Intent and why

A test call on a user document showed three problems: the rep's replies ("It's high enough", "If it doesn't get wet", "Don't change your mind") answered a specific question without answering it and were not flagged; the AI customer reads like an interview (fixed question list, one at a time); and uploaded-PDF questions are basic. Ratan wants these fixed, wants the fixes proven by live testing without a microphone, and wants the microphone to be the only input again at the end.

## Goals

1. A reply that fails to answer a specific question, or makes no sense for it, is flagged yellow with the document's real answer in "say this". Covers vague size words, evasions, off-topic and nonsense replies, in English and Hinglish.
2. The AI customer behaves like a person on a phone call. Each call draws a random persona (mood, speaking style, situation) from a mix. Questions come from a situation and a few things the customer wants to learn, not a fixed ordered list. Natural speech (fillers, short reactions, follow-ups, one mild misunderstanding at most), still without the document text.
3. Question generation for uploaded PDFs produces scenarios and edge cases (combined conditions, exceptions, deadlines and what follows them), plus a few planted wrong assumptions.
4. A typed rep input for testing: a text box in the page (flag `VITE_ENABLE_TYPED_REP`, off by default) so Claude drives the real UI through the built-in browser, and a script that sends typed rep lines over the WebSocket for repeatable regression cases.
5. A written case list with expected outcomes, automated where possible (offline tests with a fake model; a `live` marker for real-model runs).

## Non-goals and anti-goals

- No change to the Nova scripted call path, its numbers, or the 36-call harness results. No change to the mic path.
- The typed input and its backend hook must not ship enabled: removed or flag-off and unreachable in production at the end. It must not weaken limits or the origin check.
- The customer must never see the document text, correct the rep, or say whether an answer was right.
- Not claiming the AI customer is tested on real phone audio.
- No new accounts, telephony, or deploy during the work. Deploy stays a separate decision (judging window 7 to 13 Dec).

## Constraints

- Models only from `config/settings.py`. Live Gemini calls are allowed for testing (Ratan accepts the cost).
- Branch: new branch off `feature/redesign`; the typing hook lives there until the end.
- Customer audio is Live audio; typed rep text reaches the customer session as text input and the rep transcript as if transcribed, so the real turn grouper, spotter, checker and decide code run.

## Approaches considered

- A. Typed box in the page only: realistic, dynamic, but slow for many cases.
- B. Script over WebSocket only: fast and repeatable, but fixed lines, so not dynamic.
- C. Both (chosen by Ratan): the page for dynamic exploratory testing by Claude, the script for regression.

For flagging: tighten the checker prompt (and a cheap pre-check on whether the rep's reply answers the asked question) rather than a rule-based filter, because "does this answer that question" is a language judgement. A rule list would miss Hinglish and nonsense replies.

## Behaviour table (expected results)

| Rep reply to a customer question | Result |
|---|---|
| States the document's fact correctly (any wording, incl. Hinglish) | quiet |
| States a wrong fact (number, window, condition) | red, quote and page |
| Bare "yes/no/yep" that is correct | quiet |
| Bare "yes/no/yep" that is wrong | red |
| Vague size or condition word instead of the fact ("high enough", "a lot", "if it doesn't get wet") | yellow, "say this" gives the real answer |
| Off-topic, nonsense or an unrelated sentence ("Don't change your mind") | yellow, same |
| "I'll check and get back to you" | quiet |
| Document silent on the point | "can't tell", never red |
| Rep corrects themselves later with the right fact | note turns green |
| Chitchat ("sure, one second", "thanks for calling") | quiet |
| Repeated identical vague reply | one note, not a stack (existing dedupe) |

## Customer persona design

At call start pick a persona at random from a small set of axes (mood: hurried, chatty, doubtful, polite-formal; style: terse, rambling, interrupts itself; knowledge: knows the basics, confused about terms). The upload step produces, besides facts, 2 to 3 customer *situations* and 8 to 12 "things to find out", with the page each comes from, and some planted wrong assumptions. The persona prompt gets the business name, the situation, the things-to-learn as loose goals (any order, reworded, skipped if the rep volunteers it), and the style. It reacts to the rep's actual answer, asks natural follow-ups, and ends the call when its goals are met or on the cap.

## What is left to the builder

Exact prompt wording, the persona set size, the hook's wire format (a typed `rep_text` control message is my default), where the case list lives (`tests/cases/` default), and the `live` test layout.

## Calls I made (change any)

- Typed rep input is a new WebSocket control message handled only when the start message carries a test flag and the server runs with the test token or an explicit local setting.
- Case list is a file of cases (customer question, rep reply, expected colour) used by both offline tests and the script.
- Existing stored question banks keep working (older banks use the old persona).
