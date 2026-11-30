"""Low-latency operational APIs shared by the 3A voice pipeline and Track B."""

import csv
import json
import re
import logging
import httpx
from datetime import date, datetime, timedelta
from io import StringIO
from uuid import uuid4

from fastapi import APIRouter, Depends, HTTPException, status
from fastapi.responses import StreamingResponse
from sqlalchemy import func, update
from sqlalchemy.orm import Session

from app.api.deps import get_current_user, get_db, require_admin
from app.models.campaign import Campaign
from app.models.operations import Call, CallState, CallTurn, EscalationAlert, EscalationEvent, KnowledgeEntry, Lead, ObjectionEntry, SupervisorMessage
from app.models.voice_session import VoiceSession
from app.models.cognitive import CallExperience, TurnIntelligence
from app.models.sales import CallSalesSummary, TurnSalesIntelligence
from app.models.script import Script
from app.models.user import User
from app.models.system_setting import SystemSetting
from app.api.routes.system_settings import SETTING_ID
from app.core.time import utcnow
from app.core.config import settings
from app.services.live_call_flow import script_nodes, transition_customer_stage
from app.services.cognitive_intelligence import aggregate_call_experience, as_payload, persist_turn_intelligence
from app.services.sales_intelligence import aggregate_call_sales_intelligence, as_payload as sales_as_payload, persist_turn_sales_intelligence
from app.services.lead_scoring import TERMINAL, refresh_lead_score, score_detail, scored_lead_ids
from app.services.analytics import summarize_calls
from app.services.crm import TRANSITIONS, change_status, contact_is_suppressed, read_analysis, reassign_lead, record_call_outputs, record_event
from app.services.security_audit import record_security_event
from app.services.post_call import analysis_prompt as _analysis_prompt, disconnect_call
from app.schemas.lead_score import LeadScoreDetail
from app.services.escalation import create_escalation_if_needed
from app.schemas.operations import (
    CallAnalysisPrompt,
    CallComplete,
    CallCreate,
    CallControl,
    EscalationAction,
    KnowledgeCreate,
    KnowledgeUpdate,
    LeadCreate,
    LeadUpdate,
    ObjectionCreate,
    ObjectionUpdate,
    SupervisorWhisperCreate,
    TurnCreate,
    TurnResponse,
)

router = APIRouter()
logger = logging.getLogger(__name__)
admin_router = APIRouter(prefix="/scripts/{script_id}/objections")



def _require_call_read_access(call: Call, user: User) -> None:
    """Agents only see their assigned calls; supervisors retain monitoring access."""
    if user.role in {"admin", "supervisor"}:
        return
    if user.role != "agent" or call.agent_id != user.id:
        raise HTTPException(status_code=403, detail="You do not have access to this call")


def _require_call_write_access(call: Call, user: User) -> None:
    """Only the assigned agent or an administrator may progress a call."""
    if user.role == "admin" or (user.role == "agent" and call.agent_id == user.id):
        return
    raise HTTPException(status_code=403, detail="You cannot update this call")


def _require_call_finish_access(db: Session, call: Call, user: User) -> None:
    state = db.get(CallState, call.id)
    if state and state.takeover_actor_id:
        if user.role == "admin" or user.id == state.takeover_actor_id:
            return
        raise HTTPException(status_code=403, detail="Only the takeover owner or an administrator may end this call")
    _require_call_write_access(call, user)


def _script_nodes(script: Script | None = None, content: str | None = None) -> list[dict]:
    """Accept legacy text scripts and canonical JSON-node scripts during migration."""
    source = content if content is not None else (script.content if script else None)
    if not source:
        return []
    try:
        parsed = json.loads(source)
        nodes = parsed.get("nodes", []) if isinstance(parsed, dict) else parsed
        return nodes if isinstance(nodes, list) else []
    except (TypeError, json.JSONDecodeError):
        return []


def _campaign_script_nodes(db: Session, campaign: Campaign) -> list[dict]:
    """Use the activation snapshot so historical calls never drift with later edits."""
    try:
        snapshot = json.loads(campaign.script_snapshot_json or "{}")
        if snapshot.get("content"):
            return _script_nodes(content=snapshot["content"])
    except (TypeError, json.JSONDecodeError):
        pass
    script = db.query(Script).filter(Script.id == campaign.script_id).first() if campaign.script_id else None
    return _script_nodes(script)


def _match_objection(db: Session, script_id: str | None, node_id: str | None, text: str) -> ObjectionEntry | None:
    if not script_id:
        return None
    lowered = text.lower()
    entries = db.query(ObjectionEntry).filter(ObjectionEntry.script_id == script_id).all()
    scored: list[tuple[int, ObjectionEntry]] = []
    for entry in entries:
        terms = json.loads(entry.trigger_terms_json or "[]")
        score = sum(1 for term in terms if term.lower() in lowered)
        if entry.node_id == node_id:
            score += 1
        if score:
            scored.append((score, entry))
    return max(scored, key=lambda item: item[0])[1] if scored else None


def _retrieve_knowledge(db: Session, campaign_id: str, query: str, limit: int = 4) -> list[dict]:
    """Return published campaign material before global material for prompt grounding."""
    terms = {term for term in re.findall(r"[a-z0-9]+", query.lower()) if len(term) > 2}
    entries = (
        db.query(KnowledgeEntry)
        .filter(KnowledgeEntry.status == "published")
        .filter((KnowledgeEntry.campaign_id == campaign_id) | (KnowledgeEntry.campaign_id.is_(None)))
        .all()
    )
    scored: list[tuple[int, int, KnowledgeEntry]] = []
    for entry in entries:
        haystack = f"{entry.title} {entry.category} {entry.content}".lower()
        score = sum(1 for term in terms if term in haystack)
        # Campaign-scoped content wins ties over global content.
        scope_rank = 1 if entry.campaign_id == campaign_id else 0
        if score or not terms:
            scored.append((score, scope_rank, entry))
    scored.sort(key=lambda item: (item[0], item[1]), reverse=True)
    return [
        {"id": entry.id, "title": entry.title, "category": entry.category, "content": entry.content,
         "scope": "campaign" if entry.campaign_id else "global", "relevance": score,
         "source_label": f"{('campaign' if entry.campaign_id else 'global')}:{entry.title}"}
        for score, _, entry in scored[:limit]
    ]


def _ensure_knowledge_campaign_editable(db: Session, campaign_id: str | None) -> None:
    """Keep campaign-scoped source material immutable once its history is closed."""
    if not campaign_id:
        return
    campaign = db.query(Campaign).filter(Campaign.id == campaign_id).first()
    if not campaign:
        raise HTTPException(status_code=404, detail="Campaign not found")
    if campaign.status in {"completed", "archived"}:
        raise HTTPException(status_code=409, detail="Knowledge for a completed or archived campaign is read-only")


