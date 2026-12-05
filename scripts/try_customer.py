"""Start the AI customer against the real Live model for a document (in memory, no Firestore) and
print what it says: the persona and situation picked, its opening, and its reply to one rep line
(sent as text, not audio). The document is read once; each seed is one call.
python scripts/try_customer.py file.pdf [seed ...] [--lang hi-en] [--rep "rep line"]"""
import argparse
import asyncio
import random

from agents.checker.store import MemoryStore
from backend.customer import Customer
from backend.kb import GenaiEmbedder, GenaiProfiler, KBService
from backend.live_session import make_genai_client
from config.pack import load_pack
from config.settings import settings


async def one_call(kb, seed, lang: str, rep: str) -> None:
    audio, words, events, done = [0], [], [], asyncio.Event()
    said: list[str] = []

    def turn_done():
        line = "".join(words).strip()
        words.clear()
        if line:
            said.append(line)
            print("CUSTOMER:", line, f"({audio[0]} audio bytes)")
            done.set()

    c = Customer(settings, kb, lang, rng=random.Random(seed) if seed is not None else None,
                 on_audio=lambda b: audio.__setitem__(0, audio[0] + len(b)),
                 on_text=words.append, on_turn_done=turn_done, on_event=events.append)
    print(f"\n=== seed {seed} | persona {c.traits} | situation {c.situation!r}")
    leaks = [q["answer"] for q in kb.questions if q.get("answer") and q["answer"] in c._system]
    print("answer text in prompt:", leaks or "none")
    task = asyncio.create_task(c.run())
    try:
        await asyncio.wait_for(done.wait(), 40)
        done.clear()
        print("REP:", rep)
        await c._session.send_client_content(turns={"role": "user", "parts": [{"text": f"Rep says: {rep}"}]},
                                             turn_complete=True)
        await asyncio.wait_for(done.wait(), 40)
    finally:
        await c.close()
        task.cancel()
    answers = [q["answer"] for q in kb.questions if q.get("answer")]
    print("answer text spoken:", [a for a in answers if any(a.lower() in s.lower() for s in said)] or "none")


async def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("path")
    ap.add_argument("seeds", nargs="*", type=int)
    ap.add_argument("--lang", default="en")
    ap.add_argument("--rep", default="Yes.")
    a = ap.parse_args()
    embedder = GenaiEmbedder(make_genai_client(settings, location=settings.embed_location), settings)
    svc = KBService(MemoryStore(), embedder, GenaiProfiler(make_genai_client(settings, location=settings.check_location), settings),
                    settings, load_pack("document"))
    with open(a.path, "rb") as f:
        kb = await svc.load((await svc.ingest(f.read(), a.path))["kb_id"])
    print("situations:", kb.profile.get("situations"))
    print("questions:", [q["question"] for q in kb.questions])
    for seed in a.seeds or [None]:
        await one_call(kb, seed, a.lang, a.rep)


asyncio.run(main())
