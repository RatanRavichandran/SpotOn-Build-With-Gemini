from pathlib import Path

import yaml
from pydantic import BaseModel

PACKS_DIR = Path(__file__).parent / "packs"


class TypeSpec(BaseModel):
    seriousness: str
    checked_against: list[str]
    key_fields: list[str]
    example: str


class Pack(BaseModel):
    statement_types: dict[str, TypeSpec]
    vocab: list[str]
    domain_prompt: str
    customer_side_types: list[str]
    call_intro: str = "a live retail sales call"  # spotter and checker prompts: what kind of call this is


def load_pack(name: str) -> Pack:
    with open(PACKS_DIR / f"{name}.yaml", encoding="utf-8") as f:
        return Pack.model_validate(yaml.safe_load(f))


def pack_for_call(base: Pack, profile: dict) -> Pack:
    """The base document pack with one document's profile merged over it, in memory only.

    The profile comes from a model reading an uploaded file, so it only ever supplies words
    (vocabulary and the domain sentence). Statement types, seriousness and sources stay the base's.
    """
    vocab = [v for v in (profile.get("vocab") or []) if isinstance(v, str) and 0 < len(v) <= 60][:40]
    prompt = profile.get("domain_prompt")
    update: dict = {"vocab": [*vocab, *base.vocab]}
    if isinstance(prompt, str) and prompt.strip():
        update["domain_prompt"] = prompt.strip()[:600] + " " + base.domain_prompt
    return base.model_copy(update=update)
