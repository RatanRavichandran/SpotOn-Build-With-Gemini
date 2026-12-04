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


def load_pack(name: str) -> Pack:
    with open(PACKS_DIR / f"{name}.yaml", encoding="utf-8") as f:
        return Pack.model_validate(yaml.safe_load(f))
