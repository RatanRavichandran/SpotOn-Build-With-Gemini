"""The checker's deterministic fact lookup: the right records, fetched in one go, with sources."""
import asyncio
from datetime import date

from agents.checker.prefetch import fetch_facts
from agents.checker.store import MemoryStore
from agents.checker.tools import make_tools
from backend.models import Statement

STORE = MemoryStore.from_seed("data/seed")
TOOLS = make_tools(STORE, lambda q: [{"id": "doc-1", "snippet": "Volt Book 14 has 16 GB RAM"}], today=date(2026, 12, 4))


def stmt(type_, text="x", **details):
    return Statement(id="s1", speaker="rep", type=type_, text=text, details=details, turn_id="t", t_spoken_end=1.0)


def run(s, customer="CUS-001", focus=None):
    return asyncio.run(fetch_facts(s, customer, focus, TOOLS))


def test_price_gets_the_product_and_pricing_rules():
    facts = run(stmt("PRICE", product_id="nova-x-5g"))
    assert facts["product"]["price"] == 42999 and facts["product"]["source"] == {"from": "products", "record": "nova-x-5g"}
    assert any(r["topic"] == "pricing" for r in facts["store_rules"]["rules"])


def test_product_comes_from_the_call_focus_when_the_spotter_gave_none():
    assert run(stmt("PRICE"), focus="nova-x-5g")["product"]["id"] == "nova-x-5g"


def test_product_is_found_in_the_text_as_a_last_resort():
    assert run(stmt("PRICE", "Nova X ka price sirf 39,999 rupaye hai"))["product"]["id"] == "nova-x-5g"


def test_offer_carries_card_and_bank_and_keeps_the_unverified_flag():
    facts = run(stmt("OFFER", "no-cost EMI on any card", product_id="nova-x-5g"))
    offers = {o["id"]: o for o in facts["offers"]["offers"]}
    assert set(offers) == {"OFF-12", "OFF-14"}  # only offers that cover the Nova X 5G
    assert offers["OFF-12"]["source"] == {"from": "offers", "record": "OFF-12"}
    assert offers["OFF-12"]["eligibility_unverified"] and offers["OFF-12"]["eligible"] is False
    sbi = run(stmt("OFFER", "emi", product_id="nova-x-5g", card_type="credit", bank="SBI"))
    assert {o["id"]: o for o in sbi["offers"]["offers"]}["OFF-12"]["eligible"] is False
    hdfc = run(stmt("OFFER", "emi", product_id="nova-x-5g", card_type="credit", bank="HDFC"))
    assert {o["id"]: o for o in hdfc["offers"]["offers"]}["OFF-12"]["eligible"] is True


def test_stock_uses_colour_storage_and_defaults_to_the_store():
    facts = run(stmt("STOCK", product_id="nova-x-5g", colour="blue", storage=256))
    assert facts["stock"]["count"] == 4 and facts["stock"]["source"]["record"] == "KOR|nova-x-5g|blue|256"
    assert run(stmt("STOCK", product_id="nova-x-5g", colour="black", storage=128))["stock"]["in_stock"] is False


def test_delivery_takes_the_pincode_from_details_or_the_text():
    assert run(stmt("DELIVERY", pincode="110001"))["delivery"]["days"] == 3
    assert run(stmt("DELIVERY", "We can deliver to 400001 tomorrow"))["delivery"]["fee"] == 99


def test_exchange_lists_the_grid():
    facts = run(stmt("EXCHANGE", old_model="Nova X 5G", condition="good"))
    assert any(r["id"] == "EX-03" and r["value"] == 18000 for r in facts["exchange_grid"]["rows"])
    assert facts["exchange_grid"]["source"]["from"] == "exchange_grid"


def test_customer_fact_reads_the_call_customer():
    facts = run(stmt("CUSTOMER_FACT", "I bought the extended warranty"))
    assert facts["customer"]["has_extended_warranty"] is False and facts["customer"]["source"]["record"] == "CUS-001"


def test_returns_and_warranty_pull_their_rules():
    assert any(r["id"] == "R-RET-01" for r in run(stmt("RETURNS", product_id="nova-x-5g"))["store_rules"]["rules"])
    assert any(r["id"] == "R-WAR-01" for r in run(stmt("WARRANTY", product_id="nova-x-5g"))["store_rules"]["rules"])


def test_spec_searches_the_docs_and_a_failing_search_is_ignored():
    assert run(stmt("SPEC", "16 GB RAM", product_id="volt-book-14"))["docs"]["found"]

    def boom(q):
        raise RuntimeError("down")

    tools = make_tools(STORE, boom, today=date(2026, 12, 4))
    facts = asyncio.run(fetch_facts(stmt("SPEC", product_id="volt-book-14"), "CUS-001", None, tools))
    assert facts["product"]["id"] == "volt-book-14" and facts["docs"]["found"] is False


def test_a_failing_lookup_does_not_stop_the_others():
    class Broken(MemoryStore):
        def query(self, collection, **eq):
            if collection == "store_rules":
                raise RuntimeError("firestore down")
            return super().query(collection, **eq)

    broken = Broken()
    broken._data = STORE._data
    tools = make_tools(broken, lambda q: [], today=date(2026, 12, 4))
    facts = asyncio.run(fetch_facts(stmt("RETURNS", product_id="nova-x-5g"), "CUS-001", None, tools))
    assert facts["product"]["id"] == "nova-x-5g" and "store_rules" not in facts
