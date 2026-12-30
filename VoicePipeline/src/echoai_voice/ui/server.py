"""Standalone Phase 7 development UI server."""

from __future__ import annotations

import asyncio
from contextlib import asynccontextmanager
import json
import logging
import os
from pathlib import Path

from fastapi import APIRouter, FastAPI, Header, HTTPException, status
from fastapi.responses import FileResponse, StreamingResponse
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel

from echoai_voice.ui.controller import VoiceUiController

STATIC_DIR = Path(__file__).with_name("static")
controller = VoiceUiController()
managed_controllers: dict[str, VoiceUiController] = {}
logger = logging.getLogger(__name__)
# The backend checks this at every managed-call start. Bumping it prevents an
# already-running pre-Module-4 worker on port 8081 from silently serving new
# calls without the diagnostic campaign-context behaviour.
WORKER_API_VERSION = "echoai-campaign-guidance-v3"


class PersonaSelection(BaseModel):
    persona_id: str


class ManagedSessionStart(BaseModel):
    call_id: str
    room_name: str
    participant_identity: str
    persona_id: str | None = None
    persona: dict[str, object] | None = None
    opening_instruction: str | None = None
    opening_delivered: bool = False


@asynccontextmanager
async def lifespan(_: FastAPI):
    yield
    if controller.is_running:
        await controller.end_call()
    for managed in tuple(managed_controllers.values()):
        if managed.is_running:
            await managed.end_call()


app = FastAPI(
    title="EchoAI Module 3A Development UI",
    version="0.1.0",
    lifespan=lifespan,
)
demo = APIRouter()


@demo.get("/", include_in_schema=False)
async def index() -> FileResponse:
    return FileResponse(STATIC_DIR / "index.html")


@demo.get("/api/state")
async def state() -> dict[str, object]:
    return controller.snapshot()


@demo.get("/api/personas")
async def personas() -> list[dict[str, object]]:
    return controller.list_personas()


@demo.put("/api/persona")
async def select_persona(selection: PersonaSelection) -> dict[str, object]:
    try:
        return controller.select_persona(selection.persona_id)
    except KeyError:
        raise HTTPException(status_code=404, detail="Unknown persona") from None


@demo.post("/api/calls/start")
async def start_call() -> dict[str, object]:
    try:
        return await controller.start_call()
    except Exception:
        raise HTTPException(
            status_code=503, detail="Unable to start the real voice pipeline"
        ) from None


@demo.post("/api/calls/credentials")
async def call_credentials() -> dict[str, str]:
    """Issue browser credentials before the slower server pipeline startup."""

    try:
        return controller.browser_credentials()
    except Exception:
        raise HTTPException(
            status_code=503, detail="Unable to prepare the LiveKit browser session"
        ) from None


@demo.post("/api/calls/end")
async def end_call() -> dict[str, object]:
    try:
        return await controller.end_call()
    except Exception:
        raise HTTPException(
            status_code=500, detail="Unable to stop the voice pipeline cleanly"
        ) from None


def _require_internal_secret(value: str | None) -> None:
    expected = os.getenv("ECHOAI_INTERNAL_VOICE_SECRET", "")
    if not expected or value != expected:
        raise HTTPException(status_code=status.HTTP_401_UNAUTHORIZED, detail="Invalid internal voice-service credential")


@app.get("/api/internal/capabilities")
async def capabilities(x_echoai_voice_secret: str | None = Header(default=None)) -> dict[str, object]:
    """Prove this worker supports EchoAI's campaign-context contract."""
    _require_internal_secret(x_echoai_voice_secret)
    return {
        "worker_api_version": WORKER_API_VERSION,
        "features": ["campaign-context", "audio-complete-ai-persistence", "reconnect-hydration", "supervisor-takeover"],
    }


@app.post("/api/internal/sessions/start")
async def start_managed_session(payload: ManagedSessionStart, x_echoai_voice_secret: str | None = Header(default=None)) -> dict[str, object]:
    """Start one isolated Module 3A worker in EchoAI's call-specific room."""

    _require_internal_secret(x_echoai_voice_secret)
    logger.info("event=managed_session_start call_id=%s room_name=%s persona_id=%s opening_delivered=%s", payload.call_id, payload.room_name, payload.persona_id, payload.opening_delivered)
    existing = managed_controllers.get(payload.call_id)
    if existing and existing.is_running:
        return existing.snapshot()
    if existing:
        await existing.end_call()
    managed = VoiceUiController(
        room_name=payload.room_name,
        call_id=payload.call_id,
        participant_identity=payload.participant_identity,
        persona_config=payload.persona,
        opening_instruction=payload.opening_instruction,
        opening_delivered=payload.opening_delivered,
    )
    if payload.persona_id:
        try:
            managed.select_persona(payload.persona_id)
        except KeyError:
            # EchoAI persona UUIDs are resolved by the integration adapter later;
            # keep the safe local default while the call transport starts.
            pass
    managed_controllers[payload.call_id] = managed
    try:
        return await managed.start_call()
    except Exception:
        managed_controllers.pop(payload.call_id, None)
        raise HTTPException(status_code=503, detail="Unable to start the managed voice session") from None


