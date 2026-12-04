from typing import Literal

from pydantic import BaseModel, ConfigDict, Field


class Turn(BaseModel):
    id: str
    side: str
    text: str
    t_start: float
    t_end: float
    joins: int = 0


class Statement(BaseModel):
    id: str
    speaker: str
    type: str
    text: str
    details: dict = {}
    turn_id: str
    t_spoken_end: float


class Source(BaseModel):
    model_config = ConfigDict(populate_by_name=True)

    from_: str = Field(alias="from")
    record: str
    field: str
    value: str


class CheckResult(BaseModel):
    id: str
    speaker: str
    type: str
    text: str
    details: dict = {}
    result: str
    confidence: float
    seriousness: str
    sources: list[Source] = []
    right_fact: str | None = None
    say_this: str | None = None


class Note(BaseModel):
    id: str
    seq: int
    color: Literal["red", "yellow", "green"]
    status: Literal["open", "fixed", "seen"]
    check: CheckResult
    latency_ms: int
    created_at: float
    # keys: turn_closed, spotted, checked, pushed (epoch seconds); filled by CallSession
    timings: dict[str, float] = {}


class Draft(BaseModel):
    kind: Literal["crm_note", "review_case", "follow_up"]
    title: str
    body: str
    status: str = "pending"


class AfterCall(BaseModel):
    summary: str
    checked: int
    fixed: int
    open: list[str]
    drafts: list[Draft]
