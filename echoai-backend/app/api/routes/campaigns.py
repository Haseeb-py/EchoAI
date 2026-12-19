import json
from datetime import datetime
from uuid import uuid4

from fastapi import APIRouter, Depends, HTTPException, status
from sqlalchemy import func
from sqlalchemy.orm import Session
from pydantic import BaseModel

from app.api.deps import get_db, require_admin
from app.models.campaign import Campaign, CampaignAgentAssignment
from app.models.user import User
from app.models.operations import Call, Lead
from app.models.persona import Persona
from app.models.script import Script
from app.core.time import utcnow
from app.schemas.campaign import CAMPAIGN_STATUSES, CampaignCreate, CampaignListItem, CampaignOut, CampaignUpdate
from app.services.crm import reassign_lead

router = APIRouter(prefix="/campaigns")


class CampaignAssignmentIn(BaseModel):
    agent_id: str


@router.get("/{campaign_id}/assignments")
def campaign_assignments(campaign_id: str, db: Session = Depends(get_db), _user=Depends(require_admin)):
    if not db.get(Campaign, campaign_id):
        raise HTTPException(404, "Campaign not found")
    explicit = db.query(User.id).join(CampaignAgentAssignment, CampaignAgentAssignment.agent_id == User.id).filter(
        CampaignAgentAssignment.campaign_id == campaign_id, User.role == "agent", User.status == "active")
    legacy = db.query(User.id).join(Lead, Lead.assigned_agent_id == User.id).filter(
        Lead.campaign_id == campaign_id, User.role == "agent", User.status == "active")
    return {"agent_count": len({row[0] for row in explicit.all()} | {row[0] for row in legacy.all()})}


@router.post("/{campaign_id}/assignments")
def assign_campaign(campaign_id: str, payload: CampaignAssignmentIn, db: Session = Depends(get_db), _user=Depends(require_admin)):
    campaign = db.get(Campaign, campaign_id)
    if not campaign:
        raise HTTPException(404, "Campaign not found")
    if campaign.status in {"completed", "archived"}:
        raise HTTPException(409, "Completed or archived campaigns cannot be assigned")
    agent = db.get(User, payload.agent_id)
    if not agent or agent.role != "agent" or agent.status != "active":
        raise HTTPException(422, "Select an active agent")
    if not db.get(CampaignAgentAssignment, (campaign_id, agent.id)):
        db.add(CampaignAgentAssignment(campaign_id=campaign_id, agent_id=agent.id))
    unassigned = db.query(Lead).filter(Lead.campaign_id == campaign_id, Lead.assigned_agent_id.is_(None), Lead.suppressed_at.is_(None)).all()
    for lead in unassigned:
        reassign_lead(db, lead, agent.id, _user.id)
    db.commit()
    return {"campaign_id": campaign_id, "agent_id": agent.id, "campaign_status": campaign.status, "contacts_assigned": len(unassigned)}


def _require_valid_status(status_value: str) -> None:
    if status_value not in CAMPAIGN_STATUSES:
        raise HTTPException(status_code=422, detail=f"Invalid campaign status: {status_value}")


def _validate_references(db: Session, script_id: str | None, persona_id: str | None) -> None:
    if script_id and not db.query(Script).filter(Script.id == script_id).first():
        raise HTTPException(status_code=404, detail="Script not found")
    if persona_id and not db.query(Persona).filter(Persona.id == persona_id).first():
        raise HTTPException(status_code=404, detail="Persona not found")


