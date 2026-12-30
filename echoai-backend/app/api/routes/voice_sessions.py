"""Authenticated LiveKit session issuance for the Module 3A voice worker."""

from datetime import timedelta
import logging
import re
from uuid import uuid4

import httpx
import json
from fastapi import APIRouter, Depends, HTTPException, status
from fastapi import Header
from sqlalchemy import update
from sqlalchemy.orm import Session

from app.api.deps import get_current_user, get_db
from app.api.routes.operations import _require_call_finish_access, _require_call_read_access, _require_call_write_access
from app.core.config import settings
from app.core.time import utcnow
from app.models.operations import Call, CallState
from app.models.voice_turn_receipt import VoiceTurnReceipt
from app.services.live_call_flow import call_context, persist_ai_turn, persist_customer_turn
from app.models.campaign import Campaign
from app.models.persona import Persona
from app.models.user import User
from app.models.voice_session import VoiceSession
from app.services.cognitive_intelligence import aggregate_call_experience, as_payload, persist_turn_intelligence
from app.services.sales_intelligence import aggregate_call_sales_intelligence, as_payload as sales_as_payload, persist_turn_sales_intelligence
from app.services.escalation import create_escalation_if_needed, MISSING_REFERENCE_REASON
from app.services.post_call import disconnect_call
from app.services.knowledge import retrieve_knowledge
from app.schemas.voice_session import VoiceSessionCreate, VoiceSessionOut, VoiceSessionStatusOut, SupervisorTakeoverSessionOut

router = APIRouter(prefix="/voice/sessions")
logger = logging.getLogger(__name__)
WORKER_API_VERSION = "echoai-takeover-v2"


def check_worker_capabilities(timeout: float = 5) -> None:
    response = httpx.get(
        f"{settings.voice_worker_url}/api/internal/capabilities",
        headers={"X-EchoAI-Voice-Secret": settings.voice_worker_secret}, timeout=timeout,
    )
    response.raise_for_status()
    payload = response.json()
    if not isinstance(payload, dict) or payload.get("worker_api_version") != WORKER_API_VERSION:
        raise ValueError("voice worker version does not support staged supervisor handoff")


def _opening_instruction_from_frozen_nodes(nodes: list[dict]) -> str | None:
    """Use the frozen opening, but skip markdown headings from plain-text uploads."""
    opening = next((str(node.get("prompt", "")).strip() for node in nodes if isinstance(node, dict) and node.get("type") == "opening"), "")
    # Plain-text section parsing can make a document title the formal opening.
    # Only in that malformed-heading case select the first actual spoken
    # greeting already present in the same immutable snapshot.
    if opening and not opening.lstrip().startswith("#"):
        return opening
    for node in nodes:
        prompt = str(node.get("prompt", "")).strip() if isinstance(node, dict) else ""
        if re.match(r"^(?:hello|hi|good\s+(?:morning|afternoon|evening))\b", prompt, re.I):
            return prompt
    return opening or None


def _mark_worker_failure(call: Call, session: VoiceSession, db: Session) -> None:
    """Release a call only when the worker is confirmed not to have joined."""
    session.status = "worker_failed"
    session.ended_at = utcnow()
    disconnect_call(db, call)
    db.commit()
    aggregate_call_experience(db, call)
    aggregate_call_sales_intelligence(db, call)


def _require_worker_secret(value: str | None) -> None:
    if not settings.voice_worker_secret or value != settings.voice_worker_secret:
        raise HTTPException(status_code=401, detail="Invalid internal voice-service credential")


def _require_livekit_configuration() -> None:
    if not all((settings.livekit_url, settings.livekit_api_key, settings.livekit_api_secret)):
        raise HTTPException(status_code=503, detail="LiveKit is not configured for this environment")


def _issue_token(room_name: str, identity: str, display_name: str = "EchoAI Agent", *,
                 can_publish: bool = True, ttl_seconds: int = 900) -> str:
    try:
        from livekit import api
    except ModuleNotFoundError as error:
        raise HTTPException(status_code=503, detail="LiveKit API package is not installed") from error

    return (
        api.AccessToken(settings.livekit_api_key, settings.livekit_api_secret)
        .with_identity(identity)
        .with_name(display_name)
        .with_grants(api.VideoGrants(room_join=True, room=room_name, can_publish=can_publish, can_subscribe=True, can_publish_data=False))
        .with_ttl(timedelta(seconds=ttl_seconds))
        .to_jwt()
    )


