import asyncio
import logging
from datetime import datetime, timedelta, timezone

import pytest

from backend.kb import KBError, chunk_pages, clean_profile, extract_pages
from tests.kb_helpers import PAGES, UNIQUE, FakeEmbedder, FakeProfiler, Settings, make_pdf, make_service


def run(coro):
    return asyncio.run(coro)


def test_extract_reads_each_page():
    pages = extract_pages(make_pdf(), max_bytes=10**7, max_pages=60)
    assert len(pages) == 3 and "Cove plan" in pages[0] and "Waiting periods" in pages[2]


@pytest.mark.parametrize("data,code", [
    (b"GIF89a" + b"x" * 400, "not_pdf"),
    (b"%PDF-1.4 garbage that is not a pdf", "unreadable"),
    (b"%PDF-" + b"0" * 2000, "unreadable"),
])
def test_extract_refuses_bad_files(data, code):
    with pytest.raises(KBError) as e:
        extract_pages(data, max_bytes=10**7, max_pages=60)
    assert e.value.code == code


def test_extract_limits():
    with pytest.raises(KBError) as e:
        extract_pages(make_pdf(), max_bytes=100, max_pages=60)
    assert e.value.code == "too_large" and e.value.status == 413
    with pytest.raises(KBError) as e:
        extract_pages(make_pdf(), max_bytes=10**7, max_pages=2)
    assert e.value.code == "too_many_pages"


def test_extract_refuses_a_pdf_with_no_text():
    with pytest.raises(KBError) as e:
        extract_pages(make_pdf(["", ""]), max_bytes=10**7, max_pages=60)
    assert e.value.code == "no_text"


def test_chunks_keep_page_and_heading_and_do_not_cross_pages():
    long = "2. Big section\n" + "\n".join(f"Row {i} of the table has a value of {i * 100} rupees." for i in range(80))
    chunks = chunk_pages(["1. Intro\nShort page text.", long])
    assert chunks[0].page == 1 and chunks[0].heading == "1. Intro"
    later = [c for c in chunks if c.page == 2]
    assert len(later) > 1 and all(c.heading == "2. Big section" for c in later)
    assert all(len(c.text) < 2600 for c in chunks)


def test_clean_profile_trims_and_defaults_pages():
    profile, qs = clean_profile({"title": "T" * 300, "vocab": ["a", 5, "b" * 200],
                                 "questions": [{"question": "q1", "page": 99}, {"question": ""}, "junk",
                                               {"question": "q2", "page": 2}]}, n_pages=3)
    assert len(profile["title"]) == 80 and profile["vocab"][0] == "a" and len(profile["vocab"][1]) == 60
    assert [q["page"] for q in qs] == [1, 2]


def test_clean_profile_keeps_up_to_three_trimmed_situations():
    raw = {"situations": ["  screen cracked last week, bought online  ", 7, None, "x" * 300, "",
                          "third", "fourth"]}
    profile, _ = clean_profile(raw, n_pages=3)
    assert profile["situations"] == ["screen cracked last week, bought online", "x" * 240, "third"]


def test_clean_profile_without_situations_gives_an_empty_list():
    assert clean_profile({"title": "T"}, n_pages=1)[0]["situations"] == []
    assert clean_profile({"situations": "not a list"}, n_pages=1)[0]["situations"] == []


def test_situations_are_stored_in_the_profile_and_old_kbs_still_load():
    raw = {**FakeProfiler().raw, "situations": ["wants to cancel a policy bought ten days ago"]}
    svc = make_service(profiler=FakeProfiler(raw))
    out = run(svc.ingest(make_pdf(), "guide.pdf"))
    kb = run(svc.load(out["kb_id"]))
    assert kb.profile["situations"] == ["wants to cancel a policy bought ten days ago"]
    assert out["question_count"] == 3 and "situations" not in out
    old = make_service()  # a canned profiler with no situations at all
    oid = run(old.ingest(make_pdf(), "g.pdf"))["kb_id"]
    meta = old.store.get("kb", oid)
    meta["profile"].pop("situations", None)  # as a bank stored before situations existed
    old.store.put("kb", oid, meta)
    kb = run(old.load(oid))
    assert kb.profile.get("situations", []) == [] and len(kb.questions) == 3
    assert old.pack_for(kb).vocab[:2] == ["Cove", "Sprout"]


