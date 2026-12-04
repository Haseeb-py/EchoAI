"""Shared terminal-call analysis and durable disconnect processing."""

import asyncio
import json
import logging
from datetime import timedelta

import httpx
from sqlalchemy import update
from sqlalchemy.orm import Session

from app.core.time import utcnow
from app.core.config import settings
from app.db.session import SessionLocal
from app.models.operations import Call, CallTurn, PostCallJob
from app.models.voice_session import VoiceSession
from app.schemas.operations import CallComplete
from app.services.cognitive_intelligence import aggregate_call_experience
from app.services.crm import read_analysis, record_call_outputs
from app.services.lead_scoring import TERMINAL, refresh_lead_score
from app.services.sales_intelligence import aggregate_call_sales_intelligence
from app.services.voice_adapter import VoiceProviderError, analyze_call

logger = logging.getLogger(__name__)


def analysis_prompt(call_id: str, transcript: list[dict]) -> str:
    conversation = "\n".join(f"{item['speaker']}: {item['transcript']}" for item in transcript)
    return f"""Analyze this terminal EchoAI sales call. Return valid JSON only with these keys:
summary (string), start_sentiment (positive|neutral|negative), end_sentiment (positive|neutral|negative), overall_sentiment (positive|neutral|negative), intent (string), outcome (string), toxic_language (array of objects with phrase and speaker), objections (array of strings), extracted_lead_details (object with contact_details array, stated_needs array, timeline string, budget_context string, decision_maker_context string), follow_up_recommendation (string).
Also include key_points and next_actions as arrays of strings. Extract lead facts only from customer speech. Never invent a commitment, date, contact or next action. For unknown facts use empty arrays or empty strings. Only flag explicitly present toxic language. Keep the summary factual and concise.
Call ID: {call_id}
Transcript:
{conversation}"""


def has_analysis(call: Call) -> bool:
    result = read_analysis(call)
    return bool(result.get("summary")) and result.get("analysis_status") != "unavailable"


def disconnect_call(db: Session, call: Call, actor_id: str | None = None) -> bool:
    """Atomically record the disconnect and queue analysis in the same transaction."""
    return finalize_interrupted_call(db, call, actor_id)


def finalize_interrupted_call(db: Session, call: Call, actor_id: str | None = None,
                              *, campaign_stopped: bool = False) -> bool:
    now = utcnow()
    fields = {"status": "stopped" if campaign_stopped else "disconnected", "completed_at": now}
    if campaign_stopped:
        fields["outcome"] = "campaign_ended"
    changed = db.execute(update(Call).where(Call.id == call.id, Call.status == "active")
                         .values(**fields)).rowcount
    if not changed:
        return False
    db.refresh(call)
    refresh_lead_score(db, call.lead_id, finished_call_id=call.id)
    session = db.query(VoiceSession).filter_by(call_id=call.id).first() if campaign_stopped else None
    stop_media = bool(session and session.status not in {"ended", "worker_failed"})
    if stop_media:
        session.status = "ending"
    if stop_media or not has_analysis(call):
        db.add(PostCallJob(call_id=call.id, actor_id=actor_id or call.agent_id, stop_media=int(stop_media)))
    return True


async def analyze_terminal_call(db: Session, call: Call, actor_id: str | None, *, analyzer=None) -> dict:
    if has_analysis(call):
        return read_analysis(call)
    call_id = call.id
    turns = db.query(CallTurn).filter_by(call_id=call_id).order_by(CallTurn.sequence).all()
    transcript = [{"speaker": turn.speaker, "transcript": turn.transcript} for turn in turns]
    if call.status in {"disconnected", "stopped"} and not transcript:
        result = {"summary": "Call ended before any speech was captured.", "analysis_status": "no_transcript"}
        call.analysis_json = json.dumps(result)
        call.summary = result["summary"]
        db.commit()
        return result
    # Release the read transaction while the external provider runs.
    db.rollback()
    try:
        result = await (analyzer or analyze_call)(analysis_prompt(call_id, transcript))
    except (VoiceProviderError, httpx.HTTPError):
        experience = aggregate_call_experience(db, call)
        result = {
            "summary": "Call ended; automated narrative analysis was unavailable.",
            "analysis_status": "unavailable",
            "start_sentiment": experience.start_sentiment, "end_sentiment": experience.end_sentiment,
            "overall_sentiment": experience.overall_sentiment, "intent": experience.primary_intent,
        }
    call = db.query(Call).filter_by(id=call_id).populate_existing().with_for_update().one()
    if has_analysis(call):
        return read_analysis(call)
    payload = CallComplete(outcome=str(result.get("outcome") or call.outcome or call.status),
                           summary=str(result.get("summary", "")), analysis=result,
                           follow_up_recommendation=str(result.get("follow_up_recommendation", "")))
    if result.get("analysis_status") != "unavailable" and call.outcome != "campaign_ended":
        call.outcome = payload.outcome
    call.summary = payload.summary
    call.analysis_json = json.dumps(payload.analysis)
    call.follow_up_recommendation = payload.follow_up_recommendation
    record_call_outputs(db, call, actor_id)
    refresh_lead_score(db, call.lead_id, finished_call_id=call_id, actor_id=actor_id, source="call_analysis")
    db.commit()
    aggregate_call_experience(db, call)
    aggregate_call_sales_intelligence(db, call)
    return read_analysis(call)