def _start_worker(call: Call, session: VoiceSession, db: Session) -> None:
    """Ask the separately deployed Module 3A process to join this exact room."""
    if not settings.voice_worker_url:
        return
    worker_headers = {"X-EchoAI-Voice-Secret": settings.voice_worker_secret}
    try:
        check_worker_capabilities()
    except (httpx.ConnectError, httpx.TimeoutException) as error:
        _mark_worker_failure(call, session, db)
        raise HTTPException(
            status_code=503,
            detail="Voice worker is unavailable. Start the vendored EchoAI/VoicePipeline worker on port 8081.",
        ) from error
    except (httpx.HTTPError, ValueError, TypeError) as error:
        _mark_worker_failure(call, session, db)
        raise HTTPException(
            status_code=503,
            detail="Voice worker is outdated. Restart the vendored EchoAI/VoicePipeline worker with Module 6 support.",
        ) from error
    campaign = db.query(Campaign).filter(Campaign.id == call.campaign_id).first()
    logger.info("event=voice_worker_start call_id=%s campaign_id=%s agent_id=%s room_name=%s", call.id, call.campaign_id, call.agent_id, session.room_name)
    persona = db.query(Persona).filter(Persona.id == campaign.persona_id).first() if campaign and campaign.persona_id else None
    persona_payload = None
    opening_instruction = None
    if campaign and campaign.call_direction == "outbound":
        try:
            snapshot = json.loads(campaign.script_snapshot_json or "{}")
            nodes = json.loads(snapshot.get("content", "{}"))
            nodes = nodes.get("nodes", []) if isinstance(nodes, dict) else nodes
            opening_instruction = _opening_instruction_from_frozen_nodes(nodes)
        except (TypeError, ValueError, json.JSONDecodeError):
            opening_instruction = None
    # Active campaigns freeze persona behavior at activation.  Older campaigns
    # did not have a snapshot, so retain their current-persona fallback.
    persona_snapshot: dict = {}
    if campaign:
        try:
            parsed_persona = json.loads(campaign.persona_snapshot_json or "{}")
            persona_snapshot = parsed_persona if isinstance(parsed_persona, dict) else {}
        except (TypeError, ValueError, json.JSONDecodeError):
            persona_snapshot = {}
    persona_name = str(persona_snapshot.get("name") or persona_snapshot.get("display_name") or (persona.name if persona else "EchoAI"))
    if persona_snapshot or persona:
        persona_tone = str(persona_snapshot.get("tone") or (persona.tone if persona else "professional"))
        persona_description = str(persona_snapshot.get("description") or (persona.description if persona else ""))
        persona_payload = {
            "id": str(persona_snapshot.get("id") or (persona.id if persona else campaign.persona_id)),
            "display_name": persona_name, "description": persona_description,
            "system_prompt": f"You are EchoAI's {persona_name} persona. Tone: {persona_tone}. {persona_description}",
            "tts": {"provider": "deepgram", "voice": "aura-2-asteria-en", "speech_rate": 1.0},
            "llm": {"temperature": 0.45},
        }
    if opening_instruction:
        # Authoring tools vary in placeholder casing and braces. Resolve every
        # agent/name placeholder before it crosses the worker/TTS boundary.
        opening_instruction = re.sub(r"\[\s*(?:(?:your|agent)\s+)?name\s*\]", persona_name, opening_instruction, flags=re.I)
        opening_instruction = re.sub(r"\{\{?\s*(?:agent[_\s-]*)?name\s*\}?\}", persona_name, opening_instruction, flags=re.I)
    try:
        response = httpx.post(
            f"{settings.voice_worker_url}/api/internal/sessions/start",
            json={
                "call_id": call.id,
                "room_name": session.room_name,
                "participant_identity": session.participant_identity,
                "persona_id": campaign.persona_id if campaign else None,
                "persona": persona_payload,
                "opening_instruction": opening_instruction,
                "opening_delivered": db.query(VoiceTurnReceipt).filter_by(
                    call_id=call.id, speaker="ai", worker_turn_id="0",
                ).first() is not None,
            },
            headers=worker_headers, timeout=20,
        )
        response.raise_for_status()
    except httpx.HTTPError as error:
        _mark_worker_failure(call, session, db)
        raise HTTPException(status_code=503, detail="Voice worker could not join the LiveKit room") from error
    session.status = "active"
    db.commit()


