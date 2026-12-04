"""Deterministic fact lookup for the checker's hot path.

The ADK tool loop costs one model round trip per tool call. Everything a statement needs is
decided by its type and the spotter's details, so we read those records in code (all at once, in
threads, using the same tool functions the ADK agent has) and hand them to a single model call.
Each record keeps its `source` so the model can cite it.
"""
from __future__ import annotations

import asyncio
import logging
import re
from collections.abc import Callable
from typing import Any

from backend.models import Statement

log = logging.getLogger(__name__)

SEARCH_TIMEOUT_S = 2.4
_PINCODE = re.compile(r"\b\d{6}\b")


def _norm(s: str) -> str:
    return re.sub(r"[^a-z0-9]+", " ", s.lower()).strip()


def _product_ref(stmt: Statement, focus: str | None, products: list[dict]) -> str:
    """The spotter's product id, else a product named in the text, else the call's focus."""
    ref = stmt.details.get("product_id")
    if isinstance(ref, str) and ref.strip():
        return ref
    text = _norm(stmt.text)
    for p in products:
        name = _norm(p["name"])
        # "Nova X" is enough for "Nova X 5G": match the name, or its first two words
        if name in text or " ".join(name.split()[:2]) in text and len(name.split()) > 2:
            return p["id"]
    return focus or ""


def _int(v: Any) -> int:
    try:
        return int(str(v).strip().split()[0])
    except (ValueError, IndexError):
        return 0


async def fetch_facts(stmt: Statement, customer_id: str | None, focus: str | None, tools) -> dict[str, dict]:
    """Records for one statement, keyed by what they are. A lookup that fails is left out."""
    by_name = {t.__name__: t for t in tools}
    store = tools.store
    d = stmt.details
    jobs: dict[str, Callable[[], dict]] = {}

    products = await asyncio.to_thread(store.query, "products")
    pid = _product_ref(stmt, focus, products)
    if pid:
        jobs["product"] = lambda: by_name["get_product"](pid)
    kind = stmt.type

    if kind == "OFFER" and pid:
        def offers() -> dict:
            res = by_name["get_price_and_offers"](pid, str(d.get("card_type") or ""), str(d.get("bank") or ""))
            # offers for other products are noise for the model: fewer tokens in, faster answer
            res["offers"] = [o for o in res.get("offers", []) if o.get("product_ids") and
                             (res.get("source", {}).get("record") in o["product_ids"])]
            for o in res["offers"]:  # each offer is citable on its own (offers/OFF-12)
                o["source"] = {"from": "offers", "record": o["id"]}
            return res
        jobs["offers"] = offers
    elif kind == "STOCK" and pid:
        jobs["stock"] = lambda: by_name["get_stock"](
            pid, str(d.get("colour") or ""), _int(d.get("storage")), str(d.get("store") or ""))
    elif kind == "DELIVERY":
        pin = str(d.get("pincode") or "") or next(iter(_PINCODE.findall(stmt.text)), "")
        if pin:
            jobs["delivery"] = lambda: by_name["get_delivery"](pin)
    elif kind == "EXCHANGE":
        def grid() -> dict:
            rows = store.query("exchange_grid")
            return {"found": bool(rows), "rows": rows,
                    "source": {"from": "exchange_grid", "record": ",".join(r["id"] for r in rows)}}
        jobs["exchange_grid"] = grid
    elif kind == "CUSTOMER_FACT" and customer_id:
        jobs["customer"] = lambda: by_name["get_customer"](customer_id)
    elif kind == "SPEC":
        jobs["docs"] = lambda: by_name["search_docs"](stmt.text)

    topic = {"PRICE": "pricing", "OFFER": "pricing", "EXCHANGE": "exchange", "DELIVERY": "delivery",
             "WARRANTY": "warranty", "RETURNS": "returns", "CUSTOMER_FACT": "warranty"}.get(kind)
    if topic:
        jobs["store_rules"] = lambda: by_name["check_store_rules"](topic, stmt.text)

    async def run(name: str, fn: Callable[[], dict]):
        try:
            timeout = SEARCH_TIMEOUT_S if name == "docs" else None
            return name, await asyncio.wait_for(asyncio.to_thread(fn), timeout)
        except Exception as e:  # noqa: BLE001 - one missing record must not sink the check
            log.warning("lookup %s failed for %s: %r", name, stmt.id, e)
            return name, ({"found": False, "results": [], "source": {"from": "docs", "record": ""}}
                          if name == "docs" else None)

    done = await asyncio.gather(*(run(n, f) for n, f in jobs.items()))
    return {name: res for name, res in done if res is not None}
