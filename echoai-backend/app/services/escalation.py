"""Deterministic Module 6 escalation rules shared by text and live calls.

Rule contract (``module-6-escalation-v1``), evaluated in priority order:

1. A direct request for a human/supervisor creates a high alert.
2. Explicit critical/toxic-risk language creates a high alert.
3. A customer opt-out/refusal creates a high alert so a supervisor can verify
   that no further contact is attempted.
4. A strongly negative sentiment score (<= -0.65) or angry emotion creates a
   high alert.
5. Two unresolved objections in the same call create a high alert.
6. An exact policy or pricing question with no retrieved reference creates a supervisor alert.

Only one open alert is kept for a call/rule combination.  This makes retried
worker callbacks safe while retaining distinct risks as separate audit items.
"""

from __future__ import annotations

from dataclasses import dataclass
from uuid import uuid4

from sqlalchemy.orm import Session

from app.models.operations import Call, EscalationAlert, EscalationEvent
from app.services.crm import capture_opt_out

RULE_VERSION = "module-6-escalation-v1"
HUMAN_REQUEST_TERMS = ("human", "supervisor", "real person", "agent please")
CRITICAL_RISK_TERMS = ("cancel", "complaint", "legal action", "fraud")
SEVERE_NEGATIVE_SENTIMENT = -0.65
REPEATED_OBJECTION_COUNT = 2
MISSING_REFERENCE_REASON = "Requested detail unavailable in approved knowledge"


@dataclass(frozen=True)
class EscalationDecision:
    rule: str
    reason: str
    severity: str = "high"


def evaluate_escalation(
    text: str, *, cognitive: dict | None = None, sales: dict | None = None,
    unresolved_objections: int = 0, missing_reference: bool = False,
) -> EscalationDecision | None:
    """Return the first matching documented risk rule without writing state."""
    lowered = text.lower()
    cognitive = cognitive or {}
    sales = sales or {}
    if cognitive.get("intent") == "human_support" or any(term in lowered for term in HUMAN_REQUEST_TERMS):
        return EscalationDecision("human_request", "Customer requested human supervisor assistance")
    if any(term in lowered for term in CRITICAL_RISK_TERMS):
        return EscalationDecision("critical_risk_language", "Configured critical-risk language detected")
    if cognitive.get("intent") == "opt_out" or sales.get("objection_type") == "refusal":
        return EscalationDecision("opt_out", "Customer requested no further contact")
    score = cognitive.get("sentiment_score")
    if cognitive.get("emotion") == "angry" or (isinstance(score, (int, float)) and score <= SEVERE_NEGATIVE_SENTIMENT):
        return EscalationDecision("severe_negative_sentiment", "Severe negative customer sentiment detected")
    if unresolved_objections >= REPEATED_OBJECTION_COUNT:
        return EscalationDecision("repeated_objection", "Repeated unresolved objection")
    if missing_reference:
        return EscalationDecision("missing_reference", MISSING_REFERENCE_REASON, "medium")
    return None


def create_escalation_if_needed(
    db: Session, call: Call, *, text: str, actor_id: str,
    cognitive: dict | None = None, sales: dict | None = None,
    unresolved_objections: int = 0, missing_reference: bool = False,
) -> EscalationAlert | None:
    """Persist an alert/event for a matching rule, without committing the caller's transaction."""
    capture_opt_out(db, call, text, actor_id)
    decision = evaluate_escalation(
        text, cognitive=cognitive, sales=sales, unresolved_objections=unresolved_objections, missing_reference=missing_reference,
    )
    if not decision:
        return None
    existing = db.query(EscalationAlert).filter(
        EscalationAlert.call_id == call.id,
        EscalationAlert.reason == decision.reason,
        EscalationAlert.status != "resolved",
    ).first()
    if existing:
        return existing
    alert = EscalationAlert(
        id=str(uuid4()), call_id=call.id, campaign_id=call.campaign_id,
        reason=decision.reason, severity=decision.severity,
    )
    db.add_all([alert, EscalationEvent(
        id=str(uuid4()), alert_id=alert.id, actor_id=actor_id,
        action="auto_triggered", note=f"{RULE_VERSION}:{decision.rule}",
    )])
    return alert