async def process_next_job(session_factory=SessionLocal) -> bool:
    """Claim a job with a lease so restart or overlapping workers can recover it."""
    with session_factory() as db:
        now = utcnow()
        job = db.query(PostCallJob).filter(PostCallJob.available_at <= now).order_by(
            PostCallJob.available_at, PostCallJob.call_id,
        ).first()
        if job is None:
            return False
        call_id, actor_id, stop_media, attempts = job.call_id, job.actor_id, job.stop_media, job.attempts
        lease = now + timedelta(minutes=5)
        claimed = db.execute(update(PostCallJob).where(PostCallJob.call_id == call_id,
                                                       PostCallJob.available_at <= now)
                             .values(available_at=lease)).rowcount
        db.commit()
        if not claimed:
            return False
        if stop_media:
            try:
                if not settings.voice_worker_url:
                    raise httpx.RequestError("Voice worker cleanup endpoint is not configured")
                async with httpx.AsyncClient(timeout=10) as client:
                    response = await client.post(
                        f"{settings.voice_worker_url}/api/internal/sessions/{call_id}/end",
                        headers={"X-EchoAI-Voice-Secret": settings.voice_worker_secret},
                    )
                    if response.status_code != 404:
                        response.raise_for_status()
            except httpx.HTTPError:
                logger.warning("event=terminal_media_cleanup_retry call_id=%s", call_id)
                db.query(PostCallJob).filter_by(call_id=call_id, available_at=lease).update(
                    {"available_at": now + timedelta(seconds=min(300, 5 * 2 ** min(attempts, 6))),
                     "attempts": attempts + 1},
                )
                db.commit()
                call = db.get(Call, call_id)
                if call and call.status in TERMINAL and attempts < 4 and not has_analysis(call):
                    await analyze_terminal_call(db, call, actor_id)
                return True
            session = db.query(VoiceSession).filter_by(call_id=call_id).first()
            if session:
                session.status = "ended"
                session.ended_at = utcnow()
            db.query(PostCallJob).filter_by(call_id=call_id, available_at=lease).update({"stop_media": 0, "attempts": 0})
            db.commit()
            attempts = 0
        call = db.get(Call, call_id)
        if call and call.status in TERMINAL:
            result = await analyze_terminal_call(db, call, actor_id)
            if result.get("analysis_status") == "unavailable" and attempts < 3:
                db.query(PostCallJob).filter_by(call_id=call_id, available_at=lease).update(
                    {"available_at": utcnow() + timedelta(seconds=30 * 2 ** attempts), "attempts": attempts + 1},
                )
                db.commit()
                return True
        db.query(PostCallJob).filter_by(call_id=call_id, available_at=lease).delete()
        db.commit()
        return True


async def run_post_call_jobs() -> None:
    while True:
        # The job uses synchronous SQLAlchemy. In particular, waiting for
        # a pooled connection must not block HTTP requests from returning one.
        job = asyncio.create_task(asyncio.to_thread(lambda: asyncio.run(process_next_job())))
        try:
            if await asyncio.shield(job):
                continue
        except asyncio.CancelledError:
            # Let the current transaction finish before the worker stops.
            await asyncio.gather(job, return_exceptions=True)
            raise
        except Exception:
            logger.exception("Unable to process post-call analysis job")
        await asyncio.sleep(2)
