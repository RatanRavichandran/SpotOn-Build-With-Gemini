import json
import time

import pytest

from agents.checker.store import MemoryStore
from backend.log import CallLogger, CallRecord, make_bq_insert
from backend.models import CheckResult, Source, Turn
from scripts.bq_schema import CALLS_COLUMNS, STATEMENTS_COLUMNS


class Bq:
    def __init__(self):
        self.rows: dict[str, list[dict]] = {"statements": [], "calls": []}

    def __call__(self, table, rows):
        self.rows[table].extend(rows)


def make(bq=None, store=None):
    bq = bq if bq is not None else Bq()
    store = store if store is not None else MemoryStore()
    return CallLogger(store, bq), store, bq


def check(i=1, result="WRONG", speaker="rep", text="The Nova X 5G is 39,999", pid="nova-x-5g",
          sources=True):
    return CheckResult(
        id=f"s-{i:04d}", speaker=speaker, type="PRODUCT_FACT", text=text,
        details={"product_id": pid} if pid else {}, result=result, confidence=0.9,
        seriousness="HIGH",
        sources=[Source(**{"from": "products", "record": "nova-x-5g", "field": "price",
                           "value": "42999"})] if sources else [])


def start(source="test", **kw):
    return {"type": "start", "source": source, "lang": "en", "noise": "quiet", **kw}


def test_talk_mode_text_is_null():
    for source in ("talk", "live"):
        lg, store, bq = make()
        lg.start_call("c1", start(source))
        lg.log_check("c1", check(), "note", 1200, "red")
        lg.log_turn("c1", Turn(id="t1", side="rep", text="private words", t_start=0, t_end=1))
        lg.finish_call("c1", "user", 5.0)
        lg.flush()
        assert bq.rows["statements"][0]["text"] is None
        assert "private words" not in json.dumps(bq.rows)
        assert "The Nova X 5G is 39,999" not in json.dumps(bq.rows)
        # Firestore still holds the transcript for the after-call agent
        doc = store.get("calls", "c1")
        assert doc["transcript"][0]["text"] == "private words"


@pytest.mark.parametrize("source", ["test", "replay"])
def test_text_present_for_test_and_replay(source):
    lg, store, bq = make()
    lg.start_call("c1", start(source))
    lg.log_check("c1", check(), "note", 1200, "red")
    lg.flush()
    assert bq.rows["statements"][0]["text"] == "The Nova X 5G is 39,999"


def test_statement_row_columns():
    lg, _, bq = make()
    lg.start_call("c1", start("test"))
    lg.log_check("c1", check(), "note", 1200, "red",
                 stage_ms={"spoken_end": 100.0, "turn_closed": 100.4, "spotted": 100.9,
                           "checked": 101.9, "pushed": 102.0})
    lg.flush()
    row = bq.rows["statements"][0]
    assert set(row) == {c[0] for c in STATEMENTS_COLUMNS}
    assert row["call_id"] == "c1" and row["source"] == "test" and row["lang"] == "en"
    assert row["noise"] == "quiet" and row["speaker"] == "rep" and row["type"] == "PRODUCT_FACT"
    assert row["product_id"] == "nova-x-5g" and row["source_record"] == "products/nova-x-5g"
    assert row["result"] == "WRONG" and row["confidence"] == 0.9
    assert row["seriousness"] == "HIGH" and row["action"] == "note"
    assert row["note_color"] == "red" and row["fixed"] is False and row["latency_ms"] == 1200
    assert json.loads(row["stage_ms"]) == {"turn": 400, "spot": 500, "check": 1000, "push": 100}
    assert row["statement_id"] == "s-0001" and row["fixed_ids"] is None
    assert row["note_created_at"] is not None and row["fixed_at"] is None
    assert isinstance(row["ts"], str)


def test_missing_optional_fields_are_null():
    lg, _, bq = make()
    lg.start_call("c1", start("test"))
    lg.log_check("c1", check(pid=None, sources=False), "quiet", None, None)
    lg.flush()
    row = bq.rows["statements"][0]
    assert row["product_id"] is None and row["source_record"] is None
    assert row["stage_ms"] is None and row["latency_ms"] is None


