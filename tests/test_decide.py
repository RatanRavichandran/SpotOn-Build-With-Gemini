import pytest

from backend.decide import Decider
from backend.models import CheckResult
from config.pack import load_pack
from config.settings import settings
from tests.conftest import FakeClock


@pytest.fixture
def clock():
    return FakeClock()


@pytest.fixture
def decider(clock):
    return Decider(load_pack("electronics"), settings, clock)


_n = 0


def chk(type_="PRICE", result="WRONG", seriousness="HIGH", confidence=0.9,
        speaker="rep", details=None, right_fact="It is 52,999", id_=None):
    global _n
    _n += 1
    return CheckResult(
        id=id_ or f"s-{_n:04d}", speaker=speaker, type=type_, text="x",
        details={"product_id": "nova-x"} if details is None else details,
        result=result, confidence=confidence, seriousness=seriousness,
        right_fact=right_fact,
    )


def test_correct_is_quiet(decider):
    assert decider.on_result(chk(result="CORRECT"), 0.0) == []
    assert decider.log_rows[0]["action"] == "quiet"


def test_wrong_high_red_then_alert_at_20s(decider, clock):
    events = decider.on_result(chk(), 0.0)
    assert [e["type"] for e in events] == ["note"]
    note = events[0]["note"]
    assert note["color"] == "red" and note["status"] == "open" and note["seq"] == 1
    assert note["check"]["type"] == "PRICE"
    clock.t = 19.9
    assert decider.tick() == []
    clock.t = 20.0
    alerts = decider.tick()
    assert len(alerts) == 1
    assert alerts[0]["type"] == "alert"
    assert alerts[0]["unfixed_s"] == 20
    assert alerts[0]["note"]["id"] == note["id"]
    clock.t = 60.0
    assert decider.tick() == []


def test_latency_ms(decider, clock):
    clock.t = 2.5
    note = decider.on_result(chk(), 2.0)[0]["note"]
    assert note["latency_ms"] == 500
    assert decider.log_rows[0]["latency_ms"] == 500


def test_partly_right_yellow_no_alert(decider, clock):
    note = decider.on_result(chk(result="PARTLY_RIGHT"), 0.0)[0]["note"]
    assert note["color"] == "yellow"
    clock.t = 100.0
    assert decider.tick() == []


def test_against_rules_red(decider):
    note = decider.on_result(chk(type_="OFFER", result="AGAINST_RULES"), 0.0)[0]["note"]
    assert note["color"] == "red"


def test_cant_tell_high_yellow_says_nothing_backs_this(decider):
    c = chk(result="CANT_TELL", right_fact=None)
    note = decider.on_result(c, 0.0)[0]["note"]
    assert note["color"] == "yellow"
    assert note["check"]["right_fact"] == "Nothing in the store data backs this up"


def test_cant_tell_medium_quiet(decider):
    c = chk(type_="STOCK", result="CANT_TELL", seriousness="MEDIUM",
            details={"product_id": "p"})
    assert decider.on_result(c, 0.0) == []
    assert decider.log_rows[0]["action"] == "quiet"


def test_low_confidence_logged_no_note(decider):
    assert decider.on_result(chk(confidence=0.59), 0.0) == []
    assert decider.log_rows[0]["action"] == "logged_low_conf"


def test_exactly_floor_is_not_low(decider):
    assert len(decider.on_result(chk(confidence=0.6), 0.0)) == 1


def test_dedupe_within_60s(decider, clock):
    assert len(decider.on_result(chk(), 0.0)) == 1
    clock.t = 30.0
    assert decider.on_result(chk(), 30.0) == []
    assert decider.log_rows[-1]["action"] == "deduped"
    clock.t = 61.0
    assert len(decider.on_result(chk(), 61.0)) == 1
    assert [r["action"] for r in decider.log_rows] == ["note", "deduped", "note"]