def _turn_prompt(campaign: Campaign, current_node: dict | None, memory: list[dict], knowledge: list[dict], objection: ObjectionEntry | None) -> str:
    node = current_node or {}
    transcript = "\n".join(f"{item['speaker']}: {item['text']}" for item in memory[-8:])
    sources = "\n".join(f"[{item['source_label']}] {item['content']}" for item in knowledge)
    objection_rule = objection.approved_response if objection else "No approved objection response matched."
    return f"""You are EchoAI on a live sales call. Produce one concise, natural next reply only.
Campaign: {campaign.name}. Product: {campaign.product}. Audience: {campaign.audience}. Goal: {campaign.goal}.
Current script node: {node.get('id', 'none')} ({node.get('type', 'none')}). Node goal: {node.get('goal', '')}. Node instruction: {node.get('prompt', '')}.
Recent transcript:
{transcript or 'No prior turns.'}
Retrieved approved knowledge (campaign sources have priority):
{sources or 'No knowledge retrieved.'}
Approved objection guidance: {objection_rule}
Rules: stay truthful; do not invent pricing, policy, or product facts; use retrieved knowledge when relevant; if a human is requested, acknowledge the request and do not resist escalation; never use toxic or insulting language."""




@admin_router.post("", status_code=status.HTTP_201_CREATED)
def create_objection(script_id: str, payload: ObjectionCreate, db: Session = Depends(get_db), _user=Depends(require_admin)):
    script = db.query(Script).filter(Script.id == script_id).first()
    if not script:
        raise HTTPException(status_code=404, detail="Script not found")
    linked_campaign = db.query(Campaign).filter(
        Campaign.script_id == script_id,
        Campaign.status.in_(("active", "completed", "archived")),
    ).first()
    if linked_campaign:
        if linked_campaign.status == "active":
            raise HTTPException(status_code=409, detail="Pause or complete the active campaign before changing its objection guidance")
        raise HTTPException(status_code=409, detail="Objection guidance for a completed or archived campaign is read-only")
    node_ids = {node.get("id") for node in _script_nodes(script) if isinstance(node, dict)}
    if payload.node_id and payload.node_id not in node_ids:
        raise HTTPException(status_code=422, detail="Objection guidance must reference a node in this script")
    entry = ObjectionEntry(
        id=str(uuid4()), script_id=script_id, node_id=payload.node_id, category=payload.category,
        trigger_terms_json=json.dumps(payload.trigger_terms), approved_response=payload.approved_response,
    )
    db.add(entry)
    db.commit()
    return {"id": entry.id, "script_id": entry.script_id, **payload.model_dump()}


@admin_router.get("")
def list_objections(script_id: str, db: Session = Depends(get_db), _user=Depends(require_admin)):
    entries = db.query(ObjectionEntry).filter(ObjectionEntry.script_id == script_id).all()
    return [{"id": item.id, "script_id": item.script_id, "node_id": item.node_id, "category": item.category,
             "trigger_terms": json.loads(item.trigger_terms_json or "[]"), "approved_response": item.approved_response} for item in entries]


def _require_objection_editable(db: Session, script_id: str) -> Script:
    script = db.query(Script).filter(Script.id == script_id).first()
    if not script:
        raise HTTPException(status_code=404, detail="Script not found")
    campaign = db.query(Campaign).filter(
        Campaign.script_id == script_id,
        Campaign.status.in_(("active", "completed", "archived")),
    ).first()
    if campaign:
        message = "Pause or complete the active campaign before changing its objection guidance" if campaign.status == "active" else "Objection guidance for completed or archived campaigns is read-only"
        raise HTTPException(status_code=409, detail=message)
    return script


@admin_router.put("/{entry_id}")
def update_objection(script_id: str, entry_id: str, payload: ObjectionUpdate, db: Session = Depends(get_db), _user=Depends(require_admin)):
    script = _require_objection_editable(db, script_id)
    entry = db.query(ObjectionEntry).filter(ObjectionEntry.id == entry_id, ObjectionEntry.script_id == script_id).first()
    if not entry:
        raise HTTPException(status_code=404, detail="Objection guidance not found")
    if payload.node_id:
        node_ids = {node.get("id") for node in _script_nodes(script) if isinstance(node, dict)}
        if payload.node_id not in node_ids:
            raise HTTPException(status_code=422, detail="Objection guidance must reference a node in this script")
    for field, value in payload.model_dump(exclude_unset=True).items():
        setattr(entry, "trigger_terms_json" if field == "trigger_terms" else field, json.dumps(value) if field == "trigger_terms" else value)
    db.commit()
    db.refresh(entry)
    return {"id": entry.id, "script_id": entry.script_id, "node_id": entry.node_id, "category": entry.category,
            "trigger_terms": json.loads(entry.trigger_terms_json or "[]"), "approved_response": entry.approved_response}


@admin_router.delete("/{entry_id}", status_code=status.HTTP_204_NO_CONTENT)
def delete_objection(script_id: str, entry_id: str, db: Session = Depends(get_db), _user=Depends(require_admin)):
    _require_objection_editable(db, script_id)
    entry = db.query(ObjectionEntry).filter(ObjectionEntry.id == entry_id, ObjectionEntry.script_id == script_id).first()
    if not entry:
        raise HTTPException(status_code=404, detail="Objection guidance not found")
    db.delete(entry)
    db.commit()
    return None


@router.post("/calls", status_code=status.HTTP_201_CREATED)
def create_call(payload: CallCreate, db: Session = Depends(get_db), user: User = Depends(get_current_user)):
    if user.role not in {"admin", "agent"}:
        raise HTTPException(status_code=403, detail="Only agents can start calls")
    # A write before reading admission state serializes concurrent SQLite starts.
    # Production startup guarantees the settings row for databases with row locks.
    db.execute(update(SystemSetting).where(SystemSetting.id == SETTING_ID)
               .values(max_concurrent_calls=SystemSetting.max_concurrent_calls))
    campaign = db.query(Campaign).filter(Campaign.id == payload.campaign_id).with_for_update().first()
    if not campaign or campaign.status != "active":
        raise HTTPException(status_code=409, detail="An active campaign is required to start a call")
    setting = db.query(SystemSetting).filter(SystemSetting.id == SETTING_ID).first()
    max_concurrent_calls = setting.max_concurrent_calls if setting else 100
    active_call_count = db.query(Call).filter(Call.status == "active").count()
    if active_call_count >= max_concurrent_calls:
        raise HTTPException(status_code=409, detail="The configured concurrent call limit has been reached")
    if user.role == "agent" and not payload.lead_id:
        raise HTTPException(status_code=422, detail="Agents must select an assigned lead before starting a call")
    lead = None
    if payload.lead_id:
        lead = db.query(Lead).filter(Lead.id == payload.lead_id).first()
        if not lead or lead.campaign_id != campaign.id:
            raise HTTPException(status_code=404, detail="Lead not found for this campaign")
        if user.role == "agent" and lead.assigned_agent_id != user.id:
            raise HTTPException(status_code=403, detail="You can only call leads assigned to you")
        if contact_is_suppressed(db, lead):
            raise HTTPException(status_code=409, detail="The lead or contact has opted out of further calls")
        existing_call = db.query(Call).filter(Call.lead_id == lead.id, Call.status == "active").first()
        if existing_call:
            raise HTTPException(status_code=409, detail=f"This lead already has an active call ({existing_call.id}). Complete or disconnect that call before starting another.")
    nodes = _campaign_script_nodes(db, campaign)
    call = Call(
        id=str(uuid4()), campaign_id=campaign.id, lead_id=payload.lead_id,
        agent_id=user.id if user.role == "agent" else (lead.assigned_agent_id if lead else None),
    )
    state = CallState(call_id=call.id, current_node_id=nodes[0].get("id") if nodes else None)
    db.add_all([call, state])
    db.commit()
    logger.info("event=call_created call_id=%s campaign_id=%s agent_id=%s initial_node_id=%s", call.id, call.campaign_id, call.agent_id, state.current_node_id)
    return {"id": call.id, "campaign_id": call.campaign_id, "current_node_id": state.current_node_id, "status": call.status}