def _validate_activation(db: Session, campaign: Campaign) -> None:
    if not campaign.script_id or not campaign.persona_id:
        raise HTTPException(status_code=409, detail="An active campaign requires an attached script and persona")
    if not all(value.strip() for value in (campaign.product, campaign.audience, campaign.goal, campaign.context)):
        raise HTTPException(status_code=409, detail="An active campaign requires product, audience, goal, and call context")
    if not all(value.strip() for value in (campaign.product, campaign.audience, campaign.goal, campaign.context)):
        raise HTTPException(status_code=409, detail="An active campaign requires product, audience, goal, and call context")
    script = db.query(Script).filter(Script.id == campaign.script_id).first()
    persona = db.query(Persona).filter(Persona.id == campaign.persona_id).first()
    if not script or not script.is_active:
        raise HTTPException(status_code=409, detail="An active campaign requires an active script")
    try:
        parsed = json.loads(script.content)
        nodes = parsed if isinstance(parsed, list) else parsed.get("nodes", [])
    except (TypeError, json.JSONDecodeError):
        nodes = []
    node_ids = [node.get("id") for node in nodes if isinstance(node, dict)]
    valid_types = {"opening", "discovery", "pitch", "objection", "closing"}
    valid_nodes = (
        len(nodes) >= 2
        and len(node_ids) == len(nodes)
        and all(isinstance(node_id, str) for node_id in node_ids)
        and len(set(node_ids)) == len(node_ids)
        and isinstance(nodes[0], dict)
        and nodes[0].get("type") == "opening"
        and all(
            isinstance(node, dict)
            and node.get("type") in valid_types
            and isinstance(node.get("id"), str)
            and isinstance(node.get("goal"), str) and node["goal"].strip()
            and isinstance(node.get("prompt"), str) and node["prompt"].strip()
            and isinstance(node.get("next_node_ids", []), list)
            and all(next_id in node_ids for next_id in node.get("next_node_ids", []))
            for node in nodes
        )
    )
    if not valid_nodes:
        raise HTTPException(status_code=409, detail="An active campaign requires a valid ordered node-based script")
    if not persona or not persona.is_active:
        raise HTTPException(status_code=409, detail="An active campaign requires an active persona")
    explicit = db.query(CampaignAgentAssignment).join(User, User.id == CampaignAgentAssignment.agent_id).filter(
        CampaignAgentAssignment.campaign_id == campaign.id, User.role == "agent", User.status == "active").first()
    legacy = db.query(Lead).join(User, User.id == Lead.assigned_agent_id).filter(
        Lead.campaign_id == campaign.id, User.role == "agent", User.status == "active").first()
    if not explicit and not legacy:
        raise HTTPException(status_code=409, detail="Assign this campaign to an active agent in Leads & CRM before activation")


def _transition(db: Session, campaign: Campaign, target: str) -> Campaign:
    allowed = {
        "draft": {"active"},
        "active": {"paused", "completed"},
        "paused": {"active", "completed"},
        "completed": {"archived"},
        "archived": set(),
    }
    if target not in allowed.get(campaign.status, set()):
        raise HTTPException(status_code=409, detail=f"Campaign cannot move from {campaign.status} to {target}")
    if target == "active":
        today = utcnow().date()
        if campaign.end_date and campaign.end_date < today:
            raise HTTPException(409, "This campaign has passed its end date")
        _validate_activation(db, campaign)
        script = db.query(Script).filter(Script.id == campaign.script_id).first()
        persona = db.query(Persona).filter(Persona.id == campaign.persona_id).first()
        campaign.script_snapshot_json = json.dumps({
            "id": script.id,
            "title": script.title,
            "summary": script.summary,
            "content": script.content,
        })
        campaign.persona_snapshot_json = json.dumps({
            "id": persona.id,
            "name": persona.name,
            "tone": persona.tone,
            "description": persona.description,
        })
    campaign.status = target
    now = utcnow()
    if target == "active":
        campaign.activated_at = now
    elif target == "completed":
        campaign.completed_at = now
    elif target == "archived":
        campaign.archived_at = now
    return campaign


def _stop_active_calls(db: Session, campaign: Campaign) -> None:
    """End live work when a campaign closes without deleting its audit history."""
    if campaign.status != "completed":
        return
    from app.services.post_call import finalize_interrupted_call

    # Persist the state transition within this transaction before reading
    # active calls, so concurrent admission sees either side of the change.
    db.flush()
    active_calls = db.query(Call).filter(Call.campaign_id == campaign.id, Call.status == "active").all()
    for call in active_calls:
        finalize_interrupted_call(db, call, campaign_stopped=True)


def retire_campaign(db: Session, campaign: Campaign) -> None:
    if campaign.status == "active":
        _transition(db, campaign, "completed")
        _stop_active_calls(db, campaign)
    elif campaign.status in {"draft", "paused"}:
        campaign.status = "completed"
        campaign.completed_at = utcnow()
    if campaign.status == "completed":
        _transition(db, campaign, "archived")


def expire_campaigns(db: Session) -> int:
    expired = db.query(Campaign).filter(Campaign.end_date.is_not(None), Campaign.end_date < utcnow().date(),
                                        Campaign.status.in_(["draft", "active", "paused"])).with_for_update().all()
    for campaign in expired:
        retire_campaign(db, campaign)
    db.commit()
    return len(expired)


@router.get("", response_model=list[CampaignListItem])
def list_campaigns(db: Session = Depends(get_db), _user=Depends(require_admin)):
    lead_counts = dict(db.query(Lead.campaign_id, func.count(Lead.id)).group_by(Lead.campaign_id).all())
    return [
        CampaignListItem(**CampaignOut.model_validate(campaign).model_dump(),
                         lead_count=lead_counts.get(campaign.id, 0))
        for campaign in db.query(Campaign).order_by(Campaign.created_at.desc()).all()
    ]


