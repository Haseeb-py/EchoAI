from datetime import datetime

from pydantic import BaseModel, Field


class ScoreFactor(BaseModel):
    code: str
    points: int


class ScoreSnapshot(BaseModel):
    id: str
    call_id: str
    score: int = Field(ge=0, le=100)
    factors: list[ScoreFactor]
    version: str
    scored_at: datetime
    source: str
    actor_id: str | None


class LeadScoreDetail(BaseModel):
    lead_id: str
    current: ScoreSnapshot | None
    history: list[ScoreSnapshot]