@router.post("/calls/{call_id}/recover-orphan")
def recover_orphaned_call(call_id: str, db: Session = Depends(get_db), user: User = Depends(get_current_user)):
    """Terminalize only a call already proven ended at the voice-session boundary."""
    call = db.query(Call).filter(Call.id == call_id).first()
    if not call:
        raise HTTPException(status_code=404, detail="Call not found")
    _require_call_write_access(call, user)
    if call.status != "active":
        return {"id": call.id, "status": call.status, "recovered": False}
    session = db.query(VoiceSession).filter(VoiceSession.call_id == call.id).first()
    no_session_stale = (
        session is None
        and call.started_at <= utcnow() - timedelta(minutes=15)
        and not db.query(CallTurn).filter(CallTurn.call_id == call.id).first()
    )
    worker_missing = False
    if session and session.status == "active" and settings.voice_worker_url:
        try:
            response = httpx.get(
                f"{settings.voice_worker_url}/api/internal/sessions/{call.id}/live",
                headers={"X-EchoAI-Voice-Secret": settings.voice_worker_secret}, timeout=4,
            )
            worker_missing = response.status_code == 404
        except httpx.HTTPError:
            worker_missing = False
    if not no_session_stale and not worker_missing and (not session or session.status not in {"ended", "worker_failed"}):
        raise HTTPException(status_code=409, detail="The call may still be live and cannot be recovered automatically")
    changed = disconnect_call(db, call, user.id)
    if not changed:
        db.refresh(call)
        return {"id": call.id, "status": call.status, "recovered": False}
    if session:
        session.status = "ended"
        session.ended_at = call.completed_at
    db.commit()
    aggregate_call_experience(db, call)
    aggregate_call_sales_intelligence(db, call)
    return {"id": call.id, "status": call.status, "recovered": True}


@router.post("/calls/{call_id}/turns", response_model=TurnResponse)
def ingest_turn(call_id: str, payload: TurnCreate, db: Session = Depends(get_db), user: User = Depends(get_current_user)):
    call = db.query(Call).filter(Call.id == call_id).first()
    if not call or call.status != "active" or call.campaign_id != payload.campaign_id:
        raise HTTPException(status_code=404, detail="Active call not found")
    _require_call_write_access(call, user)
    state = db.query(CallState).filter(CallState.call_id == call_id).first()
    if state and state.takeover_actor_id:
        raise HTTPException(status_code=409, detail="Supervisor owns this live call")
    if state and state.is_held:
        raise HTTPException(status_code=409, detail="Call is on hold and cannot accept conversation turns")
    campaign = db.query(Campaign).filter(Campaign.id == call.campaign_id).first()
    if not campaign or campaign.status not in {"active", "paused"}:
        raise HTTPException(status_code=409, detail="This campaign no longer accepts call turns")
    if db.query(CallTurn).filter(CallTurn.call_id == call_id, CallTurn.sequence == payload.sequence).first():
        raise HTTPException(status_code=409, detail="A turn with this sequence has already been recorded")
    previous_turn = db.query(CallTurn).filter(CallTurn.call_id == call_id).order_by(CallTurn.sequence.desc()).first()
    if previous_turn and payload.sequence != previous_turn.sequence + 1:
        raise HTTPException(status_code=409, detail="Turn sequence must continue from the latest recorded turn")
    if not previous_turn and payload.sequence not in {0, 1}:
        raise HTTPException(status_code=422, detail="The first turn sequence must be 0 or 1")
    nodes = script_nodes(campaign, db) if campaign else []
    turn = CallTurn(id=str(uuid4()), call_id=call_id, sequence=payload.sequence, speaker=payload.speaker,
                    transcript=payload.transcript, occurred_at=payload.occurred_at or utcnow())
    db.add(turn)
    cognitive = None
    sales = None
    if payload.speaker == "customer" and payload.is_final:
        try:
            insight, _duplicate = persist_turn_intelligence(db, call, turn, commit=False)
            cognitive = as_payload(insight)
        except Exception:
            logger.warning("event=cognitive_inference_failed call_id=%s turn_id=%s", call.id, turn.id)
        try:
            sales_insight, _sales_duplicate = persist_turn_sales_intelligence(db, call, turn, insight if cognitive else None, commit=False)
            sales = sales_as_payload(sales_insight)
        except Exception:
            logger.warning("event=sales_inference_failed call_id=%s turn_id=%s", call.id, turn.id)
    memory = json.loads(state.recent_memory_json or "[]")
    memory.append({"speaker": payload.speaker, "text": payload.transcript})
    state.recent_memory_json = json.dumps(memory[-8:])
    if payload.speaker == "customer":
        # A customer turn is not itself a stage completion.  The shared
        # evaluator advances only when conservative evidence satisfies the
        # current frozen-script goal and uses declared graph edges.
        transition_customer_stage(db, call, payload.transcript)
    objection = _match_objection(db, campaign.script_id if campaign else None, state.current_node_id, payload.transcript)
    if payload.speaker == "customer" and payload.is_final and (
        objection or (sales and sales.get("objection_type") not in {None, "none"})
    ):
        state.unresolved_objections += 1
    alert = create_escalation_if_needed(
        db, call, text=payload.transcript, actor_id=user.id, cognitive=cognitive,
        sales=sales, unresolved_objections=state.unresolved_objections,
    ) if payload.speaker == "customer" and payload.is_final else None
    db.commit()
    current_node = next((node for node in nodes if node.get("id") == state.current_node_id), None)
    next_node_ids = current_node.get("next_node_ids") if current_node else None
    next_id = (next_node_ids or [None])[0]
    fallback_reply = objection.approved_response if objection else (current_node.get("prompt") if current_node else None)
    knowledge = _retrieve_knowledge(db, call.campaign_id, payload.transcript)
    return TurnResponse(call_id=call_id, next_sequence=payload.sequence + 1, current_node_id=state.current_node_id, next_node_id=next_id,
                        approved_objection_response=objection.approved_response if objection else None,
                        suggested_reply=fallback_reply,
                        escalation={"id": alert.id, "reason": alert.reason, "severity": alert.severity} if alert else None,
                        retrieval_context=knowledge, cognitive=cognitive,
                        llm_prompt=_turn_prompt(campaign, current_node, memory, knowledge, objection) + (
                            f"\n\nCOGNITIVE TONE GUIDANCE: {cognitive['response_guidance']}" if cognitive else ""
                        ) + (f"\n\nSALES STRATEGY: {sales['recommended_strategy']}" if sales else ""))