@router.post("", response_model=CampaignOut, status_code=status.HTTP_201_CREATED)
def create_campaign(payload: CampaignCreate, db: Session = Depends(get_db), _user=Depends(require_admin)):
    _require_valid_status(payload.status)
    if payload.status != "draft":
        raise HTTPException(status_code=422, detail="New campaigns must begin as draft")
    _validate_references(db, payload.script_id, payload.persona_id)
    campaign = Campaign(
        id=str(uuid4()),
        name=payload.name,
        product=payload.product,
        audience=payload.audience,
        goal=payload.goal,
        script_id=payload.script_id,
        persona_id=payload.persona_id,
        context=payload.context,
        status=payload.status,
        start_date=payload.start_date,
        end_date=payload.end_date,
    )
    db.add(campaign)
    for index, number in enumerate(payload.contact_numbers, 1):
        db.add(Lead(id=str(uuid4()), campaign_id=campaign.id, name=f"Contact {index}", contact=number))
    db.commit()
    db.refresh(campaign)
    return campaign


@router.get("/{campaign_id}", response_model=CampaignOut)
def get_campaign(campaign_id: str, db: Session = Depends(get_db), _user=Depends(require_admin)):
    campaign = db.query(Campaign).filter(Campaign.id == campaign_id).first()
    if not campaign:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Campaign not found")
    return campaign


@router.put("/{campaign_id}", response_model=CampaignOut)
def update_campaign(campaign_id: str, payload: CampaignUpdate, db: Session = Depends(get_db), _user=Depends(require_admin)):
    campaign = db.query(Campaign).filter(Campaign.id == campaign_id).first()
    if not campaign:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Campaign not found")
    configuration_fields = (
        "name", "product", "audience", "goal", "script_id", "persona_id", "context",
    )
    has_configuration_change = any(getattr(payload, field) is not None for field in configuration_fields)
    if campaign.status in {"completed", "archived"} and has_configuration_change:
        raise HTTPException(
            status_code=409,
            detail="Completed and archived campaign configuration is read-only history",
        )
    if campaign.status == "active" and has_configuration_change:
        raise HTTPException(
            status_code=409,
            detail="Pause or complete the active campaign before changing its configuration",
        )
    _validate_references(db, payload.script_id, payload.persona_id)

    if payload.name is not None:
        campaign.name = payload.name
    if payload.product is not None:
        campaign.product = payload.product
    if payload.audience is not None:
        campaign.audience = payload.audience
    if payload.goal is not None:
        campaign.goal = payload.goal
    if payload.script_id is not None:
        campaign.script_id = payload.script_id
    if payload.persona_id is not None:
        campaign.persona_id = payload.persona_id
    if payload.context is not None:
        campaign.context = payload.context
    if payload.status is not None:
        _require_valid_status(payload.status)
        if payload.status != campaign.status:
            _transition(db, campaign, payload.status)
            _stop_active_calls(db, campaign)

    db.commit()
    db.refresh(campaign)
    return campaign


@router.delete("/{campaign_id}", status_code=status.HTTP_204_NO_CONTENT)
def delete_campaign(campaign_id: str, db: Session = Depends(get_db), _user=Depends(require_admin)):
    campaign = db.query(Campaign).filter(Campaign.id == campaign_id).first()
    if not campaign:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Campaign not found")
    retire_campaign(db, campaign)
    db.commit()
    return None


@router.post("/{campaign_id}/activate", response_model=CampaignOut)
def activate_campaign(campaign_id: str, db: Session = Depends(get_db), _user=Depends(require_admin)):
    campaign = db.query(Campaign).filter(Campaign.id == campaign_id).first()
    if not campaign:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Campaign not found")

    _transition(db, campaign, "active")
    db.commit()
    db.refresh(campaign)
    return campaign


@router.post("/{campaign_id}/pause", response_model=CampaignOut)
def pause_campaign(campaign_id: str, db: Session = Depends(get_db), _user=Depends(require_admin)):
    campaign = db.query(Campaign).filter(Campaign.id == campaign_id).first()
    if not campaign:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Campaign not found")

    _transition(db, campaign, "paused")
    db.commit()
    db.refresh(campaign)
    return campaign


@router.post("/{campaign_id}/complete", response_model=CampaignOut)
def complete_campaign(campaign_id: str, db: Session = Depends(get_db), _user=Depends(require_admin)):
    campaign = db.query(Campaign).filter(Campaign.id == campaign_id).first()
    if not campaign:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Campaign not found")

    _transition(db, campaign, "completed")
    _stop_active_calls(db, campaign)
    db.commit()
    db.refresh(campaign)
    return campaign


@router.post("/{campaign_id}/archive", response_model=CampaignOut)
def archive_campaign(campaign_id: str, db: Session = Depends(get_db), _user=Depends(require_admin)):
    campaign = db.query(Campaign).filter(Campaign.id == campaign_id).first()
    if not campaign:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Campaign not found")
    _transition(db, campaign, "archived")
    db.commit()
    db.refresh(campaign)
    return campaign
