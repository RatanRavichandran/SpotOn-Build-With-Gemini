"""Scoring of replay runs: found / right result / false alarms / fixes noticed / latency."""
import json

from scripts.score import build_results, percentile, score_call

SCRIPT = {
    "id": "t-1", "title": "t", "lang": "en", "customer_id": "CUS-001",
    "turns": [
        {"speaker": "customer", "text": "How much is the Nova X 5G?"},
        {"speaker": "rep", "text": "The Nova X 5G is 39,999 rupees.",
         "planted": {"type": "PRICE", "expected_result": "WRONG", "fixed_by_turn": 4}},
        {"speaker": "customer", "text": "Is blue 256 GB in stock?"},
        {"speaker": "rep", "text": "Yes, blue 256 GB is in stock at Koramangala."},
        {"speaker": "rep", "text": "Sorry, the Nova X 5G is 42,999 rupees."},
    ],
}


def note(nid, text, color="red", result="WRONG", latency=2400, t_recv=10.0, stages=None):
    timings = stages or {"spoken_end": 100.0, "turn_closed": 100.7, "spotted": 101.0,
                         "checked": 102.2, "pushed": 102.4}
    return {"type": "note", "t_recv": t_recv, "note": {
        "id": nid, "color": color, "status": "open", "latency_ms": latency, "timings": timings,
        "check": {"text": text, "result": result, "type": "PRICE"}}}


def test_planted_wrong_with_red_note_is_found():
    r = score_call(SCRIPT, [note("n1", "The Nova X 5G is 39,999 rupees")])
    assert r["planted"] == 1 and r["found"] == 1 and r["right_result"] == 1
    assert r["false_alarms"] == 0


def test_planted_mistake_without_note_is_missed():
    r = score_call(SCRIPT, [])
    assert r["found"] == 0 and r["right_result"] == 0


def test_found_with_other_result_is_not_right_result():
    r = score_call(SCRIPT, [note("n1", "The Nova X 5G is 39,999 rupees", color="yellow", result="PARTLY_RIGHT")])
    assert r["found"] == 1 and r["right_result"] == 0


def test_note_on_unplanted_turn_is_a_false_alarm():
    events = [note("n1", "The Nova X 5G is 39,999 rupees"),
              note("n2", "blue 256 GB is in stock at Koramangala", result="WRONG")]
    r = score_call(SCRIPT, events)
    assert r["found"] == 1 and r["false_alarms"] == 1


def test_green_notes_are_not_false_alarms():
    r = score_call(SCRIPT, [note("n2", "blue 256 GB is in stock", color="green", result="CORRECT")])
    assert r["false_alarms"] == 0


def test_fix_followed_by_note_update_fixed_is_noticed():
    events = [note("n1", "The Nova X 5G is 39,999 rupees", t_recv=10.0),
              {"type": "note_update", "note_id": "n1", "status": "fixed", "t_recv": 20.0}]
    r = score_call(SCRIPT, events)
    assert r["fixes_expected"] == 1 and r["fixes_noticed"] == 1


def test_fix_not_noticed_without_update_or_for_other_note():
    events = [note("n1", "The Nova X 5G is 39,999 rupees"),
              {"type": "note_update", "note_id": "other", "status": "fixed", "t_recv": 20.0},
              {"type": "note_update", "note_id": "n1", "status": "seen", "t_recv": 21.0}]
    assert score_call(SCRIPT, events)["fixes_noticed"] == 0


def test_percentile_p50_p90():
    values = [1000, 2000, 3000, 4000, 5000, 6000, 7000, 8000, 9000, 10000]
    assert percentile(values, 50) == 5500
    assert percentile(values, 90) == 9100
    assert percentile([], 50) is None
    assert percentile([4200], 90) == 4200


def _write_run(path, header, events):
    path.write_text("\n".join(json.dumps(e) for e in [header, *events]) + "\n", encoding="utf-8")


def test_build_results_groups_by_noise_and_reports_latency(tmp_path):
    calls = tmp_path / "calls"
    calls.mkdir()
    (calls / "t-1.json").write_text(json.dumps(SCRIPT), encoding="utf-8")
    runs = tmp_path / "runs"
    runs.mkdir()
    n = note("n1", "The Nova X 5G is 39,999 rupees", latency=2000)
    _write_run(runs / "t-1__off.jsonl", {"type": "run", "call_id": "t-1", "noise": "off"}, [n])
    slow = note("n1", "The Nova X 5G is 39,999 rupees", latency=4000)
    fa = note("n2", "blue 256 GB is in stock at Koramangala", latency=6000)
    _write_run(runs / "t-1__busy.jsonl", {"type": "run", "call_id": "t-1", "noise": "busy"}, [slow, fa])

    res = build_results(runs, calls, tmp_path / "none")
    assert set(res["levels"]) == {"off", "busy"}
    off, busy = res["levels"]["off"], res["levels"]["busy"]
    assert off["calls"] == 1 and off["mistakes_planted"] == 1 and off["mistakes_found"] == 1
    assert off["false_alarms_per_call"] == 0 and busy["false_alarms_per_call"] == 1
    assert off["latency_p50_ms"] == 2000 and busy["latency_p50_ms"] == 5000
    assert busy["latency_p90_ms"] == 5800
    assert off["stage_ms"] == {"turn": 700, "spot": 300, "check": 1200, "push": 200}
    assert off["cost_per_min_inr"] > 0
    assert res["note"].startswith("Measured on")


