"""Ingest the sample PDFs in data/samples/ into Firestore as shared, read-only documents (no expiry).
Run once per environment, with the project's credentials:  python -m scripts.ingest_samples
Document ids are sample-<file name>, for example sample-nivrelta-familyspan."""
import asyncio
from pathlib import Path

from agents.checker.store import FirestoreStore
from backend.kb import GenaiEmbedder, GenaiProfiler, KBService
from backend.live_session import make_genai_client
from config.pack import load_pack
from config.settings import settings

ROOT = Path(__file__).resolve().parent.parent / "data" / "samples"


async def main() -> None:
    svc = KBService(FirestoreStore(settings.project),
                    GenaiEmbedder(make_genai_client(settings, location=settings.embed_location), settings),
                    GenaiProfiler(make_genai_client(settings, location=settings.check_location), settings),
                    settings, load_pack("document"))
    for pdf in sorted(ROOT.glob("*.pdf")):
        out = await svc.ingest_sample(f"sample-{pdf.stem}", pdf.read_bytes())
        print(out["kb_id"], "-", out["title"], f"({out['pages']} pages, {out['question_count']} questions, {sum(1 for q in out['qa'] if q['answer'])} with a verified answer)")


if __name__ == "__main__":
    asyncio.run(main())
