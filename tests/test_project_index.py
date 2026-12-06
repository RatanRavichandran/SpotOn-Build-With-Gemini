"""The project index behind "Ask about the project": which files, which lines, no secrets, not stale."""
import asyncio
import json
from pathlib import Path

import pytest

from scripts import build_project_index as bpi

ROOT = Path(__file__).resolve().parents[1]
# Built by concatenation so this file never holds a real-looking key itself.
FAKE_GOOGLE_KEY = "AI" + "za" + "Sy" + "A" * 33
FAKE_PEM = "-----BEGIN " + "PRIVATE KEY-----"


class CountingEmbedder:
    def __init__(self):
        self.texts: list[str] = []
        self.batches: list[list[str]] = []

    async def embed(self, texts, *, query=False):
        self.texts.extend(texts)
        self.batches.append(list(texts))
        return [[0.123456789, -0.000004, float(len(t) % 7)] for t in texts]


def write(root: Path, rel: str, text: str = "x = 1\n") -> None:
    path = root / rel
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(text, encoding="utf-8")


@pytest.fixture
def repo(tmp_path):
    for rel in ["backend/main.py", "agents/checker/agent.py", "config/packs/electronics.yaml",
                "config/settings.py", "scripts/seed.py", "deploy/cloudrun.sh", "tests/test_x.py",
                "web/src/main.ts", "web/src/styles.css", "web/src/views/a.test.ts", "README.md",
                "Dockerfile", "requirements.txt", "web/package.json", "docs/kb-deploy-notes.md",
                "docs/superpowers/specs/design.md"]:
        write(tmp_path, rel)
    for rel in [".env", ".env.example", "web/.env.local", "backend/__pycache__/main.cpython-312.pyc",
                "web/node_modules/x/index.js", ".venv/lib/a.py", ".superpowers/sdd/a.py",
                "docs/HANDOFF-2026-12-04.md", "docs/OVERNIGHT-LOG.md", "docs/e2e-2026-12-06/t.md",
                "docs/superpowers/plans/plan.md", "data/docs/a.md", "runs/r.json",
                "backend/project_index.json", "web/src/assets/a.png", "web/public/results.json",
                "web/src/hearthly/sprite.svg", "backend/main.py.bak"]:
        write(tmp_path, rel)
    write(tmp_path, "tests/calls/big.json", "{}" + " " * (61 * 1024))
    write(tmp_path, "tests/calls/small.json", '{"a": 1}\n')
    return tmp_path


def test_walks_only_the_project_sources(repo):
    files = bpi.source_files(repo)
    assert files == sorted(files)
    assert set(files) == {
        "backend/main.py", "agents/checker/agent.py", "config/packs/electronics.yaml",
        "config/settings.py", "scripts/seed.py", "deploy/cloudrun.sh", "tests/test_x.py",
        "web/src/main.ts", "web/src/styles.css", "web/src/views/a.test.ts", "README.md",
        "Dockerfile", "requirements.txt", "web/package.json", "docs/kb-deploy-notes.md",
        "docs/superpowers/specs/design.md", "tests/calls/small.json",
    }


def test_the_real_repo_includes_the_core_files_and_no_env_file():
    files = set(bpi.source_files(ROOT))
    for rel in ["backend/main.py", "backend/decide.py", "config/settings.py", "README.md",
                "web/src/main.ts", "deploy/cloudrun.sh", "scripts/build_project_index.py"]:
        assert rel in files, rel
    assert not any(f.startswith((".env", "docs/HANDOFF", "docs/OVERNIGHT", "docs/e2e")) for f in files)
    assert "backend/project_index.json" not in files
    # Their fixtures are invented claims and fake answers about the project: never evidence.
    assert not files & {"tests/test_project_qa.py", "tests/test_project_index.py", "web/src/views/project-ask.test.ts"}


@pytest.mark.parametrize("line", [
    f'KEY = "{FAKE_GOOGLE_KEY}"',
    "GEMINI_API_KEY=" + "abcdefghijklmnopqrstuvwxyz012345",
    'judge_token = "' + "s3cr3t" * 5 + '"',
    "Authorization: Bearer ya29." + "a0AfH6SMB" * 4,
    "token: ghp_" + "A1b2C3d4" * 5,
    'API_KEY: "' + "sk-" + "x" * 40 + '"',
])
def test_secret_lines_are_dropped_but_line_numbers_kept(tmp_path, line):
    write(tmp_path, "backend/a.py", f"first = 1\n{line}\nthird = 3\n")
    lines = bpi.clean_lines(tmp_path, "backend/a.py")
    assert len(lines) == 3
    assert lines[0] == "first = 1" and lines[2] == "third = 3"
    assert lines[1] == bpi.REDACTED
    assert not bpi.has_secret("\n".join(lines))