@router.post("/calls/{call_id}/controls")
def update_call_control(call_id: str, payload: CallControl, db: Session = Depends(get_db), user: User = Depends(get_current_user)):
    """Persist call-control state for the browser bridge and future 3A stream."""
    call = db.query(Call).filter(Call.id == call_id, Call.status == "active").first()
    if not call:
        raise HTTPException(status_code=404, detail="Active call not found")
    _require_call_write_access(call, user)
    state = db.query(CallState).filter(CallState.call_id == call_id).first()
    if not state:
        raise HTTPException(status_code=404, detail="Call state not found")
    if state.takeover_actor_id:
        raise HTTPException(status_code=409, detail="Supervisor owns this live call")
    if payload.action == "mute":
        state.is_muted = True
    elif payload.action == "unmute":
        state.is_muted = False
    elif payload.action == "hold":
        state.is_held = True
    else:
        state.is_held = False
    live_session = db.query(VoiceSession).filter(VoiceSession.call_id == call_id, VoiceSession.status == "active").first()
    if settings.voice_worker_url and live_session:
        try:
            response = httpx.post(
                f"{settings.voice_worker_url}/api/internal/sessions/{call_id}/control",
                json={"action": payload.action}, headers={"X-EchoAI-Voice-Secret": settings.voice_worker_secret}, timeout=5,
            )
            response.raise_for_status()
        except httpx.HTTPError as error:
            db.rollback()
            raise HTTPException(status_code=503, detail="Voice worker could not apply the live call control") from error
    db.commit()
    return {"call_id": call_id, "is_muted": state.is_muted, "is_held": state.is_held}


@router.get("/calls/{call_id}/supervisor-messages")
def list_supervisor_messages(call_id: str, db: Session = Depends(get_db), user: User = Depends(get_current_user)):
    call = db.query(Call).filter(Call.id == call_id).first()
    if not call:
        raise HTTPException(status_code=404, detail="Call not found")
    if user.role != "agent" or call.agent_id != user.id:
        raise HTTPException(status_code=403, detail="Private guidance is available only to the assigned agent")
    return [{"id": item.id, "supervisor_id": item.supervisor_id, "message": item.message, "created_at": item.created_at}
            for item in db.query(SupervisorMessage).filter(SupervisorMessage.call_id == call_id).order_by(SupervisorMessage.created_at).all()]


@router.post("/calls/{call_id}/supervisor-messages", status_code=status.HTTP_201_CREATED)
def create_supervisor_message(call_id: str, payload: SupervisorWhisperCreate, db: Session = Depends(get_db), user: User = Depends(get_current_user)):
    if user.role not in {"admin", "supervisor"}:
        raise HTTPException(status_code=403, detail="Supervisor access required")
    call = db.query(Call).filter(Call.id == call_id, Call.status == "active").first()
    if not call:
        raise HTTPException(status_code=404, detail="Active call not found")
    whisper = SupervisorMessage(id=str(uuid4()), call_id=call_id, supervisor_id=user.id, message=payload.message)
    db.add(whisper)
    db.commit()
    return {"id": whisper.id, "supervisor_id": whisper.supervisor_id, "message": whisper.message, "created_at": whisper.created_at}


@router.post("/calls/{call_id}/escalate")
def request_manual_escalation(
    call_id: str,
    payload: EscalationAction,
    db: Session = Depends(get_db),
    user: User = Depends(get_current_user),
):
    """Allow the assigned agent to request a supervisor without waiting for a rule trigger."""
    call = db.query(Call).filter(Call.id == call_id).first()
    if not call or call.status != "active":
        raise HTTPException(status_code=404, detail="Active call not found")
    _require_call_write_access(call, user)
    reason = payload.note.strip() or "Agent requested supervisor assistance"
    alert = (
        db.query(EscalationAlert)
        .filter(EscalationAlert.call_id == call_id, EscalationAlert.status != "resolved")
        .first()
    )
    if not alert:
        alert = EscalationAlert(
            id=str(uuid4()), call_id=call_id, campaign_id=call.campaign_id,
            reason=reason, severity="high",
        )
        db.add(alert)
    db.add(EscalationEvent(
        id=str(uuid4()), alert_id=alert.id, actor_id=user.id,
        action="manual_request", note=reason,
    ))
    db.commit()
    db.refresh(alert)
    return {"id": alert.id, "reason": alert.reason, "severity": alert.severity, "status": alert.status,
            "takeover_requested": alert.takeover_requested}


@router.get("/calls/{call_id}/analysis-prompt", response_model=CallAnalysisPrompt)
def get_analysis_prompt(call_id: str, db: Session = Depends(get_db), user: User = Depends(get_current_user)):
    call = db.query(Call).filter(Call.id == call_id).first()
    if not call:
        raise HTTPException(status_code=404, detail="Call not found")
    _require_call_read_access(call, user)
    turns = db.query(CallTurn).filter(CallTurn.call_id == call_id).order_by(CallTurn.sequence).all()
    transcript = [{"speaker": turn.speaker, "transcript": turn.transcript} for turn in turns]
    return CallAnalysisPrompt(call_id=call_id, transcript=transcript, prompt=_analysis_prompt(call_id, transcript))


@router.post("/calls/{call_id}/complete")
def complete_call(call_id: str, payload: CallComplete, db: Session = Depends(get_db), user: User = Depends(get_current_user)):
    call = db.query(Call).filter(Call.id == call_id).first()
    if not call:
        raise HTTPException(status_code=404, detail="Call not found")
    _require_call_finish_access(db, call, user)
    if call.status != "active":
        raise HTTPException(status_code=409, detail="Only active calls can be completed")
    call.status = "completed"
    call.completed_at = utcnow()
    call.outcome = payload.outcome
    call.summary = payload.summary
    call.analysis_json = json.dumps(payload.analysis or {})
    call.follow_up_recommendation = payload.follow_up_recommendation
    record_call_outputs(db, call, user.id)
    refresh_lead_score(db, call.lead_id, finished_call_id=call.id, actor_id=user.id)
    db.commit()
    aggregate_call_experience(db, call)
    aggregate_call_sales_intelligence(db, call)
    return {"id": call.id, "status": call.status, "outcome": call.outcome, "completed_at": call.completed_at}


