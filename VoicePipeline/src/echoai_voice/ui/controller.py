"""Phase 7 UI adapter over the existing real voice pipeline."""

from __future__ import annotations

import asyncio
from contextlib import suppress
from datetime import timedelta
from typing import Any
from uuid import uuid4

from echoai_voice.core.vad_app import (
    VadVoiceApplication,
    build_vad_application,
    start_vad_call,
    stop_vad_call,
)
from echoai_voice.models.latency import LatencyCheckpoint
from echoai_voice.models.response_events import (
    GeneratedResponseChunkEvent,
    GeneratedResponseEvent,
)
from echoai_voice.models.session import ConnectionState
from echoai_voice.models.transcript import TranscriptEvent
from echoai_voice.models.tts import TtsAudioChunk
from echoai_voice.models.persona import PersonaConfig
from echoai_voice.services.persona_manager import PersonaUpdate


class VoiceUiController:
    """Expose Phase 1-6 state and events without changing their ownership."""

    def __init__(
        self,
        *,
        room_name: str = "echoai-test-room",
        call_id: str | None = None,
        participant_identity: str | None = None,
        persona_config: dict[str, Any] | None = None,
        opening_instruction: str | None = None,
        opening_delivered: bool = False,
    ) -> None:
        self._room_name = room_name
        self._call_id = call_id
        self._app = build_vad_application(room_name=room_name, call_id=call_id)
        self._selected_persona_id = self.persona_manager.get_active_persona().id
        self._running = False
        self._has_started = False
        self._lock = asyncio.Lock()
        self._status_task: asyncio.Task[None] | None = None
        self._event_queues: set[asyncio.Queue[dict[str, Any]]] = set()
        self._event_log: list[dict[str, Any]] = []
        self.event_stream_id = str(uuid4())
        self._next_event_id = 1
        self._tts_started_turns: set[tuple[str | None, int | None]] = set()
        self._generated_responses: dict[tuple[str | None, int], GeneratedResponseEvent] = {}
        self._persisted_ai_turns: set[tuple[str | None, int]] = set()
        self._tts_completed_turns: set[tuple[str | None, int | None]] = set()
        self._published_final_transcripts: set[tuple[str | None, int]] = set()
        self._wired_app_id: int | None = None
        # Managed EchoAI sessions receive their browser identity from the main
        # backend. The transport must listen for that exact publisher.
        self._browser_identity = participant_identity
        self._browser_credentials_payload: dict[str, str] | None = None
        self._opening_instruction = opening_instruction
        self._opening_started = opening_delivered
        self._supervisor_takeover = False
        self._held = False
        self._muted = False
        self._wire_events()
        if persona_config:
            self.persona_manager.register_persona(PersonaConfig.from_dict(persona_config))
            self._selected_persona_id = str(persona_config["id"])

    @property
    def app(self) -> VadVoiceApplication:
        return self._app

    @property
    def persona_manager(self):
        return self._app.base.base.base.base.base.persona_manager

    @property
    def session_manager(self):
        return self._app.base.base.base.base.livekit

    @property
    def transcript_bus(self):
        return self._app.base.base.base.transcript_bus

    @property
    def response_service(self):
        return self._app.base.base.response_service

    @property
    def latency_tracker(self):
        return self._app.base.base.base.base.base.latency_tracker

    @property
    def settings(self):
        return self._app.base.base.base.base.base.settings

    @property
    def is_running(self) -> bool:
        return self._running

    def _call_is_healthy(self) -> bool:
        """Return whether every component needed for a browser call is alive."""

        return (
            self._running
            and self.session_manager.status.connection == ConnectionState.CONNECTED
            and self._app.base.base.base.stt_provider.is_running
            and self._app.audio_transport.is_running
        )

    def list_personas(self) -> list[dict[str, Any]]:
        return [
            {
                "id": persona.id,
                "name": persona.display_name,
                "description": persona.description,
                "voice": persona.tts.voice,
                "speech_rate": persona.tts.speech_rate,
            }
            for persona in self.persona_manager.list_personas()
        ]

    def snapshot(self) -> dict[str, Any]:
        status = self.session_manager.status
        persona = self.persona_manager.get_active_persona()
        running = self._call_is_healthy()
        listening = status.listening.value if running else "idle"
        speaking = status.speaking.value if running else "silent"
        return {
            "running": running,
            "connection": status.connection.value,
            "listening": listening,
            "speaking": speaking,
            "call_id": status.call_id,
            "room_name": status.room_name,
            "supervisor_takeover": self._supervisor_takeover,
            "held": self._held,
            "muted": self._muted,
            "persona": {
                "id": persona.id,
                "name": persona.display_name,
                "voice": persona.tts.voice,
                "speech_rate": persona.tts.speech_rate,
            },
        }

    async def start_call(self) -> dict[str, Any]:
        async with self._lock:
            if self._running:
                if self._call_is_healthy():
                    return {
                        **self.snapshot(),
                        **(self._browser_credentials_payload or self.browser_credentials()),
                    }
                # A provider or room can close independently of the browser.
                # Discard that stale call graph and let this button press start
                # a fresh session instead of permanently remaining disabled.
                await self._recover_stale_call()

            if self._has_started:
                await self._recover_stale_call()

            credentials = self._browser_credentials_payload or self.browser_credentials()
            self._app.audio_transport.input_participant_identity = self._browser_identity
            if self._call_id:
                self._app.audio_transport.customer_participant_identity = f"echoai-customer-{self._call_id}"
            self._publish("lifecycle", {"state": "starting"})
            self._publish_status()
            try:
                await start_vad_call(self._app)
            except Exception:
                with suppress(Exception):
                    await stop_vad_call(self._app)
                self._publish("error", {"message": "Voice pipeline failed to start"})
                self._app = build_vad_application(room_name=self._room_name, call_id=self._call_id)
                self._wired_app_id = None
                self.persona_manager.select_persona(self._selected_persona_id)
                self._wire_events()
                self._publish_status()
                raise

            self._running = True
            self._has_started = True
            await self._hydrate_call_context()
            self._publish("lifecycle", {"state": "started"})
            self._publish_status()
            self._status_task = asyncio.create_task(
                self._watch_status(), name="phase7-status-watch"
            )
            if self._opening_instruction and not self._opening_started:
                self._opening_started = True
                asyncio.create_task(self._speak_opening(), name="outbound-opening")
            return {**self.snapshot(), **credentials}

    async def _speak_opening(self) -> None:
        """Run the campaign opening through the existing response/TTS stream once."""
        # Give the browser a moment to subscribe to the already-published audio track.
        await asyncio.sleep(0.5)
        if not self._running or not self._opening_instruction:
            return
        await self.response_service.generate_opening_instruction(
            self._opening_instruction,
            self.session_manager.status.call_id or self._call_id or "pending-call",
        )

    async def _hydrate_call_context(self) -> None:
        """Restore short history on worker restart without replaying old audio."""
        if not self._call_id or not self.settings.echoai_internal_voice_secret:
            return
        try:
            import httpx
            async with httpx.AsyncClient(timeout=4) as client:
                response = await client.get(
                    f"{self.settings.echoai_backend_url}/api/voice/sessions/internal/{self._call_id}/context",
                    headers={"X-EchoAI-Voice-Secret": self.settings.echoai_internal_voice_secret},
                )
                response.raise_for_status()
                context = response.json()
                self.response_service.hydrate_history(context.get("history", []))
                if context.get("opening_delivered"):
                    self._opening_started = True
                self._publish("script_context", context)
        except Exception:
            # History hydration is a resilience aid.  Do not prevent a valid
            # real-time audio session from starting when the backend is briefly unavailable.
            self._publish("error", {"message": "Unable to hydrate live call history"})

    async def _recover_stale_call(self) -> None:
        """Release a dead call and rebuild the per-call pipeline components."""

        status_task = self._status_task
        self._status_task = None
        if status_task is not None:
            status_task.cancel()
            with suppress(asyncio.CancelledError):
                await status_task
        with suppress(Exception):
            await stop_vad_call(self._app)
        self._running = False
        self._app = build_vad_application(room_name=self._room_name, call_id=self._call_id)
        self._wired_app_id = None
        self.persona_manager.select_persona(self._selected_persona_id)
        self._tts_started_turns.clear()
        self._generated_responses.clear()
        self._persisted_ai_turns.clear()
        self._tts_completed_turns.clear()
        self._published_final_transcripts.clear()
        self._wire_events()
        self._publish("lifecycle", {"state": "recovered"})
        self._publish_status()

    async def end_call(self) -> dict[str, Any]:
        async with self._lock:
            if not self._running:
                return self.snapshot()

            self._publish("lifecycle", {"state": "ending"})
            status_task = self._status_task
            self._status_task = None
            if status_task is not None:
                status_task.cancel()
                with suppress(asyncio.CancelledError):
                    await status_task
            try:
                await stop_vad_call(self._app)
                # Deepgram may deliver a final result while its close stream is
                # draining. Run one final existing-service cancellation pass so
                # End Call cannot leave a late Groq/TTS task behind.
                await self.response_service.cancel_current_response()
                await self.response_service.wait_until_idle()
                await self._app.base.tts_service.cancel_current_speech(
                    emit_interruption=False
                )
                await self._app.base.tts_provider.stop()
            finally:
                self._running = False
                self._publish("lifecycle", {"state": "ended"})
                self._publish_status()
            return self.snapshot()

    async def begin_supervisor_takeover(self, participant_identity: str) -> dict[str, Any]:
        """Stop AI speech and retain the independent customer audio leg."""
        async with self._lock:
            if not self._running:
                raise RuntimeError("Voice call is not running")
            if self._supervisor_takeover:
                if self._takeover_identity != participant_identity:
                    raise RuntimeError("A different supervisor already owns the worker")
                return self.snapshot()
            self._takeover_identity = participant_identity
            transport = self._app.audio_transport
            self._pre_takeover_input = getattr(transport, "input_participant_identity", None)
            self._pre_takeover_held = self._held
            self._supervisor_takeover = True
            self._reconcile_takeover_at = asyncio.get_running_loop().time() + 10
            customer_identity = f"echoai-customer-{self._call_id}"
            self._app.audio_transport.select_input_participant(customer_identity)
            self._held = False
            await self.response_service.cancel_current_response()
            await self._app.base.tts_service.cancel_current_speech(emit_interruption=False)
            self._publish("takeover", {"active": True, "participant_identity": participant_identity})
            self._publish_status()
            return self.snapshot()

    async def disconnect_displaced_agent(self) -> None:
        if self._browser_identity:
            await self.session_manager.remove_participant(self._browser_identity)

    async def cancel_supervisor_takeover(self, participant_identity: str) -> None:
        async with self._lock:
            if not self._supervisor_takeover or self._takeover_identity != participant_identity:
                return
            self._app.audio_transport.select_input_participant(self._pre_takeover_input or self._browser_identity)
            self._held = self._pre_takeover_held
            self._supervisor_takeover = False
            self._publish("takeover", {"active": False})
            self._publish_status()

    async def apply_call_control(self, action: str) -> dict[str, Any]:
        """Apply persisted controls to the worker before the API reports success."""
        async with self._lock:
            if action == "mute":
                self._muted = True
            elif action == "unmute":
                self._muted = False
            elif action == "hold":
                self._held = True
                await self.response_service.cancel_current_response()
                await self._app.base.tts_service.cancel_current_speech(emit_interruption=False)
            elif action == "resume":
                self._held = False
            self._publish("call_control", {"action": action, "held": self._held, "muted": self._muted})
            return self.snapshot()

    def select_persona(self, persona_id: str) -> dict[str, Any]:
        persona = self.persona_manager.select_persona(persona_id)
        self._selected_persona_id = persona.id
        return self.snapshot()["persona"]

    def browser_credentials(self) -> dict[str, str]:
        """Issue short-lived credentials for the real browser participant."""

        return self._browser_credentials()

    def subscribe_events(self) -> asyncio.Queue[dict[str, Any]]:
        queue: asyncio.Queue[dict[str, Any]] = asyncio.Queue(maxsize=256)
        self._event_queues.add(queue)
        self._put_event(queue, {"type": "session", "data": self.snapshot()})
        return queue

    def unsubscribe_events(self, queue: asyncio.Queue[dict[str, Any]]) -> None:
        self._event_queues.discard(queue)

    def events_since(self, after: int = 0) -> list[dict[str, Any]]:
        """Return a bounded, polling-friendly event history for EchoAI."""
        return [event for event in self._event_log if event["id"] > after]

    def _wire_events(self) -> None:
        if self._wired_app_id == id(self._app):
            return
        self._wired_app_id = id(self._app)
        self.transcript_bus.subscribe(self._on_transcript)
        self.response_service.set_context_provider(self._fetch_script_context)
        self.response_service.subscribe(self._on_response)
        self.response_service.subscribe_stream(self._on_response_chunk)
        self.persona_manager.subscribe(self._on_persona)
        self.latency_tracker.subscribe(self._on_latency)
        self._app.base.audio_sink.subscribe(self._on_tts_audio)

    def _on_transcript(self, event: TranscriptEvent) -> None:
        if event.is_final:
            key = (event.call_id, event.turn_id)
            if key in self._published_final_transcripts:
                return
            self._published_final_transcripts.add(key)
        self._publish("transcript", event.model_dump())
    async def _fetch_script_context(self, event: TranscriptEvent) -> dict[str, Any] | None:
        """Send only final STT text to EchoAI's authenticated 3B boundary."""
        if self._held:
            return None
        if not self.settings.echoai_internal_voice_secret:
            logger.warning("event=campaign_context_unavailable call_id=%s reason=missing_worker_secret", self._call_id)
            return None
        import httpx
        for attempt in range(2):
            try:
                async with httpx.AsyncClient(timeout=4) as client:
                    response = await client.post(
                        f"{self.settings.echoai_backend_url}/api/voice/sessions/internal/{self._call_id}/customer-turn",
                        json={"text": event.text, "turn_id": event.turn_id, "acoustic": event.acoustic or {}},
                        headers={"X-EchoAI-Voice-Secret": self.settings.echoai_internal_voice_secret},
                    )
                    response.raise_for_status()
                    context = response.json()
                    if self._supervisor_takeover or context.get("takeover_active"):
                        self._publish("takeover", {"active": True})
                        return None
                    if not isinstance(context.get("campaign"), dict):
                        raise ValueError("backend returned no campaign context")
                    self._publish("script_context", context)
                    cognitive = context.get("cognitive")
                    if isinstance(cognitive, dict):
                        self._publish("cognitive", cognitive)
                    sales = context.get("sales")
                    if isinstance(sales, dict):
                        self._publish("sales", sales)
                    return context
            except httpx.HTTPStatusError as error:
                status_code = error.response.status_code if error.response is not None else "unknown"
                logger.warning(
                    "event=campaign_context_request_failed call_id=%s turn_id=%s attempt=%s status=%s",
                    self._call_id, event.turn_id, attempt + 1, status_code,
                )
            except (httpx.HTTPError, ValueError, TypeError) as error:
                logger.warning(
                    "event=campaign_context_request_failed call_id=%s turn_id=%s attempt=%s reason=%s",
                    self._call_id, event.turn_id, attempt + 1, type(error).__name__,
                )
        self._publish("error", {"message": "Approved campaign context could not be loaded; no AI reply was generated."})
        return None

    def _on_response(self, event: GeneratedResponseEvent) -> None:
        self._publish("response", event.model_dump())
        key = (event.call_id, event.turn_id)
        # Streaming TTS emits its final audio marker before the response event
        # is emitted. Persist here when that delivery marker has already
        # arrived; otherwise _on_tts_audio will persist it later.
        if key in self._tts_completed_turns:
            self._persisted_ai_turns.add(key)
            asyncio.create_task(self._persist_ai_turn(event))
        else:
            self._generated_responses[key] = event

    async def _persist_ai_turn(self, event: GeneratedResponseEvent) -> None:
        if not self.settings.echoai_internal_voice_secret or not self._call_id:
            return
        try:
            import httpx
            async with httpx.AsyncClient(timeout=4) as client:
                response = await client.post(f"{self.settings.echoai_backend_url}/api/voice/sessions/internal/{self._call_id}/ai-turn", json={"text": event.text, "turn_id": str(event.turn_id)}, headers={"X-EchoAI-Voice-Secret": self.settings.echoai_internal_voice_secret})
                response.raise_for_status()
        except Exception:
            self._publish("error", {"message": "Unable to persist completed AI turn"})

    def _on_response_chunk(self, event: GeneratedResponseChunkEvent) -> None:
        self._publish(
            "response_chunk",
            {
                "call_id": event.call_id,
                "turn_id": event.turn_id,
                "persona_id": event.persona_id,
                "text": event.text,
                "sequence": event.sequence,
                "is_final": event.is_final,
                "timestamp": event.timestamp.isoformat(),
            },
        )

    def _on_persona(self, update: PersonaUpdate) -> None:
        persona = update.persona
        self._publish(
            "persona",
            {
                "id": persona.id,
                "name": persona.display_name,
                "voice": persona.tts.voice,
                "speech_rate": persona.tts.speech_rate,
            },
        )

    def _on_latency(self, checkpoint: LatencyCheckpoint) -> None:
        metrics = self.latency_tracker.turn_metrics(
            checkpoint.call_id, checkpoint.turn_id
        )
        self._publish(
            "latency",
            {
                "call_id": checkpoint.call_id,
                "turn_id": checkpoint.turn_id,
                "checkpoint": checkpoint.name.value,
                "elapsed_ms": round(metrics.get(checkpoint.name.value, 0.0) * 1000, 1),
                "metrics_ms": {
                    name: round(seconds * 1000, 1)
                    for name, seconds in metrics.items()
                },
                "metadata": checkpoint.metadata,
            },
        )

    def _on_tts_audio(self, chunk: TtsAudioChunk) -> None:
        turn_key = (chunk.call_id, chunk.turn_id)
        if chunk.is_interruption:
            self._generated_responses.pop(turn_key, None)
            self._tts_completed_turns.discard(turn_key)
            self._publish("barge_in", {"state": "interrupted"})
            self._publish_status()
            return
        if chunk.pcm16 and turn_key not in self._tts_started_turns:
            self._tts_started_turns.add(turn_key)
            self._publish(
                "tts",
                {"state": "audio_started", "call_id": chunk.call_id, "turn_id": chunk.turn_id},
            )
            self._publish_status()
        if chunk.is_final:
            self._tts_completed_turns.add(turn_key)
            self._publish(
                "tts",
                {"state": "audio_completed", "call_id": chunk.call_id, "turn_id": chunk.turn_id},
            )
            response = self._generated_responses.pop(turn_key, None)
            if response and turn_key not in self._persisted_ai_turns:
                self._persisted_ai_turns.add(turn_key)
                asyncio.create_task(self._persist_ai_turn(response))

    async def _watch_status(self) -> None:
        previous: tuple[str, str, str] | None = None
        while self._running:
            if not self._call_is_healthy():
                self._running = False
                self._publish(
                    "error",
                    {"message": "Voice connection ended. Start a new call to reconnect."},
                )
                self._publish_status()
                await self._report_disconnect()
                return
            status = self.session_manager.status
            current = (
                status.connection.value,
                status.listening.value,
                status.speaking.value,
            )
            if current != previous:
                previous = current
                self._publish_status()
            if self._supervisor_takeover and asyncio.get_running_loop().time() >= self._reconcile_takeover_at:
                self._reconcile_takeover_at = asyncio.get_running_loop().time() + 10
                await self._reconcile_takeover()
            await asyncio.sleep(0.1)

    async def _reconcile_takeover(self) -> None:
        """Restore audio if a worker acknowledgement never became a persisted handoff."""
        if not self._call_id or not self.settings.echoai_internal_voice_secret:
            return
        import httpx

        identity = self._takeover_identity
        try:
            async with httpx.AsyncClient(timeout=2) as client:
                response = await client.get(
                    f"{self.settings.echoai_backend_url}/api/voice/sessions/internal/{self._call_id}/takeover-owner",
                    headers={"X-EchoAI-Voice-Secret": self.settings.echoai_internal_voice_secret},
                )
                response.raise_for_status()
                if response.json().get("participant_identity") != identity:
                    await self.cancel_supervisor_takeover(identity)
        except (httpx.HTTPError, ValueError):
            return

    async def _report_disconnect(self) -> None:
        if not self._call_id or not self._browser_identity or not self.settings.echoai_internal_voice_secret:
            return
        import httpx

        url = f"{self.settings.echoai_backend_url}/api/voice/sessions/internal/{self._call_id}/disconnected"
        headers = {"X-EchoAI-Voice-Secret": self.settings.echoai_internal_voice_secret}
        async with httpx.AsyncClient(timeout=4) as client:
            for attempt in range(3):
                try:
                    response = await client.post(url, headers=headers, json={"participant_identity": self._browser_identity})
                    if response.status_code < 500:
                        return
                except httpx.HTTPError:
                    pass
                if attempt < 2:
                    await asyncio.sleep(1)
        logger.warning("event=worker_disconnect_report_failed call_id=%s", self._call_id)

    def _publish_status(self) -> None:
        self._publish("session", self.snapshot())

    def _publish(self, event_type: str, data: dict[str, Any]) -> None:
        event = {"id": self._next_event_id, "type": event_type, "data": data}
        self._next_event_id += 1
        self._event_log.append(event)
        if len(self._event_log) > 256:
            del self._event_log[:-256]
        for queue in tuple(self._event_queues):
            self._put_event(queue, event)

    @staticmethod
    def _put_event(
        queue: asyncio.Queue[dict[str, Any]], event: dict[str, Any]
    ) -> None:
        if queue.full():
            with suppress(asyncio.QueueEmpty):
                queue.get_nowait()
        queue.put_nowait(event)

    def _browser_credentials(self) -> dict[str, str]:
        from livekit import api

        settings = self.settings
        identity = self._browser_identity or f"echoai-ui-{uuid4().hex[:12]}"
        token = (
            api.AccessToken(settings.livekit_api_key, settings.livekit_api_secret)
            .with_identity(identity)
            .with_name("EchoAI Development UI")
            .with_grants(
                api.VideoGrants(
                    room_join=True,
                    room=self.session_manager.status.room_name or "echoai-test-room",
                    can_publish=True,
                    can_subscribe=True,
                    can_publish_data=False,
                )
            )
            .with_ttl(timedelta(minutes=15))
            .to_jwt()
        )
        credentials = {
            "livekit_url": settings.livekit_url,
            "participant_token": token,
        }
        self._browser_identity = identity
        self._browser_credentials_payload = credentials
        return credentials
