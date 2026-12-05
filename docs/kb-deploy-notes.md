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

## Honest limits to keep in the README

- Documents are session-private by an unguessable key, not account-level security: anyone who learns a key
  can use it until it expires. Do not call it secure storage.
- The AI customer is a demo simulation, not tested on real phone calls; it needs headphones (it hears the rep
  through the microphone and will loop on speakers).
- Retrieval can miss a clause; a claim whose passage is not retrieved comes back "can't verify", never "wrong".
- English only for documents in this version.

## Measured so far (5 Dec, `python -m scripts.eval_kb <doc>`, real models, claim level)

These are isolated claims, not spoken calls: transcription and spotting are not in the loop. Small samples
(41 claims over three documents), run once or twice, and the prompt rule about "not stated" was tightened
after seeing the FamilySpan misses, so treat the FamilySpan row as tuned on its own test set.

| Document | Planted mistakes found | Correct claims wrongly flagged | Not in document, left quiet |
|---|---|---|---|
| Lumenbook guide (5 pages) | 6/6 | 0/5 | 2/2 |
| Voltrail gym terms (5 pages) | 6/6 | 0/5 | 1/1 |
| FamilySpan policy (6 pages) | 8/8 | 0/6 | 0/2 on one run, 1/2 on another |

The FamilySpan misses are "a premium for a family of five" and "a toll-free claims number". The guide says
such details are "not stated" or "not provided", and the checker sometimes reads that as contradicting the claim
(WRONG instead of CANT_TELL). The phone-number label is arguably ambiguous. Not yet measured: spoken calls with
the AI customer (the customer itself was checked live: it greets, speaks from the question bank, returns audio and
a transcript), the 36-call store regression, and latency of a document check on Cloud Run.
Running all three documents in one process once stalled past 8 minutes; each document alone took 1 to 2 minutes.
Not diagnosed: check it on the staging revision.