@pytest.mark.parametrize("line", [
    'judge_token: str = Field("", validation_alias=AliasChoices("JUDGE_TOKEN", "judge_token"))',
    '--set-secrets "GEMINI_API_KEY=gemini-api-key:latest"',
    "GEMINI_API_KEY=",
    "test_harness_token = settings.test_harness_token",
])
def test_ordinary_config_lines_are_kept(tmp_path, line):
    write(tmp_path, "backend/a.py", line + "\n")
    assert bpi.clean_lines(tmp_path, "backend/a.py") == [line]


def test_a_file_holding_a_private_key_is_dropped_whole(tmp_path):
    write(tmp_path, "scripts/key.py", f'PEM = """{FAKE_PEM}\nMIIEv\n"""\n')
    assert bpi.clean_lines(tmp_path, "scripts/key.py") is None


def test_chunks_cover_every_line_with_bounded_overlap():
    lines = [f"line {i}" if i % 13 else "" for i in range(1, 131)]
    chunks = bpi.chunk_lines(lines)
    assert chunks[0][0] == 1 and chunks[-1][1] == 130
    covered = set()
    for (start, end, text), nxt in zip(chunks, chunks[1:] + [None]):
        assert 1 <= end - start + 1 <= bpi.CHUNK_LINES
        assert text == "\n".join(lines[start - 1:end])
        covered.update(range(start, end + 1))
        if nxt:
            assert start < nxt[0] <= end + 1 and end - nxt[0] + 1 <= bpi.OVERLAP
    assert covered == set(range(1, 131))


def test_chunks_prefer_to_end_before_a_definition():
    lines = ["x = 1"] * 44 + ["", "def f():", "    return 1"] + ["y = 2"] * 30
    first = bpi.chunk_lines(lines)[0]
    assert first[1] == 45  # ends at the blank line before `def f`, not mid-function


def test_blank_and_tiny_files_make_no_empty_chunks():
    assert bpi.chunk_lines([]) == []
    assert bpi.chunk_lines(["", "  "]) == []
    assert bpi.chunk_lines(["a = 1"]) == [(1, 1, "a = 1")]


def test_build_rounds_vectors_hashes_sources_and_reuses_unchanged_chunks(repo):
    write(repo, "backend/main.py", "\n".join(f"v{i} = {i}" for i in range(80)) + "\n")
    first = CountingEmbedder()
    index = asyncio.run(bpi.build_index(repo, first, embed_model="m"))
    assert index["source_hash"] == bpi.source_hash(repo, bpi.source_files(repo))
    assert index["embed_model"] == "m"
    chunk = next(c for c in index["chunks"] if c["path"] == "backend/main.py")
    assert set(chunk) == {"path", "start", "end", "text", "vector"}
    assert chunk["vector"][:2] == [0.12346, -0.0]
    assert first.texts[0].startswith("File: ")

    again = CountingEmbedder()
    same = asyncio.run(bpi.build_index(repo, again, embed_model="m", previous=index))
    assert again.texts == [] and same == index
    write(repo, "config/settings.py", "changed = True\n")
    third = CountingEmbedder()
    changed = asyncio.run(bpi.build_index(repo, third, embed_model="m", previous=index))
    assert len(third.texts) == 1 and changed["source_hash"] != index["source_hash"]


def test_embedding_requests_stay_under_the_model_input_limit(repo):
    for i in range(12):
        write(repo, f"backend/m{i}.py", "".join(f"value_{j} = '{'x' * 60}'\n" for j in range(200)))
    embedder = CountingEmbedder()
    asyncio.run(bpi.build_index(repo, embedder, embed_model="m"))
    assert len(embedder.batches) > 1
    for batch in embedder.batches:
        assert len(batch) <= bpi.EMBED_GROUP and sum(map(len, batch)) <= bpi.EMBED_CHARS


def test_source_hash_ignores_line_endings(repo):
    before = bpi.source_hash(repo, bpi.source_files(repo))
    (repo / "README.md").write_bytes(b"x = 1\r\n")
    assert bpi.source_hash(repo, bpi.source_files(repo)) == before


def test_committed_index_is_current_and_holds_no_secrets():
    path = ROOT / "backend" / "project_index.json"
    index = json.loads(path.read_text(encoding="utf-8"))
    assert index["source_hash"] == bpi.source_hash(ROOT, bpi.source_files(ROOT)), (
        "backend/project_index.json is stale: run "
        "`set -a; . ./.env; set +a; PYTHONPATH=. python scripts/build_project_index.py`")
    assert index["chunks"] and all(len(c["vector"]) == len(index["chunks"][0]["vector"]) for c in index["chunks"])
    assert not any(bpi.has_secret(c["text"]) for c in index["chunks"])
    assert {c["path"] for c in index["chunks"]} <= set(bpi.source_files(ROOT))
