"""Build backend/project_index.json: the repo's own code and docs, chunked and embedded, for
"Ask about the project" (backend/project_qa.py).

    set -a; . ./.env; set +a; PYTHONPATH=. python scripts/build_project_index.py

Only the files listed below are read; anything that looks like a secret is dropped first (a line,
or the whole file for a private key). Output is deterministic apart from the vectors, and chunks
whose text did not change keep their old vectors, so a rebuild only embeds what changed. Exits
without writing when the index is already current (use --force to re-embed everything).
"""
import argparse
import asyncio
import hashlib
import json
import os
import re
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
INDEX_PATH = Path("backend") / "project_index.json"

INCLUDE_DIRS = ("backend", "agents", "config", "scripts", "deploy", "tests", "web/src")
INCLUDE_FILES = ("README.md", "Dockerfile", "requirements.txt", "web/package.json", "docs/kb-deploy-notes.md")
SPEC_DIR = "docs/superpowers/specs"
TEXT_EXT = {".py", ".ts", ".js", ".css", ".md", ".sh", ".yaml", ".yml", ".json", ".toml", ".txt", ".html"}
SKIP_DIRS = {"__pycache__", "node_modules", ".venv", ".git", ".superpowers", "dist", ".pytest_cache"}
MAX_BYTES = 60 * 1024

CHUNK_LINES = 50
OVERLAP = 10
MIN_CHUNK = 30  # a chunk may end early, at a blank line or before a definition, but not before this
EMBED_GROUP = 24  # texts per embedding request (GenaiEmbedder's own batch size)
EMBED_CHARS = 36_000  # and characters per request: the model takes at most 20k tokens per request
ROUND = 5

REDACTED = "[line removed: possible secret]"
_DEF = re.compile(r"^(\s*(async\s+def|def|class)\s|(export\s+)?(async\s+)?(function|class|interface|const|type)\s|#{1,3}\s|@)")
_FILE_SECRETS = re.compile(r"-----BEGIN [A-Z ]*PRIVATE KEY-----|\"private_key\"\s*:")
_LINE_SECRETS = [
    re.compile(r"AIza[0-9A-Za-z_\-]{35}"),
    re.compile(r"ya29\.[0-9A-Za-z_\-]{20,}"),
    re.compile(r"\b(gh[pousr]_[A-Za-z0-9]{36,}|github_pat_[A-Za-z0-9_]{30,})"),
    re.compile(r"\bsk-[A-Za-z0-9_\-]{20,}"),
    re.compile(r"\bxox[abprs]-[A-Za-z0-9\-]{10,}"),
    # name = "literal" where the name says key/secret/token/password and the literal looks random
    re.compile(r"(?i)\w*(api_?key|secret|token|passw(or)?d)\w*[\"']?\s*[:=]\s*[\"']"
               r"(?=[^\"'\s]*\d)(?=[^\"'\s]*[a-z])[^\"'\s]{20,}[\"']"),
    # NAME=value at the start of a line (.env / shell style)
    re.compile(r"^\s*(export\s+)?[A-Z0-9_]*(API_KEY|SECRET|TOKEN|PASSWORD)[A-Z0-9_]*=[^\s\"'$]{16,}"),
]


def has_secret(text: str) -> bool:
    if _FILE_SECRETS.search(text):
        return True
    return any(p.search(line) for line in text.splitlines() for p in _LINE_SECRETS)


def _wanted(rel: str, path: Path) -> bool:
    name = path.name
    if name.startswith(".env") or rel == INDEX_PATH.as_posix():
        return False
    if path.suffix.lower() not in TEXT_EXT and name != "Dockerfile":
        return False
    return path.stat().st_size <= MAX_BYTES


def source_files(root: Path) -> list[str]:
    """Relative POSIX paths of every file the index covers, sorted."""
    root = Path(root)
    out: set[str] = set()
    for rel in INCLUDE_FILES:
        if (root / rel).is_file() and _wanted(rel, root / rel):
            out.add(rel)
    spec_dir = root / SPEC_DIR
    if spec_dir.is_dir():
        for p in spec_dir.glob("*.md"):
            out.add(p.relative_to(root).as_posix())
    for top in INCLUDE_DIRS:
        base = root / top
        if not base.is_dir():
            continue
        for dirpath, dirnames, filenames in os.walk(base):
            dirnames[:] = [d for d in dirnames if d not in SKIP_DIRS and not d.startswith(".")]
            for name in filenames:
                path = Path(dirpath) / name
                rel = path.relative_to(root).as_posix()
                if _wanted(rel, path):
                    out.add(rel)
    return sorted(out)


def _read(root: Path, rel: str) -> str:
    return (Path(root) / rel).read_bytes().decode("utf-8", errors="replace").replace("\r\n", "\n")


