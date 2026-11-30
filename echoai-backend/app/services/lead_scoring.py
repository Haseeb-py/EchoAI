"""Versioned lead scoring from persisted call intelligence."""

import json
from datetime import datetime
from uuid import uuid4

from sqlalchemy import or_, select
from sqlalchemy.orm import Session

from app.core.time import utcnow
from app.models.cognitive import TurnIntelligence
from app.models.lead_score import LeadScore
from app.models.operations import Call, Lead
from app.models.sales import TurnSalesIntelligence
from app.schemas.lead_score import LeadScoreDetail, ScoreFactor, ScoreSnapshot

SCORE_VERSION = "lead-rules-v1"
CONVERTED = frozenset({"converted", "conversion", "won", "sale"})
LOST = frozenset({"lost", "rejected", "refused", "not_interested", "opt_out"})
TERMINAL = ("completed", "disconnected", "stopped")


def normalized_outcome(value: str | None) -> str:
    return (value or "").strip().lower().replace(" ", "_").replace("-", "_")


def calculate_score(
    call: Call, cognitive: list[TurnIntelligence], sales: list[TurnSalesIntelligence],
    *, now: datetime,
) -> tuple[int, list[ScoreFactor]]:
    sentiment = sum(row.sentiment_score for row in cognitive) / len(cognitive) if cognitive else 0
    intents = {row.intent for row in cognitive}
    intent = -25 if "opt_out" in intents else 15 if intents & {"purchase_interest", "purchase"} else 0
    signal = 20 if any(row.commitment_confirmed or row.buying_signal == "commitment" for row in sales) else (
        8 if any(row.buying_signal == "interest" for row in sales) else 0
    )
    objections = sum(row.objection_type not in {"none", ""} for row in sales)
    outcome = normalized_outcome(call.outcome)
    outcome_points = 25 if outcome in CONVERTED else -25 if outcome in LOST else 0
    age_days = max(0, (now - (call.completed_at or call.started_at)).days)
    factors = [
        ScoreFactor(code="baseline", points=40),
        ScoreFactor(code="sentiment", points=round(20 * max(-1, min(1, sentiment)))),
        ScoreFactor(code="intent", points=intent),
        ScoreFactor(code="buying_signal", points=signal),
        ScoreFactor(code="objections", points=-min(15, objections * 5)),
        ScoreFactor(code="outcome", points=outcome_points),
        ScoreFactor(code="recency", points=-min(20, age_days // 7 * 5)),
    ]
    total = sum(factor.points for factor in factors)
    score = min(100, max(0, total))
    if score != total:
        factors.append(ScoreFactor(code="bounds", points=score - total))
    return score, factors


def refresh_lead_score(
    db: Session, lead_id: str | None, *, actor_id: str | None = None, source: str = "call_finished",
    finished_call_id: str | None = None,
) -> LeadScore | None:
    """Stage a recalculation and its CRM projection in the caller's transaction."""
    if not lead_id:
        return None
    lead = db.scalar(select(Lead).where(Lead.id == lead_id).with_for_update())
    if not lead:
        return None
    db.flush()
    call = db.scalar(select(Call).where(
        Call.lead_id == lead_id, Call.status.in_(TERMINAL), Call.completed_at.is_not(None),
        or_(
            Call.outcome.is_not(None) & (Call.outcome != ""),
            select(TurnIntelligence.id).where(TurnIntelligence.call_id == Call.id).exists(),
            select(TurnSalesIntelligence.id).where(TurnSalesIntelligence.call_id == Call.id).exists(),
        ),
    ).order_by(Call.completed_at.desc(), Call.id.desc()).limit(1))
    if not call or (finished_call_id and call.id != finished_call_id):
        return None
    cognitive = db.scalars(select(TurnIntelligence).where(TurnIntelligence.call_id == call.id)).all()
    sales = db.scalars(select(TurnSalesIntelligence).where(TurnSalesIntelligence.call_id == call.id)).all()
    if not cognitive and not sales and not normalized_outcome(call.outcome):
        return None
    now = utcnow()
    score, factors = calculate_score(call, cognitive, sales, now=now)
    row = LeadScore(id=str(uuid4()), lead_id=lead_id, call_id=call.id, score=score,
                    factors_json=json.dumps([factor.model_dump() for factor in factors]),
                    version=SCORE_VERSION, scored_at=now, source=source, actor_id=actor_id)
    db.add(row)
    lead.score = score
    return row


def scored_lead_ids(db: Session, ids: list[str]) -> set[str]:
    return set(db.scalars(select(LeadScore.lead_id).where(LeadScore.lead_id.in_(ids)).distinct()))


def score_detail(db: Session, lead_id: str) -> LeadScoreDetail:
    rows = db.scalars(select(LeadScore).where(LeadScore.lead_id == lead_id)
                     .order_by(LeadScore.scored_at.desc(), LeadScore.id.desc()).limit(50)).all()
    history = [ScoreSnapshot(
        id=row.id, call_id=row.call_id, score=row.score, factors=json.loads(row.factors_json),
        version=row.version, scored_at=row.scored_at, source=row.source, actor_id=row.actor_id,
    ) for row in rows]
    return LeadScoreDetail(lead_id=lead_id, current=history[0] if history else None, history=history)
