import asyncio
import logging
from contextlib import asynccontextmanager, suppress

import httpx
from fastapi import FastAPI
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import JSONResponse
from sqlalchemy import text
from sqlalchemy.exc import SQLAlchemyError

from app.core.config import settings, validate_production_config
from app.db.base import Base
from app.db.session import SessionLocal, engine
from app.api.routes import auth, scripts, personas, campaigns, agent, users, operations, voice, preferences, system_settings, voice_sessions
from app.api.routes import crm, knowledge
from app.models import campaign, persona, script, user  # noqa: F401
from app.models import operations as operations_models  # noqa: F401
from app.models import preference as preference_model  # noqa: F401
from app.models import security as security_model  # noqa: F401
from app.models import system_setting as system_setting_model  # noqa: F401
from app.models import voice_session as voice_session_model  # noqa: F401
from app.models import voice_turn_receipt as voice_turn_receipt_model  # noqa: F401
from app.models import cognitive as cognitive_model  # noqa: F401
from app.models import sales as sales_model  # noqa: F401
from app.services.post_call import run_post_call_jobs
from app.services.knowledge import backfill_knowledge
from app.api.routes.system_settings import get_system_setting

logger = logging.getLogger(__name__)

validate_production_config()
Base.metadata.create_all(bind=engine)


def ensure_user_columns():
    if not settings.database_url.startswith("sqlite"):
        return

    with engine.connect() as connection:
        result = connection.execute(text("PRAGMA table_info(users)"))
        columns = {row[1] for row in result}

        if "status" not in columns:
            connection.execute(text("ALTER TABLE users ADD COLUMN status VARCHAR(16) DEFAULT 'active'"))
            connection.execute(text("UPDATE users SET status = 'active' WHERE status IS NULL"))
            connection.commit()
        if "failed_logins" not in columns:
            connection.execute(text("ALTER TABLE users ADD COLUMN failed_logins INTEGER NOT NULL DEFAULT 0"))
            connection.commit()


def ensure_operational_columns():
    if not settings.database_url.startswith("sqlite"):
        return

    required_columns = {
        "campaigns": {
            "completed_at": "DATETIME",
            "archived_at": "DATETIME",
            "script_snapshot_json": "TEXT DEFAULT '{}'",
            "persona_snapshot_json": "TEXT DEFAULT '{}'",
            "call_direction": "VARCHAR(16) DEFAULT 'outbound'",
            "start_date": "DATE",
            "end_date": "DATE",
        },
        "calls": {
            "agent_id": "VARCHAR(36)",
            "is_test": "BOOLEAN NOT NULL DEFAULT 0",
            "outcome": "VARCHAR(80)",
            "summary": "TEXT DEFAULT ''",
            "analysis_json": "TEXT DEFAULT '{}'",
            "follow_up_recommendation": "TEXT DEFAULT ''",
        },
        "leads": {
            "assigned_agent_id": "VARCHAR(36)",
            "suppressed_at": "DATETIME",
            "suppressed_contact": "VARCHAR(200)",
        },
        "follow_ups": {
            "owner_id": "VARCHAR(36)",
            "source_call_id": "VARCHAR(36)",
            "priority": "VARCHAR(16) DEFAULT 'normal'",
            "created_at": "DATETIME",
            "completed_at": "DATETIME",
            "completed_by": "VARCHAR(36)",
        },
        "post_call_jobs": {"stop_media": "INTEGER NOT NULL DEFAULT 0", "attempts": "INTEGER NOT NULL DEFAULT 0"},
        "knowledge_entries": {"script_id": "VARCHAR(36)", "filename": "VARCHAR(200)"},
        "escalation_alerts": {
            "acknowledged_at": "DATETIME",
            "resolved_at": "DATETIME",
            "resolution_note": "TEXT DEFAULT ''",
        },
        "call_states": {
            "is_muted": "BOOLEAN DEFAULT 0",
            "is_held": "BOOLEAN DEFAULT 0",
            "takeover_actor_id": "VARCHAR(36)",
            "takeover_participant_identity": "VARCHAR(160)",
            "takeover_pending_actor_id": "VARCHAR(36)",
            "takeover_pending_until": "DATETIME",
            "takeover_previous_hold": "BOOLEAN NOT NULL DEFAULT 0",
        },
        "turn_intelligence": {
            "acoustic_json": "TEXT DEFAULT '{}'",
            "fused_emotion": "VARCHAR(32) DEFAULT 'unknown'",
        },
        "turn_sales_intelligence": {"objection_types_json": "TEXT DEFAULT '[]'", "upsell_json": "TEXT DEFAULT '[]'"},
    }
    with engine.connect() as connection:
        for table_name, columns_to_add in required_columns.items():
            existing = {row[1] for row in connection.execute(text(f"PRAGMA table_info({table_name})"))}
            for column_name, definition in columns_to_add.items():
                if column_name not in existing:
                    connection.execute(text(f"ALTER TABLE {table_name} ADD COLUMN {column_name} {definition}"))
        connection.execute(text("CREATE UNIQUE INDEX IF NOT EXISTS ix_follow_up_source_call ON follow_ups (source_call_id)"))
        connection.execute(text("CREATE INDEX IF NOT EXISTS ix_leads_suppressed_contact ON leads (suppressed_contact)"))
        connection.execute(text("CREATE INDEX IF NOT EXISTS ix_knowledge_entries_script_id ON knowledge_entries (script_id)"))
        duplicate_turn = connection.execute(text(
            "SELECT 1 FROM call_turns GROUP BY call_id, sequence HAVING COUNT(*) > 1 LIMIT 1"
        )).first()
        if not duplicate_turn:
            connection.execute(text(
                "CREATE UNIQUE INDEX IF NOT EXISTS uq_call_turns_call_sequence ON call_turns (call_id, sequence)"
            ))
        connection.commit()