def _end_worker(call_id: str) -> None:
    if not settings.voice_worker_url:
        return
    try:
        httpx.post(f"{settings.voice_worker_url}/api/internal/sessions/{call_id}/end", headers={"X-EchoAI-Voice-Secret": settings.voice_worker_secret}, timeout=10)
    except httpx.HTTPError:
        return


@router.post("/internal/{call_id}/disconnected")
def report_disconnected_call(call_id: str, payload: dict, x_echoai_voice_secret: str | None = Header(default=None),
                             db: Session = Depends(get_db)):
    _require_worker_secret(x_echoai_voice_secret)
    call = db.get(Call, call_id)
    session = db.query(VoiceSession).filter_by(call_id=call_id).first()
    if not call or not session:
        raise HTTPException(404, "Managed call not found")
    if payload.get("participant_identity") != session.participant_identity:
        raise HTTPException(409, "The voice session identity has changed")
    if disconnect_call(db, call):
        session.status = "ended"
        session.ended_at = call.completed_at
        db.commit()
        aggregate_call_experience(db, call)
        aggregate_call_sales_intelligence(db, call)
    return {"status": "received"}


@router.post("/internal/{call_id}/customer-turn")
def persist_live_customer_turn(call_id: str, payload: dict, x_echoai_voice_secret: str | None = Header(default=None), db: Session = Depends(get_db)):
    """Persist one finalized STT turn and return compact stage context to worker."""
    _require_worker_secret(x_echoai_voice_secret)
    call = db.query(Call).filter(Call.id == call_id, Call.status == "active").first()
    text = str(payload.get("text", "")).strip()
    worker_turn_id = str(payload.get("turn_id", "")).strip()
    if not call or not text:
        raise HTTPException(status_code=404, detail="Active call or customer text not found")
    if not worker_turn_id:
        raise HTTPException(status_code=422, detail="turn_id is required for idempotent customer-turn persistence")
    state = db.query(CallState).filter(CallState.call_id == call.id).first()
    if state and state.is_held:
        raise HTTPException(status_code=409, detail="Call is on hold; the voice worker must not process customer turns")
    requested_next_node_id = payload.get("next_node_id")
    if requested_next_node_id is not None:
        requested_next_node_id = str(requested_next_node_id)
    try:
        turn, transition, duplicate = persist_customer_turn(
            db, call, text=text, worker_turn_id=worker_turn_id,
            requested_next_node_id=requested_next_node_id,
        )
    except ValueError as error:
        logger.warning("event=campaign_context_rejected call_id=%s turn_id=%s reason=%s", call_id, worker_turn_id, str(error))
        raise HTTPException(status_code=409, detail=str(error)) from error
    if state and state.takeover_actor_id:
        return {"takeover_active": True, "duplicate": duplicate}
    cognitive = None
    sales = None
    try:
        insight, _cognitive_duplicate = persist_turn_intelligence(db, call, turn, payload.get("acoustic"))
        cognitive = as_payload(insight)
    except Exception:
        logger.warning("event=cognitive_inference_failed call_id=%s worker_turn_id=%s", call.id, worker_turn_id)
    campaign = db.get(Campaign, call.campaign_id)
    knowledge = retrieve_knowledge(db, campaign.id, campaign.script_id, text) if campaign else []
    try:
        sales_insight, _sales_duplicate = persist_turn_sales_intelligence(db, call, turn, insight if cognitive else None, knowledge)
        sales = sales_as_payload(sales_insight)
    except Exception:
        logger.warning("event=sales_inference_failed call_id=%s worker_turn_id=%s", call.id, worker_turn_id)
    state = db.query(CallState).filter(CallState.call_id == call.id).first()
    if not duplicate and state and sales and sales.get("objection_type") not in {None, "none"}:
        state.unresolved_objections += 1
    from app.services.knowledge import asks_for_reference
    alert = create_escalation_if_needed(
        db, call, text=text, actor_id=call.agent_id or "voice-worker",
        cognitive=cognitive, sales=sales,
        unresolved_objections=state.unresolved_objections if state else 0,
        missing_reference=asks_for_reference(text) and not knowledge,
    )
    db.commit()
    try:
        context = call_context(db, call, approved_knowledge=knowledge)
    except ValueError as error:
        logger.error("event=campaign_context_unavailable call_id=%s turn_id=%s reason=%s", call_id, worker_turn_id, str(error))
        raise HTTPException(status_code=409, detail="Frozen campaign context is unavailable for this active call") from error
    logger.info(
        "event=campaign_context_returned call_id=%s turn_id=%s node_id=%s history_count=%s duplicate=%s",
        call_id, worker_turn_id, (context.get("current_node") or {}).get("id"), len(context.get("history") or []), duplicate,
    )
    context["cognitive"] = cognitive
    context["sales"] = sales
    context["escalation"] = (
        {"id": alert.id, "reason": alert.reason, "severity": alert.severity} if alert else None
    )
    if alert and alert.reason != MISSING_REFERENCE_REASON:
        context["knowledge_lookup_missing"] = False
    context["stage_transition"] = {
        "advanced": transition.advanced,
        "previous_node_id": transition.previous_node_id,
        "current_node_id": transition.current_node_id,
        "reason": transition.reason,
        "duplicate": duplicate,
    }
    return context

