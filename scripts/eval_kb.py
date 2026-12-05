"""Claim-level evaluation of document checking (real models, in-memory store, nothing written).

Each claim in data/samples/checks.json is a planted wrong claim, a correct one, or one the document
does not cover. This measures the checker on isolated claims; it is NOT a replay of spoken calls, so
it excludes transcription and spotting. Report it as that.
python -m scripts.eval_kb [sample-name ...]"""
import asyncio
import json
import sys
from pathlib import Path

from agents.checker.agent import CallContext, Checker
from agents.checker.store import MemoryStore
from backend.kb import GenaiEmbedder, GenaiProfiler, KBService
from backend.live_session import make_genai_client
from backend.models import Statement
from config.pack import load_pack
from config.settings import settings

ROOT = Path(__file__).resolve().parent.parent / "data" / "samples"
FLAGGED = {"WRONG", "AGAINST_RULES", "PARTLY_RIGHT"}


async def run_doc(name: str, checks: list[dict], embedder, profile_client) -> dict:
    svc = KBService(MemoryStore(), embedder, GenaiProfiler(profile_client, settings), settings, load_pack("document"))
    kb = await svc.load((await svc.ingest((ROOT / f"{name}.pdf").read_bytes(), name))["kb_id"])
    pack = svc.pack_for(kb)
    checker = Checker([], load_pack("electronics"), settings, embedder=embedder)
    sem = asyncio.Semaphore(4)

    async def one(i: int, c: dict):
        stmt = Statement(id=f"s-{i}", speaker="rep", type="POLICY", text=c["claim"], details={}, turn_id="t", t_spoken_end=0.0)
        async with sem:
            res = await checker.check(stmt, CallContext(None, None, "en", kb=kb, pack=pack))
        return c, res

    rows = await asyncio.gather(*(one(i, c) for i, c in enumerate(checks, 1)))
    return {"name": name, "rows": rows}


def summarize(results: list[dict]) -> None:
    tot = dict(wrong=0, found=0, right=0, false_alarm=0, nid=0, nid_quiet=0, nid_flagged=0)
    for r in results:
        print(f"\n== {r['name']}")
        for c, res in r["rows"]:
            flagged = res.result in FLAGGED
            ok = {"WRONG": flagged, "CORRECT": res.result == "CORRECT", "NOT_IN_DOC": res.result == "CANT_TELL"}[c["expect"]]
            print(f"  {'ok ' if ok else 'XX '} expect {c['expect']:<10} got {res.result:<13} {c['claim']}")
            if c["expect"] == "WRONG":
                tot["wrong"] += 1; tot["found"] += flagged
            elif c["expect"] == "CORRECT":
                tot["right"] += 1; tot["false_alarm"] += flagged
            else:
                tot["nid"] += 1; tot["nid_quiet"] += res.result == "CANT_TELL"; tot["nid_flagged"] += flagged
    print(f"\nPlanted mistakes found: {tot['found']}/{tot['wrong']}")
    print(f"Correct claims wrongly flagged: {tot['false_alarm']}/{tot['right']}")
    print(f"Not-in-document claims: {tot['nid_quiet']}/{tot['nid']} left quiet (CANT_TELL), {tot['nid_flagged']} wrongly flagged")


async def main(names: list[str]) -> None:
    checks = json.loads((ROOT / "checks.json").read_text(encoding="utf-8"))
    embedder = GenaiEmbedder(make_genai_client(settings, location=settings.embed_location), settings)
    profile_client = make_genai_client(settings, location=settings.check_location)
    results = [await run_doc(n, checks[n], embedder, profile_client) for n in (names or checks)]
    summarize(results)


if __name__ == "__main__":
    asyncio.run(main(sys.argv[1:]))
