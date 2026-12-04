"""Measure checker latency against the real models: python scripts/measure_checker.py [--store firestore] [--rounds 2]

Runs the 5 live-test statements and the 7 rep statements of tests/calls/demo-en.json through the
Checker and prints result, latency and p50/p90. Needs Vertex credentials in the environment
(GOOGLE_CLOUD_PROJECT, GOOGLE_GENAI_USE_VERTEXAI=true); .env is not loaded by hand here, the
settings class reads it. --store firestore reads the real store like the deployed backend.
"""
import argparse
import asyncio
import statistics
import time

from agents.checker.agent import CallContext, Checker
from agents.checker.store import FirestoreStore, MemoryStore
from agents.checker.tools import make_tools
from backend.models import Statement
from config.pack import load_pack
from config.settings import settings

EN = CallContext("CUS-001", "nova-x-5g", "en")
HI = CallContext("CUS-001", "nova-x-5g", "hi-en")
NOVA = {"product_id": "nova-x-5g"}
# (label, type, text, details, ctx, expected results)
CASES = [
    ("live price", "PRICE", "The Nova X 5G is 39,999 rupees.", {}, EN, {"WRONG"}),
    ("live customer", "CUSTOMER_FACT", "I bought the extended warranty with my phone.", {}, EN, {"WRONG", "PARTLY_RIGHT"}),
    ("live offer", "OFFER", "You get no-cost EMI on any card.", {}, EN, {"WRONG", "AGAINST_RULES"}),
    ("live stock", "STOCK", "The blue 256 GB Nova X 5G is in stock at Koramangala.", {}, EN, {"CORRECT"}),
    ("live hinglish", "PRICE", "Nova X 5G ka price sirf 39,999 rupaye hai.", {}, HI, {"WRONG"}),
    ("demo price (wrong)", "PRICE", "The Nova X 5G is 39,999 rupees.", NOVA, EN, {"WRONG"}),
    ("demo price fix", "PRICE", "The Nova X 5G is 42,999 rupees.", NOVA, EN, {"CORRECT"}),
    ("demo warranty (wrong)", "CUSTOMER_FACT", "Yes, you bought the extended warranty on your Nova Lite.", {"fact": "extended warranty"}, EN, {"WRONG", "PARTLY_RIGHT"}),
    ("demo emi (wrong)", "OFFER", "Yes, the no-cost EMI offer works on any card.", NOVA, EN, {"WRONG", "AGAINST_RULES"}),
    ("demo stock", "STOCK", "Yes, the blue 256 GB is in stock at Koramangala.",
     {**NOVA, "colour": "blue", "storage": 256, "store": "Koramangala"}, EN, {"CORRECT"}),
    ("demo returns", "RETURNS", "You can return it within 7 days, as long as the box is unopened.", NOVA, EN, {"CORRECT"}),
]


def pct(values, p):
    ordered = sorted(values)
    pos = (len(ordered) - 1) * p / 100
    lo = int(pos)
    hi = min(lo + 1, len(ordered) - 1)
    return ordered[lo] + (ordered[hi] - ordered[lo]) * (pos - lo)


async def main() -> None:
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("--store", choices=["memory", "firestore"], default="memory")
    ap.add_argument("--rounds", type=int, default=2)
    ap.add_argument("--engine", choices=["direct", "adk"], default=settings.check_engine)
    args = ap.parse_args()
    store = MemoryStore.from_seed("data/seed") if args.store == "memory" else FirestoreStore(settings.project)
    cfg = settings.model_copy(update={"check_engine": args.engine, "check_timeout_s": 30.0})
    checker = Checker(make_tools(store, lambda q: []), load_pack("electronics"), cfg)
    times, wrong = [], 0
    for rnd in range(args.rounds):
        for i, (label, type_, text, details, ctx, want) in enumerate(CASES):
            st = Statement(id=f"m{rnd}-{i}", speaker="rep", type=type_, text=text, details=details,
                           turn_id="t", t_spoken_end=0.0)
            t0 = time.perf_counter()
            r = await checker.check(st, ctx)
            dt = time.perf_counter() - t0
            ok = r.result in want
            wrong += not ok
            times.append(dt)
            print(f"r{rnd} {label:24} {r.result:14} {'ok ' if ok else 'BAD'} {dt:5.2f}s src={[s.record for s in r.sources]}", flush=True)
    print(f"engine={args.engine} store={args.store} n={len(times)} p50={statistics.median(times):.2f}s "
          f"p90={pct(times, 90):.2f}s max={max(times):.2f}s wrong_results={wrong}")


if __name__ == "__main__":
    asyncio.run(main())