@app.post("/api/internal/sessions/{call_id}/end")
async def end_managed_session(call_id: str, x_echoai_voice_secret: str | None = Header(default=None)) -> dict[str, object]:
    _require_internal_secret(x_echoai_voice_secret)
    managed = managed_controllers.pop(call_id, None)
    if not managed:
        return {"call_id": call_id, "status": "ended"}
    await managed.end_call()
    return {"call_id": call_id, "status": "ended"}


class TakeoverRequest(BaseModel):
    participant_identity: str


class CallControlRequest(BaseModel):
    action: str


@app.post("/api/internal/sessions/{call_id}/takeover")
async def take_over_managed_session(call_id: str, payload: TakeoverRequest, x_echoai_voice_secret: str | None = Header(default=None)) -> dict[str, object]:
    """Stop AI speech before a supervisor becomes the room's active speaker."""
    _require_internal_secret(x_echoai_voice_secret)
    managed = managed_controllers.get(call_id)
    if not managed or not managed.is_running:
        raise HTTPException(status_code=404, detail="Managed voice session not found")
    room = managed.session_manager.room
    if room is None or payload.participant_identity not in room.remote_participants:
        raise HTTPException(status_code=409, detail="The supervisor has not joined the call")
    try:
        await managed.begin_supervisor_takeover(payload.participant_identity)
    except RuntimeError as error:
        raise HTTPException(status_code=409, detail=str(error)) from error
    try:
        await managed.disconnect_displaced_agent()
    except Exception as error:
        await managed.cancel_supervisor_takeover(payload.participant_identity)
        logger.warning("event=takeover_agent_disconnect_failed call_id=%s type=%s", call_id, type(error).__name__)
        raise HTTPException(status_code=503, detail="Could not safely disconnect the former agent") from error
    return {"call_id": call_id, "status": "supervisor_takeover", "participant_identity": payload.participant_identity}


@app.post("/api/internal/sessions/{call_id}/takeover/cancel")
async def cancel_managed_takeover(call_id: str, payload: TakeoverRequest, x_echoai_voice_secret: str | None = Header(default=None)):
    _require_internal_secret(x_echoai_voice_secret)
    managed = managed_controllers.get(call_id)
    if not managed:
        raise HTTPException(404, "Managed voice session not found")
    await managed.cancel_supervisor_takeover(payload.participant_identity)
    return {"call_id": call_id, "status": "cancelled"}


@app.post("/api/internal/sessions/{call_id}/control")
async def control_managed_session(call_id: str, payload: CallControlRequest, x_echoai_voice_secret: str | None = Header(default=None)) -> dict[str, object]:
    _require_internal_secret(x_echoai_voice_secret)
    if payload.action not in {"mute", "unmute", "hold", "resume"}:
        raise HTTPException(status_code=422, detail="Unsupported live call control")
    managed = managed_controllers.get(call_id)
    if not managed or not managed.is_running:
        raise HTTPException(status_code=404, detail="Managed voice session not found")
    return await managed.apply_call_control(payload.action)


@app.get("/api/internal/sessions/{call_id}/live")
async def managed_session_live(call_id: str, after: int = 0, x_echoai_voice_secret: str | None = Header(default=None),
                               after_stream: str | None = None) -> dict[str, object]:
    _require_internal_secret(x_echoai_voice_secret)
    managed = managed_controllers.get(call_id)
    if not managed:
        raise HTTPException(status_code=404, detail="Managed voice session not found")
    stream_id = managed.event_stream_id
    cursor = 0 if after_stream is not None and after_stream != stream_id else after
    return {"session": managed.snapshot(), "stream_id": stream_id, "events": managed.events_since(cursor)}


@demo.get("/api/events")
async def events() -> StreamingResponse:
    queue = controller.subscribe_events()

    async def stream():
        try:
            while True:
                try:
                    event = await asyncio.wait_for(queue.get(), timeout=15)
                except TimeoutError:
                    yield ": keep-alive\n\n"
                    continue
                payload = json.dumps(event["data"], separators=(",", ":"))
                yield f"event: {event['type']}\ndata: {payload}\n\n"
        finally:
            controller.unsubscribe_events(queue)

    return StreamingResponse(
        stream(),
        media_type="text/event-stream",
        headers={
            "Cache-Control": "no-cache",
            "X-Accel-Buffering": "no",
        },
    )


if os.getenv("ECHOAI_ENABLE_VOICE_DEMO") == "1" and os.getenv("ECHOAI_ENV", "").strip().lower() != "production":
    app.mount("/assets", StaticFiles(directory=STATIC_DIR), name="assets")
    app.include_router(demo)


def main() -> None:
    """Run the standalone local development server."""

    import uvicorn

    uvicorn.run(
        app,
        host=os.getenv("ECHOAI_UI_HOST", "127.0.0.1"),
        port=int(os.getenv("ECHOAI_UI_PORT", "8080")),
        reload=False,
    )


if __name__ == "__main__":
    main()
