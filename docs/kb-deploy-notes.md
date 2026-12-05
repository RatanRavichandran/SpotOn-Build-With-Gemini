# Bring your own document: deploy and rollback notes

Status: built on branch `feature/user-kb`; not deployed, not claimed in the README. Measured results
come from `scripts/eval_kb.py` (claim level, see below).

## What is new

- `backend/kb.py` (read PDF, chunk, embed, profile, store, forget), `backend/customer.py` (AI customer),
  `agents/checker/kbcheck.py` (passages and quote verification), `config/packs/document.yaml`.
- API: `POST /api/kb` (raw PDF body, 5 uploads per IP per day, `kb_uploads_per_ip_day`), `POST /api/kb/forget`
  (key in the Authorization header), `GET /api/kb/samples` (shared samples only). Calls start with
  `{"mode": "kb", "kb_id": ...}`; an unknown or expired key ends the call with reason `kb_unavailable`.
- Web: the "Bring your own data" card, hidden unless `VITE_ENABLE_BYOD=true` is set in Vercel.
- The store path is untouched: with no `kb_id` the Nova prompts, pack and checker run exactly as before
  (see `tests/test_kbcheck.py::test_nova_prompts_are_unchanged_by_the_document_work`).

## One-time setup in the project (Ratan runs these; the agent cannot grant them)

1. Firestore TTL, so uploads vanish after 24 hours even if nobody presses Forget:
   `gcloud firestore fields ttls update expires_at --collection-group=kb --enable-ttl`
   `gcloud firestore fields ttls update expires_at --collection-group=kb_chunks --enable-ttl`
   (The backend also refuses any document past `expires_at`, so a late TTL sweep only costs storage.)
2. Shared samples: `python -m scripts.ingest_samples` (uses `data/samples/*.pdf`).
3. The service account already used for Firestore and Vertex needs nothing new. Embeddings use
   `text-embedding-005` in asia-south1; the profile call uses the checker model from `global`.

## Gate before traffic moves (from the plan)

pytest and vitest green; `scripts/eval_kb.py` numbers recorded; the 36 sample-store calls re-run on a
no-traffic revision with no change in found, false alarms and latency; rollback ready:
`gcloud run services update-traffic spot-on-api --to-revisions=spot-on-api-00007-9ms=100`.
Deploy the backend first, verify `/api/kb/samples` and one document call, then set `VITE_ENABLE_BYOD=true`.

## Tables (5 Dec, after the first tester call)

Long tables were read badly: each row became one run of words (columns blurred), a wrapped cell became a stray
line, the column names were only on the first page, and meaning-only search could not find a company name among
hundreds of rows that all say the same category. What changed (`backend/tables.py`, no document-specific rules):
- layout-mode extraction; columns from the gaps that are empty on every row of a table; rows written `a | b | c`;
  wrapped cells rejoined; a `Columns:` line repeated on every passage of a table, carried to later pages that have
  no header of their own when the column count matches; plain text is used if the layout reading loses any text.
- retrieval merges meaning search with a rare-word match (reciprocal rank fusion), so a name or number is found.
- the checker is told to quote the whole row and name the column, because a quote that joins a column name to a
  cell is not text in the document and is rejected.
- a correct restatement now turns a document note green when it cites the same passage (document calls have no
  product id, so the old rule never fired).

Checked on a 23-page, 829-row vendor list (kept out of the repo): 828 rows split into exactly the five columns; no
word lost on it or on the four samples. Same claim-level evaluation, three runs after the change (the runs differ
by one or two claims, so read them as a range): mistakes found 34-35/36 (was 33/36), correct claims wrongly flagged
1-2/34 (was 1/34), claims the document does not cover left quiet 6-7/10 (was 8/10). Quotes rejected as not verbatim:
3, then 1, then 0 across the runs. Known limits: a row with an empty cell in a table with no blank lines between rows
can be merged into the row above; two cells that touch in the PDF stay one cell; the "not stated" claims remain the
weakest case.

## Honest limits to keep in the README

- Documents are session-private by an unguessable key, not account-level security: anyone who learns a key
  can use it until it expires. Do not call it secure storage.
- The AI customer is a demo simulation, not tested on real phone calls; it needs headphones (it hears the rep
  through the microphone and will loop on speakers).
- Retrieval can miss a clause; a claim whose passage is not retrieved comes back "can't verify", never "wrong".
- English only for documents in this version.

## Measured so far (5 Dec, `python -m scripts.eval_kb <doc>`, real models, claim level)

These are 90 isolated claims over four invented documents, not spoken calls: transcription and spotting are not
in the loop. One run each after the last chunking change (2000-character passages, top 5), so small-sample and
run-to-run noise apply. The FamilySpan prompt wording about "not stated" was adjusted after seeing its misses.

| Document | Planted mistakes found | Correct claims wrongly flagged | Not in document, left quiet |
|---|---|---|---|
| FamilySpan health policy (6 pages) | 8/8 | 0/6 | 0/2 |
| Velqora mobile plans (6 pages) | 8/9 | 0/9 | 3/3 |
| Orvessan bank terms (6 pages) | 7/9 | 0/9 | 2/2 |
| Tervelune laptops (6 pages) | 10/10 | 1/10 | 3/3 |
| **Total** | **33/36** | **1/34** | **8/10** |

What the misses were:
- Orvessan: "Meridian foreign currency fee is 2.25 percent" was accepted as correct. 2.25 percent is the Atlas column; the
  table text loses its columns when read, so the checker sometimes picks the wrong column. This is a real wrong accept.
  "Aster has 5 free withdrawals" came back "can't tell".
- Velqora: "pay-as-you-go roaming charges apply" came back "can't tell" (the guide says there are none).
- Tervelune: one false alarm on "only the Orelven and Serynd models support external display", which the guide supports.
- FamilySpan: both "not in the document" claims (a premium the guide does not list, a toll-free number) were called
  WRONG because the guide says such details are "not stated" or "not provided". The phone-number label is arguably ambiguous.

Before the chunking change (1400 characters) the Velqora, Orvessan and Tervelune runs had more "can't tell" misses
on claims whose table row was split across passages. A question I had mislabelled as a claim was removed from the Orvessan set.

Not yet measured: spoken calls with the AI customer (the customer itself was checked live: it greets, speaks from the
question bank, returns audio and a transcript), the 36-call store regression, and latency of a document check on Cloud Run.
Running several documents in one process once stalled past 8 minutes; each alone takes 1 to 3 minutes. Not diagnosed:
check it on the staging revision.

## Deploying without sending traffic

`NO_TRAFFIC=1 bash deploy/cloudrun.sh <project> <origin>` deploys a revision tagged `kb-staging` that receives no live
traffic (it prints the tag URL). For a browser test from `npm run dev`, pass `http://localhost:5173` as the origin and
point `VITE_BACKEND_URL` at the tag URL as `wss://`. Send traffic later with `gcloud run services update-traffic spot-on-api --to-latest`.