def test_finish_counts():
    lg, store, bq = make()
    lg.start_call("c1", start("test"))
    lg.log_check("c1", check(1), "note", 1000, "red")
    lg.log_check("c1", check(2), "note", 900, "yellow")
    lg.log_check("c1", check(3), "quiet", None, None)
    lg.log_check("c1", check(4, result="CORRECT"), "fixed", None, None, fixed_ids=["s-0001"])
    lg.log_check("c1", check(5), "deduped", None, None)
    lg.log_alert("c1", "s-0001")
    rec = lg.finish_call("c1", "user", 42.5)
    assert isinstance(rec, CallRecord)
    assert (rec.checked, rec.notes, rec.fixed, rec.alerts) == (5, 2, 1, 1)
    assert rec.ended_by == "user" and rec.duration_s == 42.5 and rec.source == "test"
    lg.flush()
    (crow,) = bq.rows["calls"]
    assert set(crow) == {c[0] for c in CALLS_COLUMNS}
    assert (crow["checked"], crow["notes"], crow["fixed"], crow["alerts"]) == (5, 2, 1, 1)
    doc = store.get("calls", "c1")
    assert doc["status"] == "ended" and doc["ended_by"] == "user" and doc["checked"] == 5
    fixed_rows = [r for r in bq.rows["statements"] if r["action"] == "fixed"]
    assert fixed_rows[0]["fixed"] is True


def test_transcript_kept_for_all_sources_in_firestore():
    for source in ("test", "replay", "talk", "live"):
        lg, store, _ = make()
        lg.start_call("c1", start(source))
        lg.log_turn("c1", Turn(id="t1", side="customer", text="hello there", t_start=0, t_end=1))
        lg.finish_call("c1", "disconnect", 1.0)
        lg.flush()
        assert store.get("calls", "c1")["transcript"][0]["text"] == "hello there"


def test_finish_is_idempotent():
    lg, _, bq = make()
    lg.start_call("c1", start("test"))
    lg.log_check("c1", check(), "note", 1, "red")
    a = lg.finish_call("c1", "user", 3.0)
    b = lg.finish_call("c1", "disconnect", 9.0)
    lg.flush()
    assert a == b and b.ended_by == "user"
    assert len(bq.rows["calls"]) == 1


def test_unknown_call_id_makes_minimal_record():
    lg, store, bq = make()
    rec = lg.finish_call("ghost", "error", 0.0)
    lg.flush()
    assert rec.call_id == "ghost" and rec.checked == 0 and rec.ended_by == "error"
    assert store.get("calls", "ghost")["status"] == "ended"
    assert len(bq.rows["calls"]) == 1
    # logging to an unknown call must not crash either
    lg.log_check("other", check(), "note", 1, "red")
    lg.log_turn("other", Turn(id="t", side="rep", text="x", t_start=0, t_end=1))


@pytest.mark.parametrize("ended_by", ["disconnect", "cap", "user", "error", "cancelled",
                                      "live_failed"])
def test_all_ended_by_values(ended_by):
    lg, store, _ = make()
    lg.start_call("c1", start("test"))
    assert lg.finish_call("c1", ended_by, 1.0).ended_by == ended_by
    lg.flush()
    assert store.get("calls", "c1")["ended_by"] == ended_by


def test_bq_failure_never_raises():
    def boom(table, rows):
        raise RuntimeError("bq down")

    lg, store, _ = make(bq=boom)
    lg.start_call("c1", start("test"))
    lg.log_check("c1", check(), "note", 1, "red")
    rec = lg.finish_call("c1", "user", 1.0)
    lg.flush()
    assert rec.notes == 1 and store.get("calls", "c1")["notes"] == 1


def test_slow_bq_does_not_block_caller():
    def slow(table, rows):
        time.sleep(0.5)

    lg, _, _ = make(bq=slow)
    lg.start_call("c1", start("test"))
    t0 = time.perf_counter()
    lg.log_check("c1", check(), "note", 1, "red")
    lg.finish_call("c1", "user", 1.0)
    assert time.perf_counter() - t0 < 0.25
    lg.flush(timeout=5)


def test_store_failure_never_raises():
    class BadStore(MemoryStore):
        def put(self, *a):
            raise RuntimeError("firestore down")

    lg, _, _ = make(store=BadStore())
    lg.start_call("c1", start("test"))
    assert lg.finish_call("c1", "user", 1.0).call_id == "c1"
    lg.flush()


def test_make_bq_insert_is_lazy_and_reports_errors(monkeypatch):
    import sys
    import types

    created = []

    class Client:
        def __init__(self, project):
            created.append(project)

        def insert_rows_json(self, table_id, rows):
            return [{"errors": "bad"}] if rows[0].get("bad") else []

    bigquery = types.SimpleNamespace(Client=Client)
    cloud = types.ModuleType("google.cloud")
    cloud.bigquery = bigquery
    monkeypatch.setitem(sys.modules, "google.cloud", cloud)
    monkeypatch.setitem(sys.modules, "google.cloud.bigquery", bigquery)
    ins = make_bq_insert("proj", "ds")
    assert created == []
    ins("statements", [{"a": 1}])
    ins("statements", [{"a": 2}])
    assert created == ["proj"]
    with pytest.raises(RuntimeError):
        ins("statements", [{"bad": 1}])