def test_build_results_skips_runs_of_unknown_scripts(tmp_path):
    runs = tmp_path / "runs"
    runs.mkdir()
    _write_run(runs / "x__off.jsonl", {"type": "run", "call_id": "x", "noise": "off"}, [])
    assert build_results(runs, tmp_path, tmp_path)["levels"] == {}


TIMING = [{"start": 0, "end": 3}, {"start": 3.5, "end": 8}, {"start": 8.5, "end": 11},
          {"start": 11.5, "end": 16}, {"start": 16.5, "end": 21}]


def test_overlap_tie_goes_to_the_turn_closest_before_the_note():
    script = {"turns": [
        {"speaker": "rep", "text": "The price is 42,999 rupees.", "planted": {"type": "PRICE", "expected_result": "WRONG"}},
        {"speaker": "rep", "text": "The price is 42,999 rupees."}]}
    tm = [{"start": 0, "end": 3}, {"start": 4, "end": 7}]
    r = score_call(script, [note("n1", "price 42,999 rupees", t_recv=9.0)], tm)
    assert r["found"] == 0 and r["false_alarms"] == 1  # credited to the later, unplanted turn


def test_devanagari_note_falls_back_to_the_latest_ended_turn():
    r = score_call(SCRIPT, [note("n1", "नोवा एक्स 5G की कीमत 39,999 रुपये है", t_recv=9.0)], TIMING)
    assert r["found"] == 1 and r["false_alarms"] == 0  # turn 1 (ended at 8) is the latest before 9 s


def test_devanagari_note_after_an_unplanted_turn_is_a_false_alarm():
    r = score_call(SCRIPT, [note("n1", "हाँ, ब्लू 256GB स्टॉक में है", t_recv=17.0)], TIMING)
    assert r["found"] == 0 and r["false_alarms"] == 1


def test_note_cannot_belong_to_a_turn_that_had_not_started():
    r = score_call(SCRIPT, [note("n1", "The Nova X 5G is 39,999 rupees", t_recv=1.0)], TIMING)
    assert r["found"] == 0 and r["false_alarms"] == 1  # nothing had ended or started yet


def test_unattributable_note_without_timing_is_a_false_alarm():
    r = score_call(SCRIPT, [note("n1", "नोवा एक्स की कीमत")])
    assert r["found"] == 0 and r["false_alarms"] == 1


def test_results_report_calls_per_level_a_warning_and_the_measured_date(tmp_path):
    calls = tmp_path / "calls"
    calls.mkdir()
    for cid in ("t-1", "t-2"):
        (calls / f"{cid}.json").write_text(json.dumps({**SCRIPT, "id": cid}), encoding="utf-8")
    runs = tmp_path / "runs"
    runs.mkdir()
    t0 = 1796342400  # 4 Dec 2026
    for cid, noise in (("t-1", "off"), ("t-2", "off"), ("t-1", "busy")):
        _write_run(runs / f"{cid}__{noise}.jsonl", {"type": "run", "call_id": cid, "noise": noise, "t0": t0}, [])
    res = build_results(runs, calls, tmp_path)
    assert res["levels"]["off"]["calls"] == 2 and res["levels"]["busy"]["calls"] == 1
    assert res["warnings"] and "not like for like" in res["warnings"][0]
    assert res["note"] == "Measured on 1 to 2 scripted calls, 4 Dec 2026"
    assert res["measured_on"] == "2026-12-04"


def test_also_accept_lets_a_planted_turn_take_an_equivalent_result():
    script = json.loads(json.dumps(SCRIPT))
    script["turns"][1]["planted"]["also_accept"] = ["PARTLY_RIGHT"]
    ok = score_call(script, [note("n1", "The Nova X 5G is 39,999 rupees", color="yellow", result="PARTLY_RIGHT")])
    assert ok["right_result"] == 1
    other = score_call(script, [note("n1", "The Nova X 5G is 39,999 rupees", result="CORRECT")])
    assert other["right_result"] == 0