@router.post("/internal/{call_id}/ai-turn")
def persist_live_ai_turn(call_id: str, payload: dict, x_echoai_voice_secret: str | None = Header(default=None), db: Session = Depends(get_db)):
    _require_worker_secret(x_echoai_voice_secret)
    call = db.query(Call).filter(Call.id == call_id, Call.status == "active").first()
    text, worker_turn_id = str(payload.get("text", "")).strip(), str(payload.get("turn_id", ""))
    if not call or not text or not worker_turn_id:
        raise HTTPException(status_code=422, detail="Active call, text, and turn_id are required")
    state = db.get(CallState, call.id)
    if state and state.takeover_actor_id:
        raise HTTPException(status_code=409, detail="AI output is paused during supervisor takeover")
    try:
        turn, duplicate = persist_ai_turn(db, call, text=text, worker_turn_id=worker_turn_id)
    except ValueError as error:
        raise HTTPException(status_code=409, detail=str(error)) from error
    return {"id": turn.id, "duplicate": duplicate}


@router.get("/internal/{call_id}/context")
def get_live_call_context(call_id: str, x_echoai_voice_secret: str | None = Header(default=None), db: Session = Depends(get_db)):
    """Hydrate a restarted worker from the persisted call, never another call."""
    _require_worker_secret(x_echoai_voice_secret)
    call = db.query(Call).filter(Call.id == call_id, Call.status == "active").first()
    if not call:
        raise HTTPException(status_code=404, detail="Active call not found")
    context = call_context(db, call)
    state = db.query(CallState).filter(CallState.call_id == call.id).first()
    context["takeover_active"] = bool(state and state.takeover_actor_id)
    return context


@router.get("/internal/{call_id}/takeover-owner")
def live_takeover_owner(call_id: str, x_echoai_voice_secret: str | None = Header(default=None),
                        db: Session = Depends(get_db)):
    _require_worker_secret(x_echoai_voice_secret)
    state = db.get(CallState, call_id)
    return {"participant_identity": state.takeover_participant_identity if state and state.takeover_actor_id else None}


@router.post("", response_model=VoiceSessionOut, status_code=status.HTTP_201_CREATED)
def create_voice_session(payload: VoiceSessionCreate, db: Session = Depends(get_db), user: User = Depends(get_current_user)):
    _require_livekit_configuration()
    call = db.query(Call).filter(Call.id == payload.call_id).first()
    if not call or call.status != "active":
        raise HTTPException(status_code=404, detail="Active call not found")
    _require_call_write_access(call, user)
    state = db.query(CallState).filter(CallState.call_id == call.id).first()
    if state and state.takeover_actor_id:
        raise HTTPException(status_code=409, detail="This call has been taken over by a supervisor")

    session = db.query(VoiceSession).filter(VoiceSession.call_id == call.id).first()
    if not session:
        session = VoiceSession(
            id=str(uuid4()), call_id=call.id, room_name=f"echoai-call-{call.id}",
            participant_identity=f"echoai-agent-{user.id}-{uuid4().hex[:8]}",
        )
        db.add(session)
    else:
        session.status = "ready"
        session.ended_at = None
    db.commit()
    db.refresh(session)
    _start_worker(call, session, db)
    db.refresh(session)
    return VoiceSessionOut(
        id=session.id, call_id=session.call_id, room_name=session.room_name,
        participant_identity=session.participant_identity, status=session.status,
        livekit_url=settings.livekit_url, participant_token=_issue_token(session.room_name, session.participant_identity, ttl_seconds=60),
    )


