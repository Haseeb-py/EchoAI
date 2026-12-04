"""Temporary browser microphone bridge for Deepgram STT/TTS and Groq replies."""

import httpx
from uuid import uuid4

from fastapi import APIRouter, Depends, File, Form, HTTPException, UploadFile
from sqlalchemy.orm import Session

from app.api.deps import get_current_user, get_db
from app.api.routes.operations import _require_call_finish_access, _require_call_write_access, ingest_turn
from app.models.operations import Call, CallState, CallTurn
from app.schemas.operations import TurnCreate, VoiceTextTurn
from app.services.voice_adapter import VoiceProviderError, analyze_call, generate_reply, synthesize_audio, transcribe_audio
from app.core.time import utcnow
from app.core.config import settings
from app.models.voice_session import VoiceSession
from app.services.lead_scoring import refresh_lead_score
from app.services.lead_scoring import TERMINAL
from app.services.crm import read_analysis
from app.services.knowledge import MISSING_REFERENCE_REPLY
from app.services.post_call import analyze_terminal_call, has_analysis

router = APIRouter(prefix="/voice")


async def _process_customer_turn(call_id: str, campaign_id: str, sequence: int, transcript: str, db: Session, user) -> dict:
    state = ingest_turn(call_id, TurnCreate(campaign_id=campaign_id, sequence=sequence, speaker="customer", transcript=transcript), db, user)
    reply = MISSING_REFERENCE_REPLY if state.knowledge_lookup_missing else await generate_reply(state.llm_prompt)
    db.add(CallTurn(id=str(uuid4()), call_id=call_id, sequence=sequence + 1, speaker="ai", transcript=reply, occurred_at=utcnow()))
    db.commit()
    audio_base64 = await synthesize_audio(reply)
    return {
        "transcript": transcript, "reply": reply, "audio_base64": audio_base64,
        "next_customer_sequence": sequence + 2,
        "current_node_id": state.current_node_id, "next_node_id": state.next_node_id,
        "retrieval_context": state.retrieval_context, "escalation": state.escalation,
    }


@router.post("/calls/{call_id}/text-turn")
async def text_turn(call_id: str, payload: VoiceTextTurn, db: Session = Depends(get_db), user=Depends(get_current_user)):
    try:
        return await _process_customer_turn(call_id, payload.campaign_id, payload.sequence, payload.transcript, db, user)
    except VoiceProviderError as error:
        raise HTTPException(status_code=502, detail=str(error)) from error


@router.post("/calls/{call_id}/audio-turn")
async def audio_turn(
    call_id: str,
    campaign_id: str = Form(...),
    sequence: int = Form(...),
    audio: UploadFile = File(...),
    db: Session = Depends(get_db),
    user=Depends(get_current_user),
):
    try:
        call = db.get(Call, call_id)
        if not call or call.status != "active" or call.campaign_id != campaign_id:
            raise HTTPException(404, "Active call not found")
        _require_call_write_access(call, user)
        state = db.get(CallState, call_id)
        if state and (state.is_held or state.takeover_actor_id):
            raise HTTPException(409, "The call is held or owned by a supervisor")
        if db.query(CallTurn.id).filter_by(call_id=call_id, sequence=sequence).first():
            raise HTTPException(409, "A turn with this sequence has already been recorded")
        content_type = (audio.content_type or "").split(";", 1)[0].strip().lower()
        if content_type not in {"audio/webm", "audio/ogg", "audio/wav", "audio/x-wav", "audio/mpeg", "audio/mp4"}:
            raise HTTPException(415, "Unsupported audio format")
        limit = 8 * 1024 * 1024
        data = await audio.read(limit + 1)
        if len(data) > limit:
            raise HTTPException(413, "Audio upload exceeds 8 MiB")
        if not data:
            raise HTTPException(422, "Audio upload is empty")
        transcript = await transcribe_audio(data, content_type)
        if not transcript:
            raise HTTPException(status_code=422, detail="No speech was detected in the uploaded audio")
        return await _process_customer_turn(call_id, campaign_id, sequence, transcript, db, user)
    except VoiceProviderError as error:
        raise HTTPException(status_code=502, detail=str(error)) from error


@router.post("/calls/{call_id}/complete-analysis")
async def complete_analysis(call_id: str, db: Session = Depends(get_db), user=Depends(get_current_user)):
    call = db.query(Call).filter(Call.id == call_id).first()
    if not call:
        raise HTTPException(status_code=404, detail="Call not found")
    _require_call_finish_access(db, call, user)
    if call.status != "active" and call.status not in TERMINAL:
        raise HTTPException(status_code=409, detail="This call cannot be analyzed")
    if has_analysis(call):
        return {"id": call.id, "status": call.status, "analysis": read_analysis(call)}
    # Terminal database state is authoritative and must not depend on Groq,
    # LiveKit, or worker cleanup succeeding afterwards.
    if call.status == "active":
        call.status = "completed"
        call.completed_at = utcnow()
        session = db.query(VoiceSession).filter(VoiceSession.call_id == call_id).first()
        if session:
            session.status = "ended"
            session.ended_at = call.completed_at
        refresh_lead_score(db, call.lead_id, finished_call_id=call.id, actor_id=user.id)
        db.commit()
    analysis = await analyze_terminal_call(db, call, user.id, analyzer=analyze_call)
    # Cleanup is best effort only; terminal state was already committed above.
    if settings.voice_worker_url:
        try:
            httpx.post(
                f"{settings.voice_worker_url}/api/internal/sessions/{call_id}/end",
                headers={"X-EchoAI-Voice-Secret": settings.voice_worker_secret}, timeout=10,
            )
        except httpx.HTTPError:
            pass
    return {"id": call.id, "status": call.status, "analysis": analysis}
