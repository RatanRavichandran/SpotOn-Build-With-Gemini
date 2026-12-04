"""Store-data tools the checker agent calls. Every result carries a `source` for citation."""
from __future__ import annotations

import difflib
import re
from datetime import date
from typing import Callable

from agents.checker.store import DataStore

DEFAULT_STORE = "Koramangala"

# statement_type / text keywords -> store_rules topic
_TOPIC_KEYWORDS = {
    "returns": ("return", "refund", "replace"),
    "pricing": ("price", "discount", "cost", "cheaper"),
    "warranty": ("warranty", "guarantee"),
    "exchange": ("exchange", "trade-in", "trade in", "buyback"),
    "delivery": ("deliver", "shipping", "dispatch"),
    "invoice": ("invoice", "gst", "bill"),
}


def _norm(s: str) -> str:
    return re.sub(r"[^a-z0-9]+", " ", s.lower()).strip()


def _src(collection: str, record: str) -> dict:
    return {"from": collection, "record": record}


class ToolList(list):
    """The tool functions, plus the store and search they are bound to (for deterministic lookups)."""

    def __init__(self, tools, store: DataStore, search: Callable[[str], list[dict]]):
        super().__init__(tools)
        self.store = store
        self.search = search


def make_tools(store: DataStore, search: Callable[[str], list[dict]],
               today: date | None = None) -> ToolList:
    """Build the checker's tool functions bound to a data store and a doc-search callable."""

    def _today() -> date:
        return today or date.today()

    def _resolve_product(ref: str) -> dict | None:
        products = store.query("products")
        q = _norm(ref)
        if not q:
            return None
        for p in products:
            if q in (_norm(p["id"]), _norm(p["name"])):
                return p
        qtoks = q.split()
        hits = [p for p in products
                if all(any(nt.startswith(qt) for nt in _norm(p["name"]).split()) for qt in qtoks)]
        if hits:
            # fewest extra tokens = closest match
            return min(hits, key=lambda p: len(_norm(p["name"]).split()))
        names = {_norm(p["name"]): p for p in products}
        close = difflib.get_close_matches(q, list(names), n=1, cutoff=0.75)
        return names[close[0]] if close else None

    def _not_found(what: str, ref: str) -> dict:
        return {"found": False, "message": f"No {what} matching '{ref}'", "source": _src(what, ref)}

    def get_product(product_id: str) -> dict:
        """Look up a product's catalogue record (specs, price, warranty, return window).

        Args:
            product_id: Product id or display name, case-insensitive (e.g. "nova x" or "nova-x-5g").

        Returns:
            The product fields plus found=True and a source, or {"found": False, ...}.
        """
        p = _resolve_product(product_id)
        if p is None:
            return _not_found("products", product_id)
        return {**p, "found": True, "source": _src("products", p["id"])}

    def get_price_and_offers(product_id: str, card_type: str = "", bank: str = "") -> dict:
        """Get a product's listed price and every offer, each marked eligible or not.

        An offer is ineligible if expired, if it does not cover the product, or if the
        given card type or bank does not qualify. Leave card_type and bank empty if unknown.

        Args:
            product_id: Product id or display name.
            card_type: "credit" or "debit" (optional).
            bank: Issuing bank, e.g. "HDFC" (optional).

        Returns:
            price, and offers: list of offers with eligible (bool) and reason (why not).
        """
        p = _resolve_product(product_id)
        if p is None:
            return _not_found("products", product_id)
        ct = card_type.strip().lower().removesuffix(" card").strip()
        bk = bank.strip().lower()
        offers = []
        for o in store.query("offers"):
            reasons = []
            if o["valid_until"] < _today().isoformat():
                reasons.append(f"expired on {o['valid_until']}")
            if p["id"] not in o["product_ids"]:
                reasons.append(f"does not cover {p['name']}")
            if ct and o["card_type"] not in ("any", ct):
                reasons.append(f"requires a {o['card_type']} card, not {ct}")
            if bk and o["banks"] and not any(b.lower() in bk for b in o["banks"]):
                reasons.append(f"only for banks: {', '.join(o['banks'])}")
            unverified = False
            if not reasons:
                missing = (o["card_type"] != "any" and not ct) or (o["banks"] and not bk)
                if missing:
                    unverified = True
                    need = f"{o['card_type']} card" if o["card_type"] != "any" else "card"
                    if o["banks"]:
                        need += " from " + "/".join(o["banks"])
                    reasons.append(f"requires {need}; card/bank not provided")
            offer = {**o, "eligible": not reasons, "reason": "; ".join(reasons)}
            if unverified:
                offer["eligibility_unverified"] = True
            offers.append(offer)
        return {"found": True, "product": p["name"], "price": p["price"], "offers": offers,
                "source": _src("products", p["id"])}

    def _stock_rows(pid: str) -> list[dict]:
        # separate helper: get_stock's `store` argument shadows the data store
        return store.query("stock", product_id=pid)

    def get_stock(product_id: str, colour: str = "", storage: int = 0, store: str = "") -> dict:
        """Check stock at a store for a product, optionally for one colour and storage size.

        Args:
            product_id: Product id or display name.
            colour: Colour, e.g. "blue" (optional).
            storage: Storage in GB, e.g. 256 (optional, 0 = any).
            store: Store name or code (default Koramangala / KOR).

        Returns:
            With colour and storage: count and in_stock for that variant, source record is the
            stock doc id. Otherwise a list of variants.
        """
        p = _resolve_product(product_id)
        if p is None:
            return _not_found("products", product_id)
        store_name = store.strip() or DEFAULT_STORE
        rows = [r for r in _stock_rows(p["id"])
                if store_name.lower() in (r["store"].lower(), r["id"].split("|")[0].lower())]
        if colour:
            rows = [r for r in rows if r["colour"].lower() == colour.strip().lower()]
        if storage:
            rows = [r for r in rows if r["storage"] == storage]
        if not rows:
            return {"found": False, "message": "No matching stock record",
                    "source": _src("stock", p["id"])}
        if colour and storage:
            r = rows[0]
            return {"found": True, "product": p["name"], "colour": r["colour"],
                    "storage": r["storage"], "store": r["store"], "count": r["count"],
                    "in_stock": r["count"] > 0, "source": _src("stock", r["id"])}
        variants = [{"colour": r["colour"], "storage": r["storage"], "count": r["count"],
                     "in_stock": r["count"] > 0} for r in rows]
        return {"found": True, "product": p["name"], "store": rows[0]["store"],
                "variants": variants, "in_stock": any(v["in_stock"] for v in variants),
                "source": _src("stock", ",".join(r["id"] for r in rows))}

    def get_delivery(pincode: str) -> dict:
        """Get delivery time (days) and fee for a pincode.

        Args:
            pincode: Six-digit pincode.

        Returns:
            city, days, fee, or {"found": False, ...} if the pincode is not serviced.
        """
        d = store.get("delivery", pincode.strip())
        if d is None:
            return _not_found("delivery", pincode)
        return {**d, "found": True, "source": _src("delivery", d["id"])}

    def get_customer(customer_id: str) -> dict:
        """Get a customer's purchase history and whether they hold an extended warranty.

        Args:
            customer_id: Customer id such as "CUS-001".

        Returns:
            name, purchases, has_extended_warranty, or {"found": False, ...}.
        """
        c = store.get("customers", customer_id.strip().upper())
        if c is None:
            return _not_found("customers", customer_id)
        purchases = [dict(x) for x in c["purchases"]]
        return {**c, "purchases": purchases, "found": True,
                "has_extended_warranty": any(x["extended_warranty"] for x in purchases),
                "source": _src("customers", c["id"])}

    def check_store_rules(statement_type: str, text: str) -> dict:
        """Return the store rules relevant to a statement (returns, pricing, warranty, ...).

        Args:
            statement_type: Kind of claim, e.g. "returns", "pricing", "warranty", "exchange",
                "delivery", "invoice".
            text: The statement itself; keywords here also select rules.

        Returns:
            rules: matching rule records (id, topic, text); found is False if none apply.
        """
        st, tx = statement_type.lower(), text.lower()
        topics = {t for t, kws in _TOPIC_KEYWORDS.items()
                  if t in st or any(k in st or k in tx for k in kws)}
        rules = [dict(r) for r in store.query("store_rules") if r["topic"] in topics]
        return {"found": bool(rules), "rules": rules,
                "source": _src("store_rules", ",".join(r["id"] for r in rules))}

    def search_docs(query: str) -> dict:
        """Search product and policy documents; returns the top 3 snippets with doc ids.

        Args:
            query: Natural-language search query.

        Returns:
            results: list of {id, snippet}.
        """
        try:
            results = search(query)
        except Exception as e:  # tools must not raise into the agent loop
            return {"found": False, "results": [], "error": str(e), "source": _src("docs", "")}
        return {"found": bool(results), "results": results,
                "source": _src("docs", results[0]["id"] if results else "")}

    return ToolList([get_product, get_price_and_offers, get_stock, get_delivery,
                     get_customer, check_store_rules, search_docs], store, search)