@router.get("/calls/{call_id}")
def get_call(call_id: str, db: Session = Depends(get_db), user: User = Depends(get_current_user)):
    call = db.query(Call).filter(Call.id == call_id).first()
    if not call:
        raise HTTPException(status_code=404, detail="Call not found")
    _require_call_read_access(call, user)
    # A terminal call must never look silently unanalyzed. Do not invoke Groq
    # on a read (which could duplicate analysis); retain an explicit recovery
    # message until the authorized completion-analysis endpoint is retried.
    if call.status == "completed" and not call.summary:
        call.summary = "Call completed; post-call analysis was not recorded. Retry completion analysis if provider access is restored."
        db.commit()
    turns = db.query(CallTurn).filter(CallTurn.call_id == call_id).order_by(CallTurn.sequence).all()
    state = db.query(CallState).filter(CallState.call_id == call_id).first()
    campaign = db.query(Campaign).filter(Campaign.id == call.campaign_id).first()
    lead = db.query(Lead).filter(Lead.id == call.lead_id).first() if call.lead_id else None
    experience = db.get(CallExperience, call.id)
    intelligence = db.query(TurnIntelligence).filter(TurnIntelligence.call_id == call.id).order_by(TurnIntelligence.created_at).all()
    sales_summary = db.get(CallSalesSummary, call.id)
    sales_intelligence = db.query(TurnSalesIntelligence).filter(TurnSalesIntelligence.call_id == call.id).order_by(TurnSalesIntelligence.created_at).all()
    # Calls completed by an older worker/lifecycle path can legitimately have
    # persisted per-turn intelligence but no aggregate. Backfill from those
    # immutable rows on detail read; this is idempotent and never alters turns.
    if not experience and intelligence:
        experience = aggregate_call_experience(db, call)
    if not sales_summary and sales_intelligence:
        sales_summary = aggregate_call_sales_intelligence(db, call)
    return {"id": call.id, "campaign_id": call.campaign_id, "campaign_name": campaign.name if campaign else "Unknown campaign",
            "lead_id": call.lead_id, "lead_name": lead.name if lead else "Unknown lead", "agent_id": call.agent_id, "status": call.status,
            "outcome": call.outcome, "summary": call.summary, "analysis": json.loads(call.analysis_json or "{}"),
            "follow_up_recommendation": call.follow_up_recommendation, "started_at": call.started_at,
            "completed_at": call.completed_at,
            "current_node_id": state.current_node_id if state else None,
            "completed_node_ids": json.loads(state.completed_node_ids_json or "[]") if state else [],
            "is_muted": state.is_muted if state else False,
            "is_held": state.is_held if state else False,
            "takeover_actor_id": state.takeover_actor_id if state else None,
            "takeover_active": bool(state and state.takeover_actor_id),
            "takeover_pending": bool(state and state.takeover_pending_until and state.takeover_pending_until > utcnow()),
            "turns": [{"sequence": item.sequence, "speaker": item.speaker, "transcript": item.transcript,
                       "occurred_at": item.occurred_at} for item in turns],
            "cognitive": {
                "customer_experience": experience.customer_experience,
                "start_sentiment": experience.start_sentiment, "end_sentiment": experience.end_sentiment,
                "overall_sentiment": experience.overall_sentiment, "primary_intent": experience.primary_intent,
                "dominant_emotion": experience.dominant_emotion, "customer_turn_count": experience.customer_turn_count,
            } if experience else None,
            "intelligence_timeline": [as_payload(item) for item in intelligence],
            "sales": {"objection_count": sales_summary.objection_count,
                      "primary_objection": sales_summary.primary_objection,
                      "buying_signal_count": sales_summary.buying_signal_count,
                      "highest_buying_signal": sales_summary.highest_buying_signal,
                      "commitment_confirmed": sales_summary.commitment_confirmed} if sales_summary else None,
            "sales_timeline": [sales_as_payload(item) for item in sales_intelligence]}


@router.get("/calls")
def list_calls(status_filter: str | None = None, campaign_id: str | None = None, db: Session = Depends(get_db),
               user: User = Depends(get_current_user), start: date | None = None, end: date | None = None):
    query = db.query(Call)
    if user.role == "agent":
        query = query.filter(Call.agent_id == user.id)
    elif user.role not in {"admin", "supervisor"}:
        raise HTTPException(status_code=403, detail="Call access is not available for this role")
    if status_filter:
        query = query.filter(Call.status.in_(TERMINAL) if status_filter == "terminal" else Call.status == status_filter)
    if start and end and start > end:
        raise HTTPException(422, "Start date must be on or before end date")
    if start:
        query = query.filter(Call.started_at >= datetime.combine(start, datetime.min.time()))
    if end and end < date.max:
        query = query.filter(Call.started_at < datetime.combine(end + timedelta(days=1), datetime.min.time()))
    if campaign_id:
        query = query.filter(Call.campaign_id == campaign_id)
    calls = query.order_by(Call.completed_at.desc(), Call.started_at.desc()).all()
    campaign_ids = {call.campaign_id for call in calls}
    lead_ids = {call.lead_id for call in calls if call.lead_id}
    campaigns = db.query(Campaign).filter(Campaign.id.in_(campaign_ids)).all() if campaign_ids else []
    leads = db.query(Lead).filter(Lead.id.in_(lead_ids)).all() if lead_ids else []
    agent_ids = {call.agent_id for call in calls if call.agent_id}
    agents = db.query(User).filter(User.id.in_(agent_ids)).all() if agent_ids else []
    campaign_names = {campaign.id: campaign.name for campaign in campaigns}
    lead_names = {lead.id: lead.name for lead in leads}
    agent_names = {agent.id: agent.name for agent in agents}
    call_ids = {call.id for call in calls}
    states = db.query(CallState).filter(CallState.call_id.in_(call_ids)).all() if call_ids else []
    turns = db.query(CallTurn).filter(CallTurn.call_id.in_(call_ids)).order_by(CallTurn.sequence.desc()).all() if call_ids else []
    alerts = db.query(EscalationAlert).filter(EscalationAlert.call_id.in_(call_ids), EscalationAlert.status != "resolved").all() if call_ids else []
    state_map = {state.call_id: state for state in states}
    latest_turn_map: dict[str, CallTurn] = {}
    for turn in turns:
        latest_turn_map.setdefault(turn.call_id, turn)
    alert_map = {alert.call_id: alert for alert in alerts}
    experiences = db.query(CallExperience).filter(CallExperience.call_id.in_(call_ids)).all() if call_ids else []
    experience_map = {item.call_id: item for item in experiences}
    sales_summaries = db.query(CallSalesSummary).filter(CallSalesSummary.call_id.in_(call_ids)).all() if call_ids else []
    sales_map = {item.call_id: item for item in sales_summaries}
    intelligence_rows = db.query(TurnIntelligence).filter(TurnIntelligence.call_id.in_(call_ids)).order_by(TurnIntelligence.created_at.desc()).all() if call_ids else []
    latest_intelligence: dict[str, TurnIntelligence] = {}
    for item in intelligence_rows:
        latest_intelligence.setdefault(item.call_id, item)
    return [
        {"id": call.id, "campaign_id": call.campaign_id, "campaign_name": campaign_names.get(call.campaign_id, "Unknown campaign"),
         "lead_id": call.lead_id, "lead_name": lead_names.get(call.lead_id, "Unknown lead"), "agent_id": call.agent_id, "agent_name": agent_names.get(call.agent_id, "Unassigned"), "status": call.status,
         "outcome": call.outcome, "summary": call.summary, "analysis": json.loads(call.analysis_json or "{}"),
         "follow_up_recommendation": call.follow_up_recommendation, "started_at": call.started_at, "completed_at": call.completed_at,
         "cognitive": {"customer_experience": experience_map[call.id].customer_experience,
                       "overall_sentiment": experience_map[call.id].overall_sentiment,
                       "primary_intent": experience_map[call.id].primary_intent,
                       "dominant_emotion": experience_map[call.id].dominant_emotion} if call.id in experience_map else None,
         "sales": {"objection_count": sales_map[call.id].objection_count,
                   "primary_objection": sales_map[call.id].primary_objection,
                   "buying_signal_count": sales_map[call.id].buying_signal_count,
                   "highest_buying_signal": sales_map[call.id].highest_buying_signal,
                   "commitment_confirmed": sales_map[call.id].commitment_confirmed} if call.id in sales_map else None,
         "current_node_id": state_map.get(call.id).current_node_id if call.id in state_map else None,
         "sentiment": latest_intelligence[call.id].sentiment if call.id in latest_intelligence else "unknown",
         "sentiment_score": latest_intelligence[call.id].sentiment_score if call.id in latest_intelligence else None,
         "is_muted": state_map.get(call.id).is_muted if call.id in state_map else False,
         "is_held": state_map.get(call.id).is_held if call.id in state_map else False,
         "latest_turn": {"speaker": latest_turn_map[call.id].speaker, "transcript": latest_turn_map[call.id].transcript,
                         "occurred_at": latest_turn_map[call.id].occurred_at} if call.id in latest_turn_map else None,
         "escalation": {"id": alert_map[call.id].id, "reason": alert_map[call.id].reason, "severity": alert_map[call.id].severity,
                        "status": alert_map[call.id].status, "takeover_requested": alert_map[call.id].takeover_requested} if call.id in alert_map else None}
        for call in calls
    ]