def test_fix_turns_green_and_cancels_alert(decider, clock):
    note = decider.on_result(chk(), 0.0)[0]["note"]
    clock.t = 5.0
    events = decider.on_result(chk(result="CORRECT", right_fact=None), 5.0)
    assert events == [{"type": "note_update", "note_id": note["id"], "status": "fixed"}]
    assert decider.log_rows[-1]["action"] == "fixed"
    clock.t = 25.0
    assert decider.tick() == []
    assert decider.notes[note["id"]].color == "green"
    assert decider.notes[note["id"]].status == "fixed"


def test_customer_fact_wrong_is_yellow_never_alerts(decider, clock):
    c = chk(type_="CUSTOMER_FACT", seriousness="MEDIUM", speaker="customer",
            details={"customer_id": "c1", "fact": "bought"})
    note = decider.on_result(c, 0.0)[0]["note"]
    assert note["color"] == "yellow"
    clock.t = 100.0
    assert decider.tick() == []


def test_mark_seen(decider, clock):
    note = decider.on_result(chk(), 0.0)[0]["note"]
    events = decider.mark_seen(note["id"])
    assert events == [{"type": "note_update", "note_id": note["id"], "status": "seen"}]
    clock.t = 30.0
    assert decider.tick() == []
    assert decider.mark_seen("nope") == []


def test_seq_increases(decider):
    a = decider.on_result(chk(details={"product_id": "a"}), 0.0)[0]["note"]
    b = decider.on_result(chk(details={"product_id": "b"}), 0.0)[0]["note"]
    assert (a["seq"], b["seq"]) == (1, 2)


def test_source_dumped_with_from_alias(decider):
    from backend.models import Source
    c = chk()
    c.sources = [Source(**{"from": "catalog", "record": "r", "field": "f", "value": "v"})]
    note = decider.on_result(c, 0.0)[0]["note"]
    assert "from" in note["check"]["sources"][0]
    assert "from_" not in note["check"]["sources"][0]


def test_repeat_after_fix_creates_new_note(decider, clock):
    first = decider.on_result(chk(), 0.0)[0]["note"]
    clock.t = 5.0
    decider.on_result(chk(result="CORRECT", right_fact=None), 5.0)
    clock.t = 10.0
    events = decider.on_result(chk(), 10.0)
    assert [e["type"] for e in events] == ["note"]
    assert events[0]["note"]["color"] == "red"
    assert events[0]["note"]["seq"] == first["seq"] + 1
    assert [r["action"] for r in decider.log_rows] == ["note", "fixed", "note"]


def test_list_valued_detail_does_not_break_dedupe(decider, clock):
    d = {"product_id": ["a", "b"]}
    assert len(decider.on_result(chk(details=d), 0.0)) == 1
    clock.t = 10.0
    assert decider.on_result(chk(details=d), 10.0) == []
    assert decider.log_rows[-1]["action"] == "deduped"


def test_latency_rounds_not_truncates(decider, clock):
    clock.t = 0.29
    note = decider.on_result(chk(), 0.0)[0]["note"]
    assert note["latency_ms"] == 290


def _doc_chk(result, quote, id_=None, type_="SPEC"):
    from backend.models import Source
    c = chk(type_=type_, result=result, details={"topic": "approved category"}, id_=id_)
    return c.model_copy(update={"sources": [Source(**{"from": "document", "record": "p1", "field": "quote", "value": quote})]})


def test_a_correct_restatement_fixes_a_document_note_citing_the_same_passage(decider):
    wrong = decider.on_result(_doc_chk("WRONG", "ACE CARBO NITRIDERS BENGALURU HEAT TREATMENT"), 0.0)[0]["note"]
    other = decider.on_result(_doc_chk("WRONG", "Eaton Fluid Power Limited Pune cabins not offered", type_="POLICY"), 0.0)[0]["note"]
    ev = decider.on_result(_doc_chk("CORRECT", "ACE CARBO NITRIDERS BENGALURU HEAT TREATMENT page 1"), 5.0)
    assert ev == [{"type": "note_update", "note_id": wrong["id"], "status": "fixed"}]
    assert decider.notes[wrong["id"]].color == "green"
    assert decider.notes[other["id"]].status == "open"  # a different passage is left alone


