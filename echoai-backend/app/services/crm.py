"""Lead disposition, call-derived CRM outputs, and task ownership."""

import json
import re
from uuid import uuid4

from fastapi import HTTPException
from sqlalchemy.orm import Session

from app.models.campaign import Campaign
from app.models.operations import Call, CallTurn, FollowUp, Lead, LeadEvent
from app.models.user import User
from app.core.time import utcnow
from app.services.lead_scoring import CONVERTED, LOST, normalized_outcome

TRANSITIONS = {
    "new": ("qualified", "follow_up", "converted", "lost"),
    "qualified": ("follow_up", "converted", "lost"),
    "follow_up": ("qualified", "converted", "lost"),
    "converted": (),
    "lost": (),
}
FACT_LISTS = ("contact_details", "stated_needs")
FACT_TEXT = ("timeline", "budget_context", "decision_maker_context")
CONTACT = re.compile(r"[\w.+-]+@[\w-]+(?:\.[\w-]+)+|(?<!\w)\+?\d[\d ()-]{7,18}\d(?!\w)")
NO_CONTACT = re.compile(r"\b(?:stop (?:calling|contacting)|(?:do not|don['’]t) (?:call|contact)|remove me from (?:your|the) list|unsubscribe me)\b", re.IGNORECASE)


def normalized_contact(contact: str) -> str | None:
    contact = contact.strip()
    if re.fullmatch(r"\+?[\d\s().-]+", contact):
        digits = re.sub(r"\D", "", contact)
        return digits.removeprefix("00") or None
    return contact.casefold() if contact else None


def contact_is_suppressed(db: Session, lead: Lead) -> bool:
    key = normalized_contact(lead.contact)
    return bool(lead.suppressed_at or (key and db.query(Lead.id).filter_by(suppressed_contact=key).first()))


def capture_opt_out(db: Session, call: Call, text: str, actor_id: str) -> None:
    if not call.lead_id or not NO_CONTACT.search(text):
        return
    lead = db.query(Lead).filter_by(id=call.lead_id).with_for_update().first()
    if lead and not lead.suppressed_at:
        lead.suppressed_at = utcnow()
        lead.suppressed_contact = normalized_contact(lead.contact)
        record_event(db, lead, actor_id, "contact_suppressed", None, "explicit_opt_out")


def record_event(db: Session, lead: Lead, actor_id: str | None, action: str,
                 previous: str | None, next_value: str | None) -> None:
    db.add(LeadEvent(id=str(uuid4()), lead_id=lead.id, actor_id=actor_id,
                     action=action, previous_value=previous, next_value=next_value))


def get_lead(db: Session, lead_id: str, user: User, *, lock: bool = False) -> Lead:
    query = db.query(Lead).filter(Lead.id == lead_id)
    lead = (query.with_for_update() if lock else query).first()
    if not lead:
        raise HTTPException(404, "Lead not found")
    if user.role not in {"admin", "supervisor"} and (user.role != "agent" or lead.assigned_agent_id != user.id):
        raise HTTPException(403, "You do not have access to this lead")
    return lead


def require_editable(db: Session, lead: Lead) -> None:
    campaign = db.get(Campaign, lead.campaign_id)
    if campaign and campaign.status in {"completed", "archived"}:
        raise HTTPException(409, "Completed and archived campaign leads are read-only history")


def change_status(db: Session, lead: Lead, new_status: str, actor_id: str | None) -> None:
    if new_status not in TRANSITIONS:
        raise HTTPException(422, "Unknown lead status")
    if new_status == lead.status:
        return
    if new_status not in TRANSITIONS.get(lead.status, TRANSITIONS["new"]):
        raise HTTPException(409, f"Lead cannot move from {lead.status} to {new_status}")
    record_event(db, lead, actor_id, "status", lead.status, new_status)
    lead.status = new_status


def reassign_lead(db: Session, lead: Lead, assignee: str | None, actor_id: str) -> None:
    if lead.assigned_agent_id == assignee:
        return
    existing_agent = lead.assigned_agent_id
    for task in db.query(FollowUp).filter_by(lead_id=lead.id, status="pending"):
        if task.owner_id is None or task.owner_id == existing_agent:
            task.owner_id = assignee
    record_event(db, lead, actor_id, "assignment", existing_agent, assignee)
    lead.assigned_agent_id = assignee


def read_analysis(call: Call) -> dict:
    try:
        data = json.loads(call.analysis_json or "{}")
    except (TypeError, ValueError):
        return {}
    return data if isinstance(data, dict) else {}


def extracted_facts(value: object) -> dict:
    raw = value if isinstance(value, dict) else {}
    facts = {}
    for key in FACT_LISTS:
        items = raw.get(key)
        facts[key] = list(dict.fromkeys(item.strip()[:300] for item in items
                                       if isinstance(item, str) and item.strip()))[:30] if isinstance(items, list) else []
    for key in FACT_TEXT:
        text = raw.get(key)
        facts[key] = text.strip()[:2000] if isinstance(text, str) else ""
    return facts


def record_call_outputs(db: Session, call: Call, actor_id: str | None) -> None:
    """Persist extracted facts and attach summaries and recommendations to the lead."""
    analysis = read_analysis(call)
    facts = extracted_facts(analysis.get("extracted_lead_details"))
    turns = db.query(CallTurn.transcript).filter_by(call_id=call.id, speaker="customer").all()
    detected = [match.group().strip() for (text,) in turns for match in CONTACT.finditer(text)
                if "@" in match.group() or 10 <= sum(char.isdigit() for char in match.group()) <= 15]
    facts["contact_details"] = list(dict.fromkeys([*facts["contact_details"], *detected]))[:30]
    analysis["extracted_lead_details"] = facts
    call.analysis_json = json.dumps(analysis)
    if not call.lead_id:
        return
    lead = db.query(Lead).filter_by(id=call.lead_id).with_for_update().first()
    if not lead:
        return
    db.flush()
    latest = db.query(Call.id).filter(
        Call.lead_id == lead.id, Call.status.in_(("completed", "disconnected", "stopped")),
        Call.summary != "",
    ).order_by(
        Call.completed_at.desc().nulls_last(), Call.id.desc(),
    ).first()
    is_latest = latest is not None and latest.id == call.id
    if is_latest and call.summary:
        lead.summary = call.summary
    outcome = normalized_outcome(call.outcome)
    next_status = "converted" if outcome in CONVERTED else "lost" if outcome in LOST else "follow_up"
    actionable = call.status == "completed" or outcome in CONVERTED | LOST or bool(call.follow_up_recommendation.strip())
    if is_latest and actionable and next_status in TRANSITIONS.get(lead.status, TRANSITIONS["new"]):
        change_status(db, lead, next_status, actor_id)
    note = call.follow_up_recommendation.strip()
    if note and outcome not in LOST and not db.query(FollowUp).filter_by(source_call_id=call.id).first():
        db.add(FollowUp(id=str(uuid4()), lead_id=lead.id, source_call_id=call.id,
                        owner_id=lead.assigned_agent_id, note=note[:2000]))