@router.get("/analytics/overview")
def analytics_overview(start: date | None = None, end: date | None = None,
                       campaign_id: str | None = None, db: Session = Depends(get_db),
                       user: User = Depends(get_current_user)):
    if user.role not in {"admin", "supervisor"}:
        raise HTTPException(status_code=403, detail="Supervisor or administrator access required")
    end = end or utcnow().date()
    start = start or end - timedelta(days=min(29, end.toordinal() - 1))
    if end == date.max or not 0 <= (end - start).days < 366:
        raise HTTPException(status_code=422, detail="Select an ordered date range of at most 366 days")
    if campaign_id and not db.get(Campaign, campaign_id):
        raise HTTPException(status_code=404, detail="Campaign not found")
    return summarize_calls(db, start, end, campaign_id)


@router.get("/admin/analytics/campaigns")
def campaign_analytics(db: Session = Depends(get_db), _user=Depends(require_admin)):
    """Track B output contract for Module 7 dashboards, including archived campaigns."""
    campaigns = db.query(Campaign).order_by(Campaign.created_at.desc()).all()
    calls = db.query(Call).all()
    metrics = []
    for campaign in campaigns:
        campaign_calls = [call for call in calls if call.campaign_id == campaign.id]
        completed = [call for call in campaign_calls if call.status == "completed"]
        analyses = [json.loads(call.analysis_json or "{}") for call in completed]
        converted = sum(1 for call in completed if (call.outcome or "").lower() in {"converted", "conversion", "won"})
        positive = sum(1 for analysis in analyses if analysis.get("overall_sentiment") == "positive")
        negative = sum(1 for analysis in analyses if analysis.get("overall_sentiment") == "negative")
        escalations = db.query(EscalationAlert).filter(EscalationAlert.campaign_id == campaign.id).count()
        metrics.append({
            "campaign_id": campaign.id, "name": campaign.name, "status": campaign.status,
            "total_calls": len(campaign_calls), "completed_calls": len(completed), "active_calls": sum(1 for call in campaign_calls if call.status == "active"),
            "conversion_rate": round((converted / len(completed)) * 100, 1) if completed else 0,
            "positive_sentiment_rate": round((positive / len(analyses)) * 100, 1) if analyses else 0,
            "negative_sentiment_rate": round((negative / len(analyses)) * 100, 1) if analyses else 0,
            "escalation_count": escalations,
        })
    return metrics


@router.get("/supervisor/campaigns")
def supervisor_campaign_monitor(db: Session = Depends(get_db), user=Depends(get_current_user)):
    """Supervisor-safe campaign monitor derived from persisted calls and alerts."""
    if user.role not in {"admin", "supervisor"}:
        raise HTTPException(status_code=403, detail="Supervisor access required")
    campaigns = db.query(Campaign).order_by(Campaign.updated_at.desc()).all()
    calls = db.query(Call).all()
    alerts = db.query(EscalationAlert).filter(EscalationAlert.status != "resolved").all()
    rows = []
    for campaign in campaigns:
        campaign_calls = [call for call in calls if call.campaign_id == campaign.id]
        active_calls = [call for call in campaign_calls if call.status == "active"]
        campaign_alerts = [alert for alert in alerts if alert.campaign_id == campaign.id]
        critical_alerts = sum(1 for alert in campaign_alerts if alert.severity == "critical")
        high_alerts = sum(1 for alert in campaign_alerts if alert.severity == "high")
        risk_score = min(100, (critical_alerts * 55) + (high_alerts * 30) + (max(0, len(campaign_alerts) - critical_alerts - high_alerts) * 12))
        rows.append({
            "campaign_id": campaign.id, "name": campaign.name, "status": campaign.status,
            "total_calls": len(campaign_calls), "active_calls": len(active_calls),
            "unresolved_alerts": len(campaign_alerts), "critical_alerts": critical_alerts,
            "risk_score": risk_score, "updated_at": campaign.updated_at,
        })
    return rows


@router.get("/supervisor/performance")
def supervisor_performance(db: Session = Depends(get_db), user=Depends(get_current_user)):
    """Campaign-level performance available to supervisors without admin CRUD access."""
    if user.role not in {"admin", "supervisor"}:
        raise HTTPException(status_code=403, detail="Supervisor access required")
    campaigns = db.query(Campaign).order_by(Campaign.created_at.desc()).all()
    calls = db.query(Call).all()
    rows = []
    for campaign in campaigns:
        campaign_calls = [call for call in calls if call.campaign_id == campaign.id]
        completed = [call for call in campaign_calls if call.status == "completed"]
        analyses = [json.loads(call.analysis_json or "{}") for call in completed]
        converted = sum(1 for call in completed if (call.outcome or "").lower() in {"converted", "conversion", "won"})
        positive = sum(1 for analysis in analyses if analysis.get("overall_sentiment") == "positive")
        rows.append({
            "campaign_id": campaign.id, "name": campaign.name, "status": campaign.status,
            "total_calls": len(campaign_calls), "completed_calls": len(completed),
            "conversion_rate": round((converted / len(completed)) * 100, 1) if completed else 0,
            "positive_sentiment_rate": round((positive / len(analyses)) * 100, 1) if analyses else 0,
            "escalation_count": db.query(EscalationAlert).filter(EscalationAlert.campaign_id == campaign.id).count(),
        })
    return rows


def _require_score_access(db: Session, lead_id: str, user: User) -> None:
    lead = db.get(Lead, lead_id)
    if not lead:
        raise HTTPException(status_code=404, detail="Lead not found")
    if user.role not in {"admin", "supervisor"} and (user.role != "agent" or lead.assigned_agent_id != user.id):
        raise HTTPException(status_code=403, detail="You do not have access to this lead score")


@router.get("/leads/{lead_id}/score", response_model=LeadScoreDetail)
def get_lead_score(lead_id: str, db: Session = Depends(get_db), user: User = Depends(get_current_user)):
    _require_score_access(db, lead_id, user)
    return score_detail(db, lead_id)


@router.post("/leads/{lead_id}/score/recalculate", response_model=LeadScoreDetail)
def recalculate_lead_score(lead_id: str, db: Session = Depends(get_db), user: User = Depends(get_current_user)):
    _require_score_access(db, lead_id, user)
    if refresh_lead_score(db, lead_id, actor_id=user.id, source="requested") is None:
        raise HTTPException(status_code=409, detail="No finished call with scoring evidence is available")
    db.commit()
    return score_detail(db, lead_id)


