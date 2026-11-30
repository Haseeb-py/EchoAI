from datetime import datetime, timezone
from typing import Literal
from uuid import uuid4

from fastapi import APIRouter, Depends, HTTPException, Query
from pydantic import AwareDatetime, BaseModel, ConfigDict, Field
from sqlalchemy import func, or_
from sqlalchemy.orm import Session

from app.api.deps import get_current_user, get_db
from app.core.time import utcnow
from app.models.campaign import Campaign
from app.models.cognitive import CallExperience, TurnIntelligence
from app.models.lead_score import LeadScore
from app.models.operations import Call, CallState, CallTurn, FollowUp, Lead, LeadEvent, PostCallJob
from app.models.sales import CallSalesSummary
from app.models.user import User
from app.services.crm import TRANSITIONS, change_status, extracted_facts, get_lead, read_analysis, require_editable

router = APIRouter(prefix="/crm")
Priority = Literal["low", "normal", "high"]


class Disposition(BaseModel):
    model_config = ConfigDict(extra="forbid")
    status: Literal["new", "qualified", "follow_up", "converted", "lost"]


class TaskInput(BaseModel):
    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)
    due_at: AwareDatetime
    note: str = Field(min_length=1, max_length=2000)
    priority: Priority = "normal"


class TaskStatus(BaseModel):
    model_config = ConfigDict(extra="forbid")
    status: Literal["completed", "cancelled"]


def scoped_leads(db: Session, user: User):
    if user.role in {"admin", "supervisor"}:
        return db.query(Lead)
    if user.role == "agent":
        return db.query(Lead).filter(Lead.assigned_agent_id == user.id)
    raise HTTPException(403, "Lead access is not available for this role")


@router.get("/leads")
def list_leads(
    q: str = Query("", max_length=200), temperature: Literal["hot", "warm", "cold", "unscored"] | None = None,
    page: int = Query(1, ge=1), page_size: int = Query(20, ge=1, le=100),
    db: Session = Depends(get_db), user: User = Depends(get_current_user),
):
    latest = db.query(func.max(func.coalesce(Call.completed_at, Call.started_at))).filter(
        Call.lead_id == Lead.id,
    ).correlate(Lead).scalar_subquery()
    scored = db.query(LeadScore.id).filter(LeadScore.lead_id == Lead.id).exists()
    query = scoped_leads(db, user)
    if q := q.strip():
        matches = [Lead.name.icontains(q, autoescape=True), Lead.contact.icontains(q, autoescape=True)]
        digits = "".join(char for char in q if char.isascii() and char.isdigit())
        if digits and all(char in "0123456789+()- ." for char in q):
            contact = Lead.contact
            for separator in "+()- .":
                contact = func.replace(contact, separator, "")
            matches.append(contact.contains(digits))
        query = query.filter(or_(*matches))
    if temperature == "hot":
        query = query.filter(scored, Lead.score >= 70)
    elif temperature == "warm":
        query = query.filter(scored, Lead.score >= 40, Lead.score < 70)
    elif temperature == "cold":
        query = query.filter(scored, Lead.score < 40)
    elif temperature == "unscored":
        query = query.filter(~scored)
    total = query.count()
    rows = query.add_columns(latest.label("last_interaction"), scored.label("scored")).order_by(
        latest.desc().nulls_last(), Lead.created_at.desc(), Lead.id,
    ).offset((page - 1) * page_size).limit(page_size).all()
    return {"total": total, "items": [{
        "id": lead.id, "name": lead.name, "contact": lead.contact, "status": lead.status,
        "campaign_id": lead.campaign_id, "assigned_agent_id": lead.assigned_agent_id, "summary": lead.summary,
        "last_interaction": last_interaction, "score": lead.score if has_score else None,
        "temperature": ("hot" if lead.score >= 70 else "warm" if lead.score >= 40 else "cold") if has_score else "unscored",
    } for lead, last_interaction, has_score in rows]}


def as_utc(value: datetime | None) -> datetime | None:
    return value.replace(tzinfo=timezone.utc) if value else None