def test_a_correct_statement_with_no_document_source_fixes_nothing(decider):
    decider.on_result(_doc_chk("WRONG", "ACE CARBO NITRIDERS BENGALURU HEAT TREATMENT"), 0.0)
    assert decider.on_result(chk(result="CORRECT", details={"topic": "x"}), 5.0) == []


def _cant_tell(right_fact=""):
    return chk(type_="PRICE", result="CANT_TELL", seriousness="HIGH", right_fact=right_fact)


def test_document_call_cant_tell_says_document_not_store(clock):
    d = Decider(load_pack("electronics"), settings, clock)
    d.kb = True
    note = d.on_result(_cant_tell(), 0.0)[0]["note"]
    assert "document" in note["check"]["right_fact"].lower()
    assert "store" not in note["check"]["right_fact"].lower()


def test_document_call_keeps_the_checkers_own_right_fact(clock):
    d = Decider(load_pack("electronics"), settings, clock)
    d.kb = True
    note = d.on_result(_cant_tell("The guide does not give a battery price"), 0.0)[0]["note"]
    assert note["check"]["right_fact"] == "The guide does not give a battery price"


def test_store_call_cant_tell_text_is_unchanged(decider):
    note = decider.on_result(_cant_tell(), 0.0)[0]["note"]
    assert note["check"]["right_fact"] == "Nothing in the store data backs this up"


def test_document_call_cant_tell_with_no_right_fact_still_gives_a_note(clock):
    # live crash: a CANT_TELL with right_fact None raised AttributeError and the reply got no note
    d = Decider(load_pack("electronics"), settings, clock)
    d.kb = True
    events = d.on_result(_cant_tell(right_fact=None), 0.0)
    assert [e["type"] for e in events] == ["note"]
    note = events[0]["note"]
    assert note["color"] == "yellow"
    assert note["check"]["right_fact"] == "Nothing in the document backs this up"


def test_store_call_cant_tell_with_no_right_fact_text_is_unchanged(decider):
    note = decider.on_result(_cant_tell(right_fact=None), 0.0)[0]["note"]
    assert note["check"]["right_fact"] == "Nothing in the store data backs this up"


def _doc_policy(topic, result="PARTLY_RIGHT"):
    return chk(type_="POLICY", result=result, details={"product_id": "Serynd 15", "topic": topic},
               right_fact="The document says otherwise (page 6)")


def test_document_pack_dedupes_by_topic_not_by_type(clock):
    # live: a red note on home pickup, then a non-answer about the diagnostic fee 20 s later on the
    # same product, gave no second note while the store pack (no POLICY type) keyed both alike
    d = Decider(load_pack("document"), settings, clock)
    d.kb = True
    assert d.on_result(_doc_policy("warranty home pickup", "WRONG"), 0.0)[0]["note"]["color"] == "red"
    clock.t = 20.0
    events = d.on_result(_doc_policy("diagnostic fee"), 20.0)
    assert [e["type"] for e in events] == ["note"] and events[0]["note"]["color"] == "yellow"
    clock.t = 30.0
    assert d.on_result(_doc_policy("diagnostic fee"), 30.0) == []  # the same topic again is still deduped
    assert d.log_rows[-1]["action"] == "deduped"


def _doc_price(product, topic="price"):
    return chk(type_="PRICE", result="WRONG", details={"product_id": product, "topic": topic},
               right_fact="The price is different (page 2)")


def test_document_pack_keeps_wrong_prices_on_two_products_apart(clock):
    # review: with key_fields [topic] alone a wrong price on a second model with topic "price"
    # was deduped away; each product keeps its own note
    d = Decider(load_pack("document"), settings, clock)
    d.kb = True
    assert [e["type"] for e in d.on_result(_doc_price("Serynd 15"), 0.0)] == ["note"]
    assert [e["type"] for e in d.on_result(_doc_price("Serynd 16"), 0.0)] == ["note"]
    assert d.on_result(_doc_price("Serynd 16"), 0.0) == []  # the same product and topic again is deduped
    # a claim with no topic still keeps products apart
    assert [e["type"] for e in d.on_result(_doc_price("Neralith 14", topic=None), 0.0)] == ["note"]
    assert [e["type"] for e in d.on_result(_doc_price("Orelven 14", topic=None), 0.0)] == ["note"]