@router.get("/admin/leads")
def list_admin_leads(db: Session = Depends(get_db), _user=Depends(require_admin)):
    """Track B output contract for Module 8 CRM screens."""
    leads = db.query(Lead).order_by(Lead.created_at.desc()).all()
    scored = scored_lead_ids(db, [lead.id for lead in leads])
    campaigns = {campaign.id: campaign.name for campaign in db.query(Campaign).all()}
    latest_calls: dict[str, Call] = {}
    for call in db.query(Call).filter(Call.lead_id.is_not(None)).order_by(Call.completed_at.desc(), Call.started_at.desc()).all():
        if call.lead_id:
            latest_calls.setdefault(call.lead_id, call)
    return [
        {"id": lead.id, "name": lead.name, "contact": lead.contact, "score": lead.score if lead.id in scored else None, "status": lead.status, "assigned_agent_id": lead.assigned_agent_id,
         "campaign_id": lead.campaign_id, "campaign_name": campaigns.get(lead.campaign_id, "Unknown campaign"), "summary": lead.summary,
         "latest_call": {"id": call.id, "outcome": call.outcome, "summary": call.summary,
                         "analysis": json.loads(call.analysis_json or "{}"), "follow_up_recommendation": call.follow_up_recommendation,
                         "completed_at": call.completed_at} if (call := latest_calls.get(lead.id)) else None}
        for lead in leads
    ]


@router.post("/admin/leads", status_code=status.HTTP_201_CREATED)
def create_admin_lead(payload: LeadCreate, db: Session = Depends(get_db), _user=Depends(require_admin)):
    if payload.status not in TRANSITIONS:
        raise HTTPException(422, "Unknown lead status")
    campaign = db.query(Campaign).filter(Campaign.id == payload.campaign_id).first()
    if not campaign:
        raise HTTPException(status_code=404, detail="Campaign not found")
    if campaign.status in {"completed", "archived"}:
        raise HTTPException(status_code=409, detail="Completed and archived campaign leads are read-only history")
    if payload.assigned_agent_id:
        assignee = db.query(User).filter(User.id == payload.assigned_agent_id).first()
        if not assignee or assignee.role != "agent" or assignee.status != "active":
            raise HTTPException(status_code=422, detail="Assigned user must be an active agent")
    lead = Lead(id=str(uuid4()), **payload.model_dump())
    db.add(lead)
    record_event(db, lead, _user.id, "created", None, payload.status)
    if payload.assigned_agent_id:
        record_event(db, lead, _user.id, "assignment", None, payload.assigned_agent_id)
    db.commit()
    db.refresh(lead)
    return lead


@router.put("/admin/leads/{lead_id}")
def update_admin_lead(lead_id: str, payload: LeadUpdate, db: Session = Depends(get_db), _user=Depends(require_admin)):
    lead = db.query(Lead).filter(Lead.id == lead_id).with_for_update().first()
    if not lead:
        raise HTTPException(status_code=404, detail="Lead not found")
    campaign = db.query(Campaign).filter(Campaign.id == lead.campaign_id).first()
    if campaign and campaign.status in {"completed", "archived"}:
        raise HTTPException(status_code=409, detail="Completed and archived campaign leads are read-only history")
    if payload.assigned_agent_id:
        assignee = db.query(User).filter(User.id == payload.assigned_agent_id).first()
        if not assignee or assignee.role != "agent" or assignee.status != "active":
            raise HTTPException(status_code=422, detail="Assigned user must be an active agent")
    updates = payload.model_dump(exclude_unset=True)
    if "status" in updates:
        change_status(db, lead, updates.pop("status"), _user.id)
    if "assigned_agent_id" in updates:
        reassign_lead(db, lead, updates.pop("assigned_agent_id"), _user.id)
    for field, value in updates.items():
        if value is None:
            raise HTTPException(422, f"{field} cannot be null")
        setattr(lead, field, value)
    db.commit()
    db.refresh(lead)
    return lead


@router.get("/admin/reports/calls.csv")
def export_call_history_csv(db: Session = Depends(get_db), user: User = Depends(require_admin),
                            campaign_id: str | None = None, start: date | None = None, end: date | None = None):
    if start and end and start > end:
        raise HTTPException(422, "Start date must be on or before end date")
    query = db.query(Call, Campaign, Lead).outerjoin(Campaign, Campaign.id == Call.campaign_id).outerjoin(
        Lead, Lead.id == Call.lead_id,
    )
    if campaign_id:
        query = query.filter(Call.campaign_id == campaign_id)
    if start:
        query = query.filter(Call.started_at >= datetime.combine(start, datetime.min.time()))
    if end and end < date.max:
        query = query.filter(Call.started_at < datetime.combine(end + timedelta(days=1), datetime.min.time()))

    record_security_event(db, actor_id=user.id, user_email=user.email, event="Call history export",
                          context=f"Campaign {campaign_id or 'all'}, dates {start or 'any'} to {end or 'any'}.")
    db.commit()
    escalation_counts = dict(db.query(EscalationAlert.campaign_id, func.count(EscalationAlert.id))
                             .group_by(EscalationAlert.campaign_id).all())
    fields = [
        "campaign_id", "campaign_name", "campaign_status", "lead_id", "lead_name", "lead_contact",
        "call_id", "call_status", "started_at", "completed_at", "outcome", "summary",
        "start_sentiment", "end_sentiment", "overall_sentiment", "intent", "toxic_language_findings",
        "objections", "extracted_lead_details", "follow_up_recommendation", "campaign_escalation_count",
    ]

    def stream():
        buffer = StringIO()
        writer = csv.DictWriter(buffer, fieldnames=fields)
        writer.writeheader()
        yield buffer.getvalue()
        for call, campaign, lead in query.order_by(Call.started_at.desc()).yield_per(200):
            analysis = read_analysis(call)
            row = {
                "campaign_id": call.campaign_id,
                "campaign_name": campaign.name if campaign else "Unknown campaign",
                "campaign_status": campaign.status if campaign else "unknown",
                "lead_id": call.lead_id or "",
                "lead_name": lead.name if lead else "",
                "lead_contact": lead.contact if lead else "",
                "call_id": call.id,
                "call_status": call.status,
                "started_at": call.started_at.isoformat() if call.started_at else "",
                "completed_at": call.completed_at.isoformat() if call.completed_at else "",
                "outcome": call.outcome or "",
                "summary": call.summary or "",
                "start_sentiment": analysis.get("start_sentiment", ""),
                "end_sentiment": analysis.get("end_sentiment", ""),
                "overall_sentiment": analysis.get("overall_sentiment", ""),
                "intent": analysis.get("intent", ""),
                "toxic_language_findings": json.dumps(analysis.get("toxic_language", analysis.get("toxic_language_findings", []))),
                "objections": json.dumps(analysis.get("objections", [])),
                "extracted_lead_details": json.dumps(analysis.get("extracted_lead_details", {})),
                "follow_up_recommendation": call.follow_up_recommendation or "",
                "campaign_escalation_count": escalation_counts.get(call.campaign_id, 0),
            }
            buffer.seek(0)
            buffer.truncate()
            writer.writerow({key: _safe_csv_value(value) for key, value in row.items()})
            yield buffer.getvalue()

    filename = f"echoai-call-history-{utcnow().date().isoformat()}.csv"
    return StreamingResponse(stream(), media_type="text/csv", headers={
        "Content-Disposition": f'attachment; filename="{filename}"', "Cache-Control": "no-store",
    })


