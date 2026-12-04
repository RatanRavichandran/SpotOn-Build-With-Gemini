"""The 12 scripted test calls: shape, mix and agreement with the seed data."""
import json
import re
from pathlib import Path

CALLS = Path(__file__).parent / "calls"
SEED = Path(__file__).parent.parent / "data" / "seed"
scripts = {p.stem: json.loads(p.read_text(encoding="utf-8")) for p in sorted(CALLS.glob("*.json"))}
customers = {c["id"] for c in json.loads((SEED / "customers.json").read_text(encoding="utf-8"))}


def planted(s):
    return [t for t in s["turns"] if t.get("planted")]


def test_twelve_calls_with_unique_ids():
    assert len(scripts) == 12
    assert all(s["id"] == name for name, s in scripts.items())


def test_shape_of_every_script():
    for s in scripts.values():
        assert s["lang"] in ("en", "hi-en") and s["customer_id"] in customers and s["title"]
        assert s["turns"][0]["speaker"] == "customer"
        assert {t["speaker"] for t in s["turns"]} == {"rep", "customer"}
        for i, t in enumerate(s["turns"]):
            if t.get("planted"):
                assert t["speaker"] == "rep"
                assert t["planted"]["type"] and t["planted"]["expected_result"]
                fix = t["planted"].get("fixed_by_turn")
                if fix is not None:
                    assert fix > i and s["turns"][fix]["speaker"] == "rep"
        for a, b in s.get("talk_over", []):
            assert a != b and {s["turns"][a]["speaker"], s["turns"][b]["speaker"]} == {"rep", "customer"}


def test_mix_of_calls():
    mistakes = [s for s in scripts.values() if planted(s)]
    assert len(mistakes) == 6 and {"demo-en", "demo-hi"} <= {s["id"] for s in mistakes}
    assert all(2 <= len(planted(s)) <= 4 for s in mistakes)
    assert sum(any(t["planted"].get("fixed_by_turn") for t in planted(s)) for s in mistakes) >= 2
    assert sum(s["id"].startswith("clean-") for s in scripts.values()) == 4
    assert sum(s["id"].startswith("allcorrect-") for s in scripts.values()) == 2
    assert sum(s["lang"] == "hi-en" for s in scripts.values()) >= 2
    assert sum(bool(s.get("talk_over")) for s in scripts.values()) >= 2


def test_demo_calls_follow_the_planted_facts():
    for call in ("demo-en", "demo-hi"):
        s = scripts[call]
        assert s["customer_id"] == "CUS-001"
        assert [t["planted"]["type"] for t in planted(s)] == ["PRICE", "CUSTOMER_FACT", "OFFER"]
        rep = " ".join(t["text"] for t in s["turns"] if t["speaker"] == "rep")
        assert "39,999" in rep and "42,999" in rep and "Koramangala" in rep
    assert "kisi bhi card" in scripts["demo-hi"]["turns"][7]["text"]


def test_no_cost_emi_mistakes_exist_for_the_analyst():
    emi = [s["id"] for s in scripts.values()
           if any(t["planted"]["type"] == "OFFER" and "EMI" in t["text"] for t in planted(s))]
    assert {"demo-en", "demo-hi", "mistakes-03"} <= set(emi)


def test_no_model_id_strings():
    assert not re.search(r"2\.5", json.dumps(scripts))


PRODUCTS = {p["name"]: p["price"] for p in json.loads((SEED / "products.json").read_text(encoding="utf-8"))}
PRICE_RE = re.compile(r"(" + "|".join(sorted(map(re.escape, PRODUCTS), key=len, reverse=True)) + r")(?: ka price)?(?: is)? ([\d,]+) rup")
RESULTS = {"WRONG", "AGAINST_RULES", "PARTLY_RIGHT", "CANT_TELL"}
TYPES = {"PRICE", "OFFER", "EXCHANGE", "DELIVERY", "STOCK", "WARRANTY", "RETURNS", "SPEC", "CUSTOMER_FACT"}


def test_quoted_prices_match_the_catalog_unless_planted_wrong():
    seen = 0
    for s in scripts.values():
        for t in s["turns"]:
            if t["speaker"] != "rep":
                continue
            for name, amount in PRICE_RE.findall(t["text"]):
                seen += 1
                said = int(amount.replace(",", ""))
                wrong = bool(t.get("planted") and t["planted"]["type"] == "PRICE")
                assert (said != PRODUCTS[name]) == wrong, (s["id"], t["text"])
    assert seen >= 8


def test_planted_fields_use_known_values():
    for s in scripts.values():
        for t in planted(s):
            assert t["planted"]["type"] in TYPES
            assert t["planted"]["expected_result"] in RESULTS
            assert set(t["planted"].get("also_accept", [])) <= RESULTS


def test_no_true_claim_rests_on_an_offer_that_expires_during_judging():
    # OFF-13 (SBI cashback) ends 15 Dec and OFF-15 (free sleeve) is already over: only planted
    # mistakes may mention them, so the expected results do not change during 7-13 Dec.
    for s in scripts.values():
        for t in s["turns"]:
            if t["speaker"] == "rep" and not t.get("planted"):
                assert "cashback" not in t["text"].lower() and "sleeve" not in t["text"].lower(), s["id"]


def test_customers_with_a_trade_in_or_fact_have_a_matching_record():
    records = {c["id"]: {p["product"] for p in c["purchases"]} for c in
               json.loads((SEED / "customers.json").read_text(encoding="utf-8"))}
    assert "Nova X 5G" in records[scripts["mistakes-01"]["customer_id"]]  # the trade-in phone is on record
    assert "Nova X 5G" in records[scripts["mistakes-04"]["customer_id"]]