@router.post("/{call_id}/takeover", response_model=SupervisorTakeoverSessionOut)
def join_supervisor_takeover(call_id: str, db: Session = Depends(get_db), user: User = Depends(get_current_user)):
    """Admit the selected supervisor before changing control."""
    _require_livekit_configuration()
    if user.role not in {"admin", "supervisor"}:
        raise HTTPException(status_code=403, detail="Supervisor access required")
    call = db.query(Call).filter(Call.id == call_id, Call.status == "active").first()
    if not call:
        raise HTTPException(status_code=404, detail="Active call not found")
    state = db.query(CallState).filter(CallState.call_id == call_id).first()
    session = db.query(VoiceSession).filter(VoiceSession.call_id == call_id, VoiceSession.status == "active").first()
    pending = bool(state and state.takeover_pending_actor_id == user.id
                   and state.takeover_pending_until and state.takeover_pending_until > utcnow())
    if not state or (not pending and state.takeover_actor_id != user.id) or not state.takeover_participant_identity or not session:
        raise HTTPException(status_code=409, detail="Take over this active voice call before joining it")
    return SupervisorTakeoverSessionOut(
        id=session.id, call_id=call.id, room_name=session.room_name,
        participant_identity=state.takeover_participant_identity, status=session.status,
        livekit_url=settings.livekit_url,
        participant_token=_issue_token(session.room_name, state.takeover_participant_identity, "EchoAI Supervisor",
                                       ttl_seconds=max(1, int((state.takeover_pending_until - utcnow()).total_seconds())) if pending else 900),
        takeover_active=state.takeover_actor_id == user.id,
    )


def _worker_handoff(call_id: str, identity: str, *, cancel: bool = False) -> None:
    if not settings.voice_worker_url:
        raise HTTPException(503, "Voice worker is unavailable")
    try:
        action = "takeover/cancel" if cancel else "takeover"
        response = httpx.post(f"{settings.voice_worker_url}/api/internal/sessions/{call_id}/{action}",
                              json={"participant_identity": identity},
                              headers={"X-EchoAI-Voice-Secret": settings.voice_worker_secret}, timeout=5)
        if cancel and response.status_code == 404:
            return
        response.raise_for_status()
    except httpx.HTTPError as error:
        raise HTTPException(503, "The worker could not confirm the handoff. Try joining again.") from error


@router.post("/{call_id}/takeover/confirm")
def confirm_takeover(call_id: str, db: Session = Depends(get_db), user: User = Depends(get_current_user)):
    if user.role not in {"admin", "supervisor"}:
        raise HTTPException(403, "Supervisor access required")
    db.execute(update(CallState).where(CallState.call_id == call_id)
               .values(takeover_pending_until=CallState.takeover_pending_until, updated_at=CallState.updated_at))
    state = db.query(CallState).filter_by(call_id=call_id).with_for_update().first()
    call = db.query(Call).filter_by(id=call_id, status="active").first()
    if not call or not state:
        raise HTTPException(409, "The call is no longer active")
    if state.takeover_actor_id == user.id:
        return {"takeover_active": True}
    if (state.takeover_actor_id or state.takeover_pending_actor_id != user.id
            or not state.takeover_pending_until or state.takeover_pending_until <= utcnow()
            or not state.takeover_participant_identity):
        raise HTTPException(409, "There is no valid takeover request for this supervisor")
    _worker_handoff(call_id, state.takeover_participant_identity)
    state.takeover_actor_id = user.id
    state.takeover_previous_hold = state.is_held
    state.takeover_pending_actor_id = None
    state.takeover_pending_until = None
    state.is_held = False
    db.commit()
    return {"takeover_active": True}


@router.post("/{call_id}/takeover/cancel")
def cancel_takeover(call_id: str, db: Session = Depends(get_db), user: User = Depends(get_current_user)):
    if user.role not in {"admin", "supervisor"}:
        raise HTTPException(403, "Supervisor access required")
    db.execute(update(CallState).where(CallState.call_id == call_id)
               .values(takeover_pending_until=CallState.takeover_pending_until, updated_at=CallState.updated_at))
    state = db.query(CallState).filter_by(call_id=call_id).with_for_update().first()
    if not state or user.id not in {state.takeover_pending_actor_id, state.takeover_actor_id}:
        raise HTTPException(409, "There is no takeover for this supervisor to cancel")
    if state.takeover_participant_identity:
        _worker_handoff(call_id, state.takeover_participant_identity, cancel=True)
    if state.takeover_actor_id:
        state.is_held = state.takeover_previous_hold
    state.takeover_actor_id = None
    state.takeover_previous_hold = False
    state.takeover_pending_actor_id = None
    state.takeover_pending_until = None
    state.takeover_participant_identity = None
    db.commit()
    return {"takeover_active": False}