def task_payload(task: FollowUp, now: datetime) -> dict:
    return {"id": task.id, "lead_id": task.lead_id, "owner_id": task.owner_id,
            "source_call_id": task.source_call_id, "note": task.note, "priority": task.priority,
            "status": task.status, "due_at": as_utc(task.due_at), "completed_at": as_utc(task.completed_at),
            "completed_by": task.completed_by,
            "due": task.status == "pending" and task.due_at is not None and task.due_at <= now}


@router.get("/reminders")
def due_reminders(db: Session = Depends(get_db), user: User = Depends(get_current_user)):
    now = utcnow()
    ids = scoped_leads(db, user).with_entities(Lead.id)
    query = db.query(FollowUp, Lead.name).join(Lead, Lead.id == FollowUp.lead_id).filter(
        Lead.id.in_(ids.statement), FollowUp.status == "pending", FollowUp.due_at <= now,
    )
    total = query.count()
    return {"total": total, "items": [
        {**task_payload(task, now), "lead_name": name}
        for task, name in query.order_by(FollowUp.due_at, FollowUp.id).limit(20)
    ]}


@router.get("/leads/{lead_id}")
def lead_detail(lead_id: str, db: Session = Depends(get_db), user: User = Depends(get_current_user)):
    lead = get_lead(db, lead_id, user)
    campaign = db.get(Campaign, lead.campaign_id)
    owner = db.get(User, lead.assigned_agent_id) if lead.assigned_agent_id else None
    interactions = db.query(Call).filter_by(lead_id=lead_id).order_by(Call.started_at.desc(), Call.id).all()
    takeover = dict(db.query(CallState.call_id, CallState.takeover_actor_id).filter(
        CallState.call_id.in_([call.id for call in interactions]), CallState.takeover_actor_id.is_not(None),
    ).all())
    queued = {call_id for (call_id,) in db.query(PostCallJob.call_id).filter(
        PostCallJob.call_id.in_([call.id for call in interactions]),
    )}
    events = db.query(LeadEvent).filter_by(lead_id=lead_id).order_by(LeadEvent.created_at.desc(), LeadEvent.id).all()
    tasks = db.query(FollowUp).filter_by(lead_id=lead_id).order_by(FollowUp.created_at.desc(), FollowUp.id).all()
    owners = dict(db.query(User.id, User.name).filter(User.id.in_({task.owner_id for task in tasks if task.owner_id})).all())
    now = utcnow()
    return {
        "id": lead.id, "name": lead.name, "contact": lead.contact, "summary": lead.summary, "status": lead.status,
        "campaign_name": campaign.name if campaign else "Unknown campaign",
        "owner_name": owner.name if owner else "Unassigned",
        "editable": not campaign or campaign.status not in {"completed", "archived"},
        "allowed_statuses": TRANSITIONS.get(lead.status, TRANSITIONS["new"]),
        "calls": [{"id": call.id, "status": call.status, "outcome": call.outcome, "summary": call.summary,
                   "started_at": as_utc(call.started_at), "follow_up_recommendation": call.follow_up_recommendation,
                   "analysis_status": read_analysis(call).get("analysis_status"),
                   "analysis_pending": call.id in queued and not call.summary,
                   "can_retry_analysis": call.status in {"completed", "disconnected", "stopped"} and call.id not in queued
                   and (not read_analysis(call).get("summary") or read_analysis(call).get("analysis_status") == "unavailable")
                   and (user.role == "admin" or user.id == takeover.get(call.id, call.agent_id)),
                   "key_points": read_analysis(call).get("key_points", []),
                   "next_actions": read_analysis(call).get("next_actions", []),
                   "facts": extracted_facts(read_analysis(call).get("extracted_lead_details"))} for call in interactions],
        "follow_ups": [{**task_payload(task, now), "owner_name": owners.get(task.owner_id, "Unassigned")} for task in tasks],
        "events": [{"id": event.id, "action": event.action, "actor_id": event.actor_id,
                    "previous_value": event.previous_value, "next_value": event.next_value,
                    "created_at": as_utc(event.created_at)} for event in events],
    }