def test_answers_are_kept_only_when_their_quote_is_in_the_document():
    svc = make_service()
    out = run(svc.ingest(make_pdf(), "guide.pdf"))
    qa = out["qa"]
    assert qa[0] == {"question": "What is the Cove premium?", "answer": "The Cove premium is Rs. 9,990.", "page": 1}
    assert qa[1]["answer"].startswith("Yes, within 15 days") and qa[1]["page"] == 2  # whitespace-insensitive
    assert qa[2]["answer"] == ""  # invented quote: no answer shown
    assert "quote" not in qa[0]
    assert clean_profile({"questions": [{"question": "q", "answer": "a", "quote": "premium of Rs. 9,990"}]}, 3)[1][0]["answer"] == ""


def test_ingest_then_load_and_retrieve():
    svc = make_service()
    out = run(svc.ingest(make_pdf(), "guide.pdf"))
    assert len(out["kb_id"]) == 22 and out["pages"] == 3 and out["title"] == "Test Guide"
    assert out["sample_questions"][0] == "What is the Cove premium?"
    kb = run(svc.load(out["kb_id"]))
    vec = run(FakeEmbedder().embed(["What is the cancellation refund fee"], query=True))[0]
    top, _ = kb.top(vec)[0]
    assert top.page == 2 and "Rs. 250" in top.text


def test_load_refuses_unknown_malformed_and_expired_ids():
    store_svc = make_service()
    out = run(store_svc.ingest(make_pdf(), "g.pdf"))
    assert run(store_svc.load("A" * 22)) is None
    assert run(store_svc.load("../etc")) is None and run(store_svc.load(None)) is None
    meta = store_svc.store.get("kb", out["kb_id"])
    meta["expires_at"] = datetime.now(timezone.utc) - timedelta(seconds=1)
    store_svc._cache.clear()
    assert run(store_svc.load(out["kb_id"])) is None


def test_forget_deletes_everything_and_never_a_sample():
    svc = make_service()
    out = run(svc.ingest(make_pdf(), "g.pdf"))
    assert run(svc.forget(out["kb_id"])) is True
    assert run(svc.load(out["kb_id"])) is None
    assert svc.store.query("kb_chunks") == [] and svc.store.query("kb") == []
    run(svc.ingest_sample("sample-guide", make_pdf()))
    assert run(svc.forget("sample-guide")) is False
    assert run(svc.load("sample-guide")) is not None


def test_sample_has_no_expiry_and_uploads_do():
    svc = make_service()
    run(svc.ingest_sample("sample-guide", make_pdf()))
    out = run(svc.ingest(make_pdf(), "g.pdf"))
    assert "expires_at" not in svc.store.get("kb", "sample-guide")
    assert svc.store.get("kb", out["kb_id"])["expires_at"] > datetime.now(timezone.utc)


def test_live_document_cap():
    s = Settings()
    s.kb_max_live = 1
    svc = make_service(settings=s)
    run(svc.ingest(make_pdf(), "a.pdf"))
    with pytest.raises(KBError) as e:
        run(svc.ingest(make_pdf(), "b.pdf"))
    assert e.value.code == "busy"


def test_model_failure_is_a_stable_error_without_leaking_text(caplog):
    class Boom:
        async def profile(self, pages):
            raise RuntimeError(f"model said: {pages[0][:50]}")
    svc = make_service(profiler=Boom())
    with caplog.at_level(logging.DEBUG), pytest.raises(KBError) as e:
        run(svc.ingest(make_pdf(), "g.pdf"))
    assert e.value.code == "processing"
    assert UNIQUE not in caplog.text and "Cove" not in caplog.text


def test_no_log_line_carries_document_text(caplog):
    svc = make_service()
    with caplog.at_level(logging.DEBUG):
        out = run(svc.ingest(make_pdf(), "g.pdf"))
        run(svc.load(out["kb_id"]))
        run(svc.forget(out["kb_id"]))
    assert UNIQUE not in caplog.text and out["kb_id"] not in caplog.text
