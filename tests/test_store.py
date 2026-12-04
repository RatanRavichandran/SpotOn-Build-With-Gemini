from agents.checker.store import MemoryStore

SEED_COLLECTIONS = ["products", "offers", "exchange_grid", "stock", "delivery", "customers", "store_rules"]


def test_memory_store_planted_facts():
    s = MemoryStore.from_seed("data/seed")
    assert s.get("products", "nova-x-5g")["price"] == 42999
    assert s.get("offers", "OFF-12")["banks"] == ["HDFC", "ICICI", "Axis"]
    rows = s.query("stock", product_id="nova-x-5g", colour="blue", storage=256, store="Koramangala")
    assert rows[0]["count"] > 0
    assert s.get("customers", "CUS-001")["purchases"][0]["extended_warranty"] is False


def test_memory_store_shapes_and_put():
    s = MemoryStore.from_seed("data/seed")
    for c in SEED_COLLECTIONS:
        assert s.query(c), c
    assert s.get("delivery", "560034")["days"] == 1
    assert s.get("delivery", "110001")["days"] == 3
    assert s.get("delivery", "400001")["days"] == 2
    assert s.get("store_rules", "R-RET-01")["text"] == "Returns within 7 days, box unopened"
    assert s.get("products", "missing") is None
    assert len(s.query("exchange_grid")) >= 6
    assert len(s.query("offers")) == 5 and len(s.query("store_rules")) == 6 and len(s.query("customers")) == 5
    s.put("customers", "CUS-X", {"name": "T"})
    assert s.get("customers", "CUS-X") == {"name": "T"}
    assert s.query("customers", name="T") == [{"name": "T"}]