@router.get("/leads/{lead_id}/calls/{call_id}")
def lead_interaction(lead_id: str, call_id: str, db: Session = Depends(get_db), user: User = Depends(get_current_user)):
    get_lead(db, lead_id, user)
    call = db.query(Call).filter_by(id=call_id, lead_id=lead_id).first()
    if not call:
        raise HTTPException(404, "Interaction not found for this lead")
    turns = db.query(CallTurn).filter_by(call_id=call_id).order_by(CallTurn.sequence).all()
    cognitive = {row.call_turn_id: row for row in db.query(TurnIntelligence).filter_by(call_id=call_id)}
    experience = db.get(CallExperience, call_id)
    sales = db.get(CallSalesSummary, call_id)
    analysis = read_analysis(call)
    return {"overall_sentiment": experience.overall_sentiment if experience and cognitive else analysis.get("overall_sentiment"),
            "objections": analysis.get("objections") or ([sales.primary_objection] if sales and sales.objection_count else []),
            "turns": [{"sequence": turn.sequence, "speaker": turn.speaker, "transcript": turn.transcript,
                       "sentiment": row.sentiment if (row := cognitive.get(turn.id)) else None,
                       "sentiment_score": row.sentiment_score if row else None} for turn in turns]}


@router.put("/leads/{lead_id}/status")
def update_status(lead_id: str, payload: Disposition, db: Session = Depends(get_db), user: User = Depends(get_current_user)):
    lead = get_lead(db, lead_id, user, lock=True)
    require_editable(db, lead)
    change_status(db, lead, payload.status, user.id)
    db.commit()
    return {"status": lead.status}


def update_schedule(task: FollowUp, payload: TaskInput) -> None:
    due_at = payload.due_at.astimezone(timezone.utc).replace(tzinfo=None)
    if due_at <= utcnow():
        raise HTTPException(422, "Choose a future date and time for the reminder")
    task.due_at = due_at
    task.note = payload.note
    task.priority = payload.priority


@router.post("/leads/{lead_id}/follow-ups", status_code=201)
def create_task(lead_id: str, payload: TaskInput, db: Session = Depends(get_db), user: User = Depends(get_current_user)):
    lead = get_lead(db, lead_id, user, lock=True)
    require_editable(db, lead)
    task = FollowUp(id=str(uuid4()), lead_id=lead.id, owner_id=lead.assigned_agent_id or user.id)
    update_schedule(task, payload)
    db.add(task)
    db.commit()
    return task_payload(task, utcnow())


def open_task(db: Session, lead_id: str, task_id: str, user: User) -> FollowUp:
    get_lead(db, lead_id, user, lock=True)
    task = db.query(FollowUp).filter_by(id=task_id, lead_id=lead_id).with_for_update().first()
    if not task:
        raise HTTPException(404, "Follow-up not found for this lead")
    if task.status != "pending":
        raise HTTPException(409, "This follow-up is already closed")
    return task


@router.put("/leads/{lead_id}/follow-ups/{task_id}")
def schedule_task(lead_id: str, task_id: str, payload: TaskInput,
                  db: Session = Depends(get_db), user: User = Depends(get_current_user)):
    task = open_task(db, lead_id, task_id, user)
    lead = db.get(Lead, lead_id)
    require_editable(db, lead)
    update_schedule(task, payload)
    task.owner_id = lead.assigned_agent_id or task.owner_id or user.id
    db.commit()
    return task_payload(task, utcnow())


@router.put("/leads/{lead_id}/follow-ups/{task_id}/status")
def close_task(lead_id: str, task_id: str, payload: TaskStatus,
               db: Session = Depends(get_db), user: User = Depends(get_current_user)):
    task = open_task(db, lead_id, task_id, user)
    task.status = payload.status
    task.completed_at = utcnow()
    task.completed_by = user.id
    db.commit()
    return task_payload(task, utcnow())
