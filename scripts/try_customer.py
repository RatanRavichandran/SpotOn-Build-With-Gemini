"""Start the AI customer against the real Live model for a document (in memory, no Firestore) and
print what it says. Optional: pass a rep line to answer it with (sent as text, not audio).
python scripts/try_customer.py file.pdf"""
import asyncio
import sys

from agents.checker.store import MemoryStore
from backend.customer import Customer
from backend.kb import GenaiEmbedder, GenaiProfiler, KBService
from backend.live_session import make_genai_client
from config.pack import load_pack
from config.settings import settings


async def main(path: str) -> None:
    embedder = GenaiEmbedder(make_genai_client(settings, location=settings.embed_location), settings)
    svc = KBService(MemoryStore(), embedder, GenaiProfiler(make_genai_client(settings, location=settings.check_location), settings),
                    settings, load_pack("document"))
    kb = await svc.load((await svc.ingest(open(path, "rb").read(), path))["kb_id"])
    audio, words, events, done = [0], [], [], asyncio.Event()

    def turn_done():
        print("CUSTOMER:", "".join(words).strip(), f"({audio[0]} audio bytes)")
        words.clear()
        done.set()

    c = Customer(settings, kb, "en", on_audio=lambda b: audio.__setitem__(0, audio[0] + len(b)),
                 on_text=words.append, on_turn_done=turn_done, on_event=events.append)
    task = asyncio.create_task(c.run())
    await asyncio.wait_for(done.wait(), 40)
    print("events:", events)
    # answer with text so the model replies and moves to the next question
    await c._session.send_client_content(turns={"role": "user", "parts": [{"text": "Rep says: The Cove plan has a premium of 9,990 rupees a year."}]}, turn_complete=True)
    done.clear()
    await asyncio.wait_for(done.wait(), 40)
    await c.close()
    task.cancel()


asyncio.run(main(sys.argv[1]))