@router.post("/{call_id}/observe", response_model=VoiceSessionOut)
def observe_voice_session(call_id: str, db: Session = Depends(get_db), user: User = Depends(get_current_user)):
    """Admit a supervisor as a listen-only observer without changing call ownership."""
    _require_livekit_configuration()
    if user.role not in {"admin", "supervisor"}:
        raise HTTPException(status_code=403, detail="Supervisor access required")
    call = db.query(Call).filter(Call.id == call_id, Call.status == "active").first()
    session = db.query(VoiceSession).filter(VoiceSession.call_id == call_id, VoiceSession.status == "active").first()
    if not call or not session:
        raise HTTPException(status_code=404, detail="Active LiveKit call not found")
    identity = f"echoai-observer-{user.id}-{call.id[:8]}"
    return VoiceSessionOut(
        id=session.id, call_id=call.id, room_name=session.room_name, participant_identity=identity,
        status=session.status, livekit_url=settings.livekit_url,
        participant_token=_issue_token(session.room_name, identity, "EchoAI Supervisor Observer", can_publish=False),
    )


@router.get("/{call_id}", response_model=VoiceSessionStatusOut)
def get_voice_session(call_id: str, db: Session = Depends(get_db), user: User = Depends(get_current_user)):
    call = db.query(Call).filter(Call.id == call_id).first()
    if not call:
        raise HTTPException(status_code=404, detail="Call not found")
    _require_call_read_access(call, user)
    session = db.query(VoiceSession).filter(VoiceSession.call_id == call_id).first()
    if not session:
        raise HTTPException(status_code=404, detail="Voice session not found")
    return VoiceSessionStatusOut(id=session.id, call_id=session.call_id, room_name=session.room_name, status=session.status)


@router.get("/{call_id}/live")
def get_live_voice_session(call_id: str, after: int = 0, db: Session = Depends(get_db), user: User = Depends(get_current_user),
                           after_stream: str | None = None):
    call = db.query(Call).filter(Call.id == call_id).first()
    if not call:
        raise HTTPException(status_code=404, detail="Call not found")
    _require_call_read_access(call, user)
    if not settings.voice_worker_url:
        raise HTTPException(status_code=503, detail="Voice worker is not configured")
    try:
        params: dict[str, int | str] = {"after": after}
        if after_stream is not None:
            params["after_stream"] = after_stream
        response = httpx.get(f"{settings.voice_worker_url}/api/internal/sessions/{call_id}/live", params=params, headers={"X-EchoAI-Voice-Secret": settings.voice_worker_secret}, timeout=4)
        # A 404 is a confirmed worker-side end, unlike a timeout or 5xx. It is
        # safe to close this database call and release its lead immediately.
        if response.status_code == 404:
            session = db.query(VoiceSession).filter(VoiceSession.call_id == call_id).first()
            disconnect_call(db, call)
            if session and session.status != "ended":
                session.status = "ended"
                session.ended_at = call.completed_at or utcnow()
            db.commit()
            aggregate_call_experience(db, call)
            aggregate_call_sales_intelligence(db, call)
            raise HTTPException(status_code=409, detail="The voice worker session ended unexpectedly; the call was closed safely")
        response.raise_for_status()
        return response.json()
    except HTTPException:
        raise
    except httpx.HTTPError as error:
        raise HTTPException(status_code=503, detail="Live voice events are temporarily unavailable") from error


@router.post("/{call_id}/end", response_model=VoiceSessionStatusOut)
def end_voice_session(call_id: str, db: Session = Depends(get_db), user: User = Depends(get_current_user)):
    call = db.query(Call).filter(Call.id == call_id).first()
    if not call:
        raise HTTPException(status_code=404, detail="Call not found")
    _require_call_finish_access(db, call, user)
    session = db.query(VoiceSession).filter(VoiceSession.call_id == call_id).first()
    # Disconnect is intentional termination.  It is idempotent so a component
    # unmount/repeated click cannot revive or corrupt a terminal call.
    disconnect_call(db, call, user.id)
    if session:
        session.status = "ended"
        session.ended_at = utcnow()
    db.commit()
    aggregate_call_experience(db, call)
    aggregate_call_sales_intelligence(db, call)
    _end_worker(call_id)
    if not session:
        return VoiceSessionStatusOut(id="", call_id=call.id, room_name="", status="ended")
    return VoiceSessionStatusOut(id=session.id, call_id=session.call_id, room_name=session.room_name, status=session.status)