ensure_user_columns()
ensure_operational_columns()

@asynccontextmanager
async def lifespan(_app: FastAPI):
    with SessionLocal() as db:
        get_system_setting(db)
        backfill_knowledge(db)
    processor = asyncio.create_task(run_post_call_jobs())
    async def expire_campaign_worker():
        while True:
            try:
                with SessionLocal() as db:
                    campaigns.expire_campaigns(db)
            except Exception:
                logger.exception("Campaign expiry check failed")
            await asyncio.sleep(30)
    expiry_processor = asyncio.create_task(expire_campaign_worker())
    try:
        yield
    finally:
        processor.cancel()
        expiry_processor.cancel()
        with suppress(asyncio.CancelledError):
            await processor
        with suppress(asyncio.CancelledError):
            await expiry_processor


app = FastAPI(title="EchoAI Backend", version="0.1.0", lifespan=lifespan)

app.add_middleware(
    CORSMiddleware,
    allow_origins=settings.cors_origins,
    allow_credentials=True,
    allow_methods=["*"],
    allow_headers=["*"],
)

app.include_router(auth.router, prefix="/api", tags=["auth"])
app.include_router(scripts.router, prefix="/api/admin", tags=["scripts"])
app.include_router(personas.router, prefix="/api/admin", tags=["personas"])
app.include_router(campaigns.router, prefix="/api/admin", tags=["campaigns"])
app.include_router(users.router, prefix="/api/admin", tags=["users"])
app.include_router(agent.router, prefix="/api", tags=["agent"])
app.include_router(operations.admin_router, prefix="/api/admin", tags=["operations-admin"])
app.include_router(operations.router, prefix="/api", tags=["operations"])
app.include_router(crm.router, prefix="/api", tags=["crm"])
app.include_router(knowledge.router, prefix="/api", tags=["knowledge"])
app.include_router(voice.router, prefix="/api", tags=["temporary-voice"])
app.include_router(voice_sessions.router, prefix="/api", tags=["voice-sessions"])
app.include_router(preferences.router, prefix="/api", tags=["supervisor-preferences"])
app.include_router(system_settings.router, prefix="/api", tags=["system-settings"])


@app.get("/api/health")
def health_check():
    return {"status": "ok"}


@app.get("/api/ready")
def readiness_check():
    try:
        with engine.connect() as connection:
            connection.execute(text("SELECT 1"))
        if settings.voice_worker_url:
            voice_sessions.check_worker_capabilities(timeout=2)
    except (SQLAlchemyError, httpx.HTTPError, ValueError) as error:
        logger.warning("event=readiness_failed error_type=%s", type(error).__name__)
        return JSONResponse({"status": "unavailable"}, status_code=503)
    return {"status": "ready"}