@pytest.mark.parametrize("source", [None, "Talk", "LIVE", "talk", "live", "weird", ""])
def test_unknown_or_private_source_fails_closed(source):
    lg, _, bq = make()
    msg = start() if source is None else start(source)
    if source is None:
        del msg["source"]
    lg.start_call("c1", msg)
    lg.log_check("c1", check(), "note", 1, "red")
    lg.flush()
    assert bq.rows["statements"][0]["text"] is None


def test_log_check_without_start_call_has_null_text():
    lg, _, bq = make()
    lg.log_check("nope", check(), "note", 1, "red")
    lg.flush()
    assert bq.rows["statements"][0]["text"] is None


@pytest.mark.parametrize("mode", ["talk", "live"])
@pytest.mark.parametrize("source_fields", [{}, {"source": "replay"}])
def test_private_browser_mode_sets_source_without_exposing_text(mode, source_fields):
    lg, _, bq = make()
    lg.start_call("c1", {"mode": mode, **source_fields})
    lg.log_check("c1", check(), "note", 1, "red")
    lg.flush()
    row = bq.rows["statements"][0]
    assert row["source"] == mode
    assert row["text"] is None


def test_source_is_normalised():
    lg, _, bq = make()
    lg.start_call("c1", start(" Replay "))
    lg.log_check("c1", check(), "note", 1, "red")
    lg.flush()
    row = bq.rows["statements"][0]
    assert row["source"] == "replay" and row["text"] == "The Nova X 5G is 39,999"


def test_stage_ms_converts_real_stamps_and_fills_latency():
    lg, _, bq = make()
    lg.start_call("c1", start("test"))
    stamps = {"spoken_end": 10.0, "turn_closed": 10.25, "spotted": 10.75, "checked": 12.0,
              "pushed": 12.125}
    lg.log_check("c1", check(), "note", None, "red", stage_ms=stamps)
    lg.log_check("c1", check(2), "quiet", None, None,
                 stage_ms={"spoken_end": 1.0, "checked": 2.0})  # partial stamps
    lg.log_check("c1", check(3), "note", 777, "red", stage_ms=stamps)
    lg.flush()
    a, b, c = bq.rows["statements"]
    assert json.loads(a["stage_ms"]) == {"turn": 250, "spot": 500, "check": 1250, "push": 125}
    assert a["latency_ms"] == 2125
    assert b["stage_ms"] is None
    assert b["latency_ms"] is None
    assert c["latency_ms"] == 777  # an existing latency is kept


def test_one_fixing_check_fixing_two_notes_counts_two():
    lg, _, bq = make()
    lg.start_call("c1", start("test"))
    lg.log_check("c1", check(1), "note", 1, "red")
    lg.log_check("c1", check(2), "note", 1, "yellow")
    lg.log_check("c1", check(3, result="CORRECT"), "fixed", None, None,
                 fixed_ids=["s-0001", "s-0002"])
    rec = lg.finish_call("c1", "user", 1.0)
    lg.flush()
    assert rec.fixed == 2 and rec.notes == 2
    assert bq.rows["calls"][0]["fixed"] == 2
    fix = bq.rows["statements"][2]
    assert json.loads(fix["fixed_ids"]) == ["s-0001", "s-0002"]
    assert fix["fixed_at"] is not None and fix["statement_id"] == "s-0003"
    assert [r["statement_id"] for r in bq.rows["statements"]] == ["s-0001", "s-0002", "s-0003"]


def test_same_note_fixed_twice_counts_once():
    lg, _, _ = make()
    lg.start_call("c1", start("test"))
    lg.log_check("c1", check(3, result="CORRECT"), "fixed", None, None, fixed_ids=["s-0001"])
    lg.log_check("c1", check(4, result="CORRECT"), "fixed", None, None, fixed_ids=["s-0001"])
    assert lg.finish_call("c1", "user", 1.0).fixed == 1


def test_futures_pruned_and_call_state_evicted():
    lg, _, _ = make()
    for i in range(5):
        lg.start_call(f"c{i}", start("test"))
        lg.log_check(f"c{i}", check(), "note", 1, "red")
        lg.finish_call(f"c{i}", "user", 1.0)
    lg.flush()
    time.sleep(0.05)
    assert lg._calls == {}
    assert len(lg._futures) == 0
    again = lg.finish_call("c3", "disconnect", 9.0)  # cached record, no new write
    assert again.ended_by == "user" and again.notes == 1


def test_record_cache_is_bounded():
    lg, _, _ = make()
    for i in range(80):
        lg.finish_call(f"c{i}", "user", 1.0)
    assert len(lg._records) == 50
