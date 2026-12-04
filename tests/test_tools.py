import copy
from datetime import date

import pytest

from agents.checker.store import MemoryStore
from agents.checker.tools import make_tools


def fake_search(query):
    return [{"id": "doc-1", "snippet": f"hit for {query}"}]


@pytest.fixture
def seed():
    return MemoryStore.from_seed("data/seed")


@pytest.fixture
def tools(seed):
    fns = make_tools(seed, fake_search, today=date(2026, 12, 4))
    return {f.__name__: f for f in fns}


def test_tool_list_names(tools):
    assert set(tools) == {
        "get_product", "get_price_and_offers", "get_stock", "get_delivery",
        "get_customer", "check_store_rules", "search_docs",
    }


def test_price_and_offers_nova(tools):
    r = tools["get_price_and_offers"]("nova-x-5g")
    assert r["price"] == 42999
    off12 = next(o for o in r["offers"] if o["id"] == "OFF-12")
    assert "HDFC" in off12["eligible_cards"]
    assert r["source"] == {"from": "products", "record": "nova-x-5g"}


def test_offer_filter_debit(tools):
    r = tools["get_price_and_offers"]("nova-x-5g", card_type="debit")
    emi = [o for o in r["offers"] if o["type"] == "no_cost_emi"]
    assert emi and all(o["eligible"] is False for o in emi)
    assert "credit" in next(o for o in emi if o["id"] == "OFF-12")["reason"].lower()


def test_offer_expired_and_bank(tools):
    r = tools["get_price_and_offers"]("volt-book-pro-16")
    off15 = next(o for o in r["offers"] if o["id"] == "OFF-15")
    assert off15["eligible"] is False and "expired" in off15["reason"].lower()
    r = tools["get_price_and_offers"]("nova-x-5g", card_type="credit", bank="HDFC Bank")
    assert next(o for o in r["offers"] if o["id"] == "OFF-12")["eligible"] is True
    r = tools["get_price_and_offers"]("nova-x-5g", card_type="credit", bank="SBI")
    assert next(o for o in r["offers"] if o["id"] == "OFF-12")["eligible"] is False


def test_stock_blue_256_kor(tools):
    r = tools["get_stock"]("nova-x-5g", colour="blue", storage=256)
    assert r["in_stock"] is True
    assert r["source"]["record"] == "KOR|nova-x-5g|blue|256"
    assert r["source"]["from"] == "stock"


def test_stock_out_and_missing(tools):
    assert tools["get_stock"]("nova-x-5g", colour="black", storage=128)["in_stock"] is False
    assert tools["get_stock"]("nova-x-5g", colour="pink", storage=128)["found"] is False


def test_name_resolution(tools):
    assert tools["get_product"]("nova x")["id"] == "nova-x-5g"
    assert tools["get_product"]("NOVA LITE")["id"] == "nova-lite"
    assert tools["get_product"]("nova-lite")["id"] == "nova-lite"


def test_customer_priya(tools):
    r = tools["get_customer"]("CUS-001")
    assert r["has_extended_warranty"] is False
    assert r["source"] == {"from": "customers", "record": "CUS-001"}


def test_unknown_product(tools):
    assert tools["get_product"]("zzz gadget")["found"] is False
    assert tools["get_price_and_offers"]("zzz gadget")["found"] is False
    assert tools["get_stock"]("zzz gadget")["found"] is False
    assert tools["get_delivery"]("000000")["found"] is False
    assert tools["get_customer"]("nope")["found"] is False


def test_delivery(tools):
    r = tools["get_delivery"]("560034")
    assert r["days"] == 1 and r["source"] == {"from": "delivery", "record": "560034"}


def test_store_rules(tools):
    r = tools["check_store_rules"]("returns", "you can return it in 30 days")
    assert any(x["id"] == "R-RET-01" for x in r["rules"])
    assert r["source"]["from"] == "store_rules"


def test_search_docs(tools):
    r = tools["search_docs"]("warranty")
    assert r["results"][0]["id"] == "doc-1"
    assert r["source"] == {"from": "docs", "record": "doc-1"}


def test_tools_do_not_mutate_store(seed):
    before = copy.deepcopy({c: seed.query(c) for c in ["products", "offers", "stock", "customers"]})
    fns = {f.__name__: f for f in make_tools(seed, fake_search, today=date(2026, 12, 4))}
    fns["get_product"]("nova x")
    fns["get_price_and_offers"]("nova-x-5g", "debit", "HDFC")
    fns["get_stock"]("nova-x-5g", "blue", 256)
    fns["get_customer"]("CUS-001")
    after = {c: seed.query(c) for c in before}
    assert before == after


def test_offer_unverified_without_card(tools):
    r = tools["get_price_and_offers"]("nova-x-5g")
    off12 = next(o for o in r["offers"] if o["id"] == "OFF-12")
    assert off12["eligibility_unverified"] is True
    assert off12["eligible"] is False and "not provided" in off12["reason"]
    off14 = next(o for o in r["offers"] if o["id"] == "OFF-14")
    assert off14["eligible"] is True and "eligibility_unverified" not in off14


def test_offer_verified_credit_hdfc(tools):
    r = tools["get_price_and_offers"]("nova-x-5g", card_type="Credit Card", bank="HDFC")
    off12 = next(o for o in r["offers"] if o["id"] == "OFF-12")
    assert off12["eligible"] is True and off12["reason"] == ""
    assert "eligibility_unverified" not in off12