def _quoted(c, quote):
    from backend.models import Source
    return c.model_copy(update={"sources": [Source(**{"from": "document", "record": "p4", "field": "q", "value": quote})]})


def test_document_call_correct_claim_on_another_topic_does_not_fix_a_note(clock):
    # review: a red note on warranty claim conditions turned green when the rep then said something
    # correct about the return window of the same product (fix matched type and product only)
    d = Decider(load_pack("document"), settings, clock)
    d.kb = True
    red = d.on_result(_quoted(_doc_policy("warranty claim conditions", "WRONG"),
                              "A valid invoice and matching serial number are required."), 0.0)[0]["note"]
    assert red["color"] == "red"
    ok = _quoted(_doc_policy("return window", "CORRECT"), "TC-S15 / TC-S16 | 14 calendar days | 8%")
    assert d.on_result(ok, 5.0) == []
    assert d.notes[red["id"]].status == "open" and d.log_rows[-1]["action"] == "quiet"


def test_document_call_correct_claim_on_the_same_topic_fixes_the_note(clock):
    d = Decider(load_pack("document"), settings, clock)
    d.kb = True
    red = d.on_result(_doc_policy("Hardware warranty", "WRONG"), 0.0)[0]["note"]
    assert d.on_result(_doc_policy("hardware  warranty", "CORRECT"), 5.0) == [
        {"type": "note_update", "note_id": red["id"], "status": "fixed"}]


def test_document_call_same_passage_fixes_even_when_the_topic_is_worded_differently(clock):
    d = Decider(load_pack("document"), settings, clock)
    d.kb = True
    row = "TC-S15 | 24 months | 12 months | Pickup and return"
    red = d.on_result(_quoted(_doc_policy("warranty", "WRONG"), row), 0.0)[0]["note"]
    fixed = d.on_result(_quoted(_doc_policy("hardware warranty period", "CORRECT"), row), 5.0)
    assert fixed == [{"type": "note_update", "note_id": red["id"], "status": "fixed"}]


def test_document_call_same_topic_on_another_product_fixes_nothing(clock):
    d = Decider(load_pack("document"), settings, clock)
    d.kb = True
    d.on_result(_doc_policy("hardware warranty", "WRONG"), 0.0)
    other = chk(type_="POLICY", result="CORRECT", details={"product_id": "Serynd 16", "topic": "hardware warranty"})
    assert d.on_result(other, 5.0) == []


def _repeat(topic, text):
    c = chk(type_="POLICY", result="WRONG", details={"product_id": None, "topic": topic},
            right_fact="The extension does not add accidental damage protection (page 4)")
    c = c.model_copy(update={"text": text})
    return _quoted(c, "The optional hardware warranty extension does not add accidental damage protection.")


def test_document_pack_dedupes_the_same_wrong_claim_repeated_under_another_topic_name(clock):
    # e2e: the rep said the same wrong sentence twice; the spotter named the topic differently the
    # second time, so the key differed and a second identical red note stacked up
    d = Decider(load_pack("document"), settings, clock)
    d.kb = True
    said = "Accidental drops and spills are covered in the optional warranty extension."
    assert [e["type"] for e in d.on_result(_repeat("warranty extension coverage", said), 0.0)] == ["note"]
    clock.t = 15.0
    assert d.on_result(_repeat("accidental damage", said), 15.0) == []
    assert d.log_rows[-1]["action"] == "deduped"
    # a different claim resting on the same passage still gets its own note
    other = _repeat("extension price", "The extension also covers liquid damage for free.")
    assert [e["type"] for e in d.on_result(other, 16.0)] == ["note"]
