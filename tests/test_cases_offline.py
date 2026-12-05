"""The written case list (tests/cases/answers.yaml) and the live runner's pass/fail rule, offline."""
from pathlib import Path

import pytest
import yaml

from scripts.run_cases import history_turns, judge, load_cases

ROOT = Path(__file__).parent.parent
CASES = load_cases(ROOT / "tests" / "cases" / "answers.yaml")
KEYS = {"id", "doc", "lang", "customer_question", "rep_reply", "expect"}
OPTIONAL = {"say_this_has", "history", "red_notes"}


def test_the_file_is_a_list_of_cases_with_unique_ids():
    raw = yaml.safe_load((ROOT / "tests" / "cases" / "answers.yaml").read_text(encoding="utf-8"))
    assert isinstance(raw, list) and len(raw) >= 14
    ids = [c["id"] for c in raw]
    assert len(ids) == len(set(ids))


@pytest.mark.parametrize("case", CASES, ids=[c["id"] for c in CASES])
def test_every_case_has_the_schema(case):
    assert KEYS <= set(case) and set(case) <= KEYS | OPTIONAL
    assert (ROOT / "data" / "samples" / f"{case['doc']}.pdf").is_file()
    assert case["lang"] in ("en", "hi-en")
    for k in ("customer_question", "rep_reply"):
        assert isinstance(case[k], str) and case[k].strip()
    expect = case["expect"]
    if isinstance(expect, dict):
        assert set(expect) == {"green_after"} and isinstance(expect["green_after"], str) and expect["green_after"].strip()
    else:
        assert expect in ("quiet", "red", "yellow")
    if "say_this_has" in case:
        assert expect == "yellow" and case["say_this_has"] and all(isinstance(s, str) for s in case["say_this_has"])
    if "red_notes" in case:
        assert expect == "red" and isinstance(case["red_notes"], int) and case["red_notes"] >= 2
    if "history" in case:
        sides = [side for side, _ in history_turns(case)]
        # alternating, from the customer's opening to the rep's last reply, so the question comes next
        assert sides and sides == ["customer", "rep"] * (len(sides) // 2)
        assert all(isinstance(t, dict) and len(t) == 1 for t in case["history"])
        assert all(isinstance(text, str) and text.strip() for _, text in history_turns(case))


def test_every_row_of_the_behaviour_table_has_a_case():
    by_id = {c["id"]: c for c in CASES}
    expects = [c["expect"] if isinstance(c["expect"], str) else "green_after" for c in CASES]
    assert {"quiet", "red", "yellow", "green_after"} <= set(expects)
    # the three replies from the call that started this work
    motivating = {c["rep_reply"]: c["expect"] for c in CASES}
    assert motivating["It's high enough."] == "yellow"
    assert motivating["If it doesn't get wet."] == "yellow"
    assert motivating["Don't change your mind."] == "yellow"
    assert any(c["lang"] == "hi-en" and c["expect"] == "yellow" and "kaafi" in c["rep_reply"] for c in CASES)
    assert any("get back to you" in c["rep_reply"] and c["expect"] == "quiet" for c in CASES)
    assert any(c["rep_reply"].strip(".").lower() in ("yes", "yep", "no") and c["expect"] == "red" for c in CASES)
    assert any(c["rep_reply"].strip(".").lower() in ("yes", "yep", "no") and c["expect"] == "quiet" for c in CASES)
    assert by_id["laptop_doc_silent_part_price"]["expect"] == "yellow"
    assert sum(c["doc"] == "orvessan-bank-terms" for c in CASES) >= 4
    # the live call where a compound, chatty yes/no question after earlier turns got no note
    assert by_id["laptop_compound_fee_nonsense"]["rep_reply"] == "Don't change your mind."
    assert by_id["laptop_compound_fee_nonsense"]["expect"] == "yellow"
    assert by_id["laptop_compound_fee_correct"]["expect"] == "quiet"
    assert any(c["doc"] == "orvessan-bank-terms" and c.get("history") and c["expect"] == "yellow" for c in CASES)


def note(color, say="", right=""):
    return {"type": "note", "note": {"id": "s-0001", "color": color,
                                     "check": {"say_this": say, "right_fact": right}}}


FIXED = {"type": "note_update", "note_id": "s-0001", "status": "fixed"}


@pytest.mark.parametrize("expect,first,later,ok", [
    ("quiet", [], [], True),
    ("quiet", [note("yellow")], [], False),
    ("red", [note("red")], [], True),
    ("red", [note("yellow")], [], False),
    ("yellow", [note("yellow")], [], True),
    ("yellow", [note("yellow"), note("red")], [], False),  # never red
    ("yellow", [], [], False),
    ({"green_after": "x"}, [note("red")], [FIXED], True),
    ({"green_after": "x"}, [note("red")], [], False),
    ({"green_after": "x"}, [], [FIXED], False),
    ({"green_after": "x"}, [note("yellow")], [FIXED], False),  # must start red
])
def test_judge(expect, first, later, ok):
    assert judge({"expect": expect}, first, later)[0] is ok


def test_judge_counts_red_notes_when_a_case_names_how_many():
    case = {"expect": "red", "red_notes": 2}
    assert judge(case, [note("red"), note("red")], [])[0]
    assert not judge(case, [note("red")], [])[0]  # the second product's note was dropped
    assert not judge(case, [note("red"), note("yellow")], [])[0]


def test_the_review_cases_are_there():
    by_id = {c["id"]: c for c in CASES}
    # two products with a wrong price each: both must give a note (the dedupe key keeps them apart)
    assert by_id["laptop_two_products_wrong_prices_one_reply"]["red_notes"] == 2
    assert by_id["laptop_two_products_wrong_prices"]["history"]
    # a correct concrete value that the spotter may write in the quoted form stays quiet
    assert by_id["laptop_quoted_correct_value"]["expect"] == "quiet"


def test_judge_wants_the_real_answer_in_a_yellow_note():
    case = {"expect": "yellow", "say_this_has": ["104990", "1.05 lakh"]}
    assert judge(case, [note("yellow", say="It costs Rs. 1,04,990.")], [])[0]
    # the rep reads say_this aloud, so the answer must be there, not only in right_fact
    assert not judge(case, [note("yellow", right="The price is Rs. 1,04,990 (page 2)")], [])[0]
    assert not judge(case, [note("yellow", say="Please give the exact price.")], [])[0]
