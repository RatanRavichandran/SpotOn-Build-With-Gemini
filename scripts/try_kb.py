"""Read a PDF with the real models (in-memory store, nothing written to Firestore), print what was
understood, then check a few claims against it: python scripts/try_kb.py file.pdf "claim" ..."""
import asyncio
import sys

from agents.checker.agent import CallContext, Checker
from agents.checker.store import MemoryStore
from backend.kb import GenaiEmbedder, GenaiProfiler, KBService
from backend.live_session import make_genai_client
from backend.models import Statement
from config.pack import load_pack
from config.settings import settings


async def main(path: str, claims: list[str]) -> None:
    embedder = GenaiEmbedder(make_genai_client(settings, location=settings.embed_location), settings)
    svc = KBService(MemoryStore(), embedder, GenaiProfiler(make_genai_client(settings, location=settings.check_location), settings), settings,
                    load_pack("document"))
    out = await svc.ingest(open(path, "rb").read(), path)
    kb = await svc.load(out["kb_id"])
    print({k: v for k, v in out.items() if k != "kb_id"})
    print("vocab:", kb.profile["vocab"])
    for q in kb.questions:
        print(" Q p%d: %s" % (q["page"], q["question"]))
    pack = svc.pack_for(kb)
    checker = Checker([], load_pack("electronics"), settings, embedder=embedder)
    for i, claim in enumerate(claims, 1):
        stmt = Statement(id=f"s-{i}", speaker="rep", type="POLICY", text=claim, details={}, turn_id="t", t_spoken_end=0.0)
        res = await checker.check(stmt, CallContext(None, None, "en", kb=kb, pack=pack))
        print(f"\n{claim}\n  -> {res.result} ({res.confidence}) {[s.record + ': ' + s.value for s in res.sources]}\n  {res.right_fact}")


if __name__ == "__main__":
    asyncio.run(main(sys.argv[1], sys.argv[2:]))