def _safe_csv_value(value):
    if isinstance(value, str) and (value.lstrip().startswith(("=", "+", "-", "@")) or value.startswith(("\t", "\r", "\n"))):
        return "'" + value
    return value


@router.get("/supervisor/alerts")
def list_alerts(db: Session = Depends(get_db), user=Depends(get_current_user)):
    if user.role not in {"admin", "supervisor"}:
        raise HTTPException(status_code=403, detail="Supervisor access required")
    alerts = db.query(EscalationAlert).order_by(EscalationAlert.created_at.desc()).all()
    return [
        {
            "id": alert.id, "call_id": alert.call_id, "campaign_id": alert.campaign_id,
            "reason": alert.reason, "severity": alert.severity, "status": alert.status,
            "takeover_requested": alert.takeover_requested, "acknowledged_at": alert.acknowledged_at,
            "resolved_at": alert.resolved_at, "resolution_note": alert.resolution_note,
            "created_at": alert.created_at,
            "events": [
                {"id": event.id, "actor_id": event.actor_id, "action": event.action, "note": event.note, "created_at": event.created_at}
                for event in db.query(EscalationEvent).filter(EscalationEvent.alert_id == alert.id).order_by(EscalationEvent.created_at.desc()).all()
            ],
        }
        for alert in alerts
    ]


@router.post("/supervisor/alerts/{alert_id}/{action}")
def update_alert(alert_id: str, action: str, payload: EscalationAction, db: Session = Depends(get_db), user=Depends(get_current_user)):
    if user.role not in {"admin", "supervisor"} or action not in {"acknowledge", "resolve", "takeover"}:
        raise HTTPException(status_code=403, detail="Supervisor action required")
    alert = db.query(EscalationAlert).filter(EscalationAlert.id == alert_id).first()
    if not alert:
        raise HTTPException(status_code=404, detail="Alert not found")
    if action == "takeover":
        if alert.status == "resolved":
            raise HTTPException(409, "Resolved alerts cannot be taken over")
        # SQLite ignores SELECT FOR UPDATE; acquire the write lock before checking the reservation.
        db.execute(update(CallState).where(CallState.call_id == alert.call_id)
                   .values(takeover_pending_until=CallState.takeover_pending_until, updated_at=CallState.updated_at))
        call_state = db.query(CallState).filter_by(call_id=alert.call_id).with_for_update().first()
        if not call_state or call_state.takeover_actor_id:
            raise HTTPException(409, "Call state is unavailable or ownership has already transferred")
        now = utcnow()
        if call_state.takeover_pending_until and call_state.takeover_pending_until > now:
            raise HTTPException(409, "A supervisor is already joining this call")
        call = db.query(Call).filter_by(id=alert.call_id, status="active").first()
        session = db.query(VoiceSession).filter_by(call_id=alert.call_id, status="active").first()
        if not call or not session:
            raise HTTPException(409, "Only an active LiveKit call can be taken over")
        alert.takeover_requested = True
        call_state.takeover_pending_actor_id = user.id
        call_state.takeover_pending_until = now + timedelta(seconds=90)
        call_state.takeover_participant_identity = f"echoai-supervisor-{user.id}-{uuid4().hex[:8]}"
    elif action == "acknowledge":
        if alert.status != "new":
            raise HTTPException(status_code=409, detail="Only new alerts can be acknowledged")
        alert.status = "acknowledged"
        alert.acknowledged_at = utcnow()
    else:
        if alert.status == "resolved":
            raise HTTPException(status_code=409, detail="Alert is already resolved")
        alert.status = "resolved"
        alert.resolved_at = utcnow()
        alert.resolution_note = payload.note
    db.add(EscalationEvent(id=str(uuid4()), alert_id=alert.id, actor_id=user.id, action=action, note=payload.note))
    db.commit()
    return {"id": alert.id, "status": alert.status, "takeover_requested": alert.takeover_requested,
            "acknowledged_at": alert.acknowledged_at, "resolved_at": alert.resolved_at, "resolution_note": alert.resolution_note}


@router.get("/knowledge")
def list_knowledge(campaign_id: str | None = None, db: Session = Depends(get_db), user: User = Depends(get_current_user)):
    query = db.query(KnowledgeEntry)
    if user.role == "agent":
        assigned_campaign_ids = db.query(Lead.campaign_id).filter(Lead.assigned_agent_id == user.id).distinct()
        if campaign_id:
            if not db.query(Lead).filter(Lead.assigned_agent_id == user.id, Lead.campaign_id == campaign_id).first():
                raise HTTPException(status_code=403, detail="You do not have access to this campaign knowledge")
            query = query.filter((KnowledgeEntry.campaign_id == campaign_id) | (KnowledgeEntry.campaign_id.is_(None)))
        else:
            query = query.filter((KnowledgeEntry.campaign_id.is_(None)) | (KnowledgeEntry.campaign_id.in_(assigned_campaign_ids)))
    elif campaign_id:
        query = query.filter((KnowledgeEntry.campaign_id == campaign_id) | (KnowledgeEntry.campaign_id.is_(None)))
    return query.order_by(KnowledgeEntry.updated_at.desc()).all()


@router.post("/knowledge", status_code=status.HTTP_201_CREATED)
def create_knowledge(payload: KnowledgeCreate, db: Session = Depends(get_db), _user=Depends(require_admin)):
    _ensure_knowledge_campaign_editable(db, payload.campaign_id)
    entry = KnowledgeEntry(id=str(uuid4()), **payload.model_dump())
    db.add(entry)
    db.commit()
    db.refresh(entry)
    return entry


@router.put("/knowledge/{entry_id}")
def update_knowledge(entry_id: str, payload: KnowledgeUpdate, db: Session = Depends(get_db), _user=Depends(require_admin)):
    entry = db.query(KnowledgeEntry).filter(KnowledgeEntry.id == entry_id).first()
    if not entry:
        raise HTTPException(status_code=404, detail="Knowledge entry not found")
    _ensure_knowledge_campaign_editable(db, entry.campaign_id)
    if "campaign_id" in payload.model_fields_set:
        _ensure_knowledge_campaign_editable(db, payload.campaign_id)
    for field, value in payload.model_dump(exclude_unset=True).items():
        setattr(entry, field, value)
    db.commit()
    db.refresh(entry)
    return entry


@router.delete("/knowledge/{entry_id}", status_code=status.HTTP_204_NO_CONTENT)
def delete_knowledge(entry_id: str, db: Session = Depends(get_db), _user=Depends(require_admin)):
    entry = db.query(KnowledgeEntry).filter(KnowledgeEntry.id == entry_id).first()
    if not entry:
        raise HTTPException(status_code=404, detail="Knowledge entry not found")
    _ensure_knowledge_campaign_editable(db, entry.campaign_id)
    db.delete(entry)
    db.commit()
    return None