def clean_lines(root: Path, rel: str) -> list[str] | None:
    """The file's lines with secret-looking lines replaced (numbering kept), or None to drop it."""
    text = _read(root, rel)
    if _FILE_SECRETS.search(text):
        return None
    lines = text.split("\n")
    if lines and lines[-1] == "":
        lines.pop()
    return [REDACTED if any(p.search(line) for p in _LINE_SECRETS) else line for line in lines]


def source_hash(root: Path, files: list[str]) -> str:
    h = hashlib.sha256()
    for rel in files:
        h.update(rel.encode() + b"\0" + _read(root, rel).encode("utf-8") + b"\0")
    return h.hexdigest()


def chunk_lines(lines: list[str]) -> list[tuple[int, int, str]]:
    """(start, end, text) with 1-based inclusive line numbers; about CHUNK_LINES lines, OVERLAP shared."""
    n = len(lines)
    chunks: list[tuple[int, int, str]] = []
    start = 1
    while start <= n:
        end = min(n, start + CHUNK_LINES - 1)
        if end < n:
            for e in range(end, start + MIN_CHUNK - 2, -1):
                if not lines[e - 1].strip() or _DEF.match(lines[e]):  # lines[e] is line e+1
                    end = e
                    break
        text = "\n".join(lines[start - 1:end])
        if text.strip():
            chunks.append((start, end, text))
        if end >= n:
            break
        start = max(start + 1, end - OVERLAP + 1)
    return chunks


def _embed_text(path: str, text: str) -> str:
    return f"File: {path}\n{text}"


async def build_index(root: Path, embedder, *, embed_model: str, previous: dict | None = None) -> dict:
    files = source_files(root)
    known = {(c["path"], c["text"]): c["vector"] for c in (previous or {}).get("chunks", ())
             if (previous or {}).get("embed_model") == embed_model}
    chunks = []
    for rel in files:
        lines = clean_lines(root, rel)
        if lines is None:
            print(f"dropped (secret): {rel}", file=sys.stderr)
            continue
        for start, end, text in chunk_lines(lines):
            chunks.append({"path": rel, "start": start, "end": end, "text": text})
    todo = [c for c in chunks if (c["path"], c["text"]) not in known]
    groups: list[list[dict]] = []
    size = 0
    for c in todo:
        n = len(_embed_text(c["path"], c["text"]))
        if not groups or len(groups[-1]) >= EMBED_GROUP or size + n > EMBED_CHARS:
            groups.append([])
            size = 0
        groups[-1].append(c)
        size += n
    sem = asyncio.Semaphore(4)

    async def embed(group: list[dict]) -> None:
        async with sem:
            vectors = await embedder.embed([_embed_text(c["path"], c["text"]) for c in group])
        for c, v in zip(group, vectors, strict=True):
            known[(c["path"], c["text"])] = [round(float(x), ROUND) for x in v]

    await asyncio.gather(*(embed(g) for g in groups))
    for c in chunks:
        c["vector"] = known[(c["path"], c["text"])]
    return {"version": 1, "embed_model": embed_model, "source_hash": source_hash(root, files),
            "files": len(files), "chunks": chunks}


def write_index(path: Path, index: dict) -> None:
    """One chunk per line, so a rebuild's git diff shows which chunks changed."""
    head = {k: v for k, v in index.items() if k != "chunks"}
    body = ",\n".join(json.dumps(c, ensure_ascii=False, separators=(",", ":")) for c in index["chunks"])
    text = json.dumps(head, separators=(",", ":"))[:-1] + ',"chunks":[\n' + body + "\n]}\n"
    Path(path).write_text(text, encoding="utf-8", newline="\n")


def load_index(path: Path) -> dict | None:
    try:
        return json.loads(Path(path).read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return None


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    ap.add_argument("--force", action="store_true", help="re-embed every chunk")
    args = ap.parse_args(argv)

    from backend.kb import GenaiEmbedder
    from backend.live_session import make_genai_client
    from config.settings import settings

    out = ROOT / INDEX_PATH
    previous = None if args.force else load_index(out)
    files = source_files(ROOT)
    if previous and previous.get("source_hash") == source_hash(ROOT, files) \
            and previous.get("embed_model") == settings.embed_model:
        print(f"{INDEX_PATH.as_posix()} is current ({len(previous['chunks'])} chunks)")
        return 0
    embedder = GenaiEmbedder(make_genai_client(settings, location=settings.embed_location), settings)
    index = asyncio.run(build_index(ROOT, embedder, embed_model=settings.embed_model, previous=previous))
    write_index(out, index)
    print(f"wrote {INDEX_PATH.as_posix()}: {len(files)} files, {len(index['chunks'])} chunks")
    return 0


if __name__ == "__main__":
    sys.exit(main())
