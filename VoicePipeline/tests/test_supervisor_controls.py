"""Simulated Module 6 worker-side control tests (no LiveKit service required)."""

import asyncio
from types import SimpleNamespace
import unittest
from unittest.mock import AsyncMock, Mock, patch

from echoai_voice.ui.controller import VoiceUiController
from echoai_voice.providers.livekit.audio_source import AudioSource
from echoai_voice.providers.livekit.audio_transport import LiveKitAudioTransport


class SupervisorControlTests(unittest.IsolatedAsyncioTestCase):
    async def test_disconnected_worker_reports_original_session_identity(self):
        controller = SimpleNamespace(
            _call_id="call-a", _browser_identity="echoai-agent-a",
            settings=SimpleNamespace(echoai_internal_voice_secret="fixture", echoai_backend_url="http://backend"),
        )
        client = AsyncMock()
        client.post.return_value = SimpleNamespace(status_code=200)
        with patch("httpx.AsyncClient") as client_factory:
            client_factory.return_value.__aenter__.return_value = client
            await VoiceUiController._report_disconnect(controller)
        client.post.assert_awaited_once_with(
            "http://backend/api/voice/sessions/internal/call-a/disconnected",
            headers={"X-EchoAI-Voice-Secret": "fixture"}, json={"participant_identity": "echoai-agent-a"},
        )

    async def test_switching_publishers_separates_the_speech_streams(self):
        source = AudioSource()
        frames = []
        source.subscribe(frames.append)
        transport = LiveKitAudioTransport(Mock(), source, Mock(), input_participant_identity="agent")
        transport.select_input_participant("customer")
        transport.select_input_participant("customer")
        self.assertEqual(transport.input_participant_identity, "customer")
        self.assertEqual(len(frames), 50)
        self.assertEqual(b"".join(frame.pcm16 for frame in frames), bytes(32000))

    def _controller(self):
        response_service = SimpleNamespace(cancel_current_response=AsyncMock())
        tts_service = SimpleNamespace(cancel_current_speech=AsyncMock())
        app = SimpleNamespace(
            audio_transport=SimpleNamespace(select_input_participant=Mock()),
            base=SimpleNamespace(tts_service=tts_service, base=SimpleNamespace(response_service=response_service)),
        )
        published = Mock()
        controller = SimpleNamespace(
            _lock=asyncio.Lock(), _running=True, _supervisor_takeover=False,
            _browser_identity="echoai-agent-a", _call_id="call-a", _app=app, _held=False, _muted=False,
            response_service=response_service,
            _publish=published, _publish_status=Mock(), snapshot=lambda: {"running": True, "held": controller._held, "muted": controller._muted, "supervisor_takeover": controller._supervisor_takeover},
        )
        return controller, response_service, tts_service, published

    async def test_takeover_cancels_ai_and_replaces_audio_identity(self):
        controller, response_service, tts_service, published = self._controller()
        result = await VoiceUiController.begin_supervisor_takeover(controller, "echoai-supervisor-s")
        self.assertTrue(result["supervisor_takeover"])
        controller._app.audio_transport.select_input_participant.assert_called_once_with("echoai-customer-call-a")
        response_service.cancel_current_response.assert_awaited_once()
        tts_service.cancel_current_speech.assert_awaited_once_with(emit_interruption=False)
        published.assert_any_call("takeover", {"active": True, "participant_identity": "echoai-supervisor-s"})

    async def test_worker_requires_joined_supervisor_and_default_demo_is_private(self):
        from fastapi import HTTPException
        from echoai_voice.ui import server

        room = SimpleNamespace(remote_participants={})
        managed = SimpleNamespace(is_running=True, session_manager=SimpleNamespace(room=room),
                                  begin_supervisor_takeover=AsyncMock(), disconnect_displaced_agent=AsyncMock(),
                                  cancel_supervisor_takeover=AsyncMock())
        identity = "echoai-supervisor-fixture"
        payload = server.TakeoverRequest(participant_identity=identity)
        with patch.dict(server.managed_controllers, {"call-fixture": managed}), patch.dict(
            "os.environ", {"ECHOAI_INTERNAL_VOICE_SECRET": "local-worker-fixture"}
        ):
            with self.assertRaises(HTTPException) as not_joined:
                await server.take_over_managed_session("call-fixture", payload, "local-worker-fixture")
            self.assertEqual(not_joined.exception.status_code, 409)
            managed.begin_supervisor_takeover.assert_not_awaited()
            room.remote_participants[identity] = object()
            result = await server.take_over_managed_session("call-fixture", payload, "local-worker-fixture")
            self.assertEqual(result["participant_identity"], identity)
            managed.begin_supervisor_takeover.assert_awaited_once_with(identity)
            managed.disconnect_displaced_agent.assert_awaited_once()
            managed.disconnect_displaced_agent.side_effect = RuntimeError("fixture room error")
            with self.assertRaises(HTTPException) as eviction_failed:
                await server.take_over_managed_session("call-fixture", payload, "local-worker-fixture")
            self.assertEqual(eviction_failed.exception.status_code, 503)
            managed.cancel_supervisor_takeover.assert_awaited_once_with(identity)

        self.assertNotIn("/api/state", {route.path for route in server.app.routes})

    async def test_worker_reset_returns_events_even_if_previous_cursor_was_higher(self):
        from echoai_voice.ui import server

        managed = SimpleNamespace(event_stream_id="new-stream", snapshot=lambda: {},
                                  events_since=Mock(return_value=[{"id": 1}]))
        with patch.dict(server.managed_controllers, {"call-fixture": managed}), patch.dict(
            "os.environ", {"ECHOAI_INTERNAL_VOICE_SECRET": "local-worker-fixture"}
        ):
            result = await server.managed_session_live("call-fixture", 273, "local-worker-fixture", "old-stream")
            self.assertEqual(result["stream_id"], "new-stream")
            self.assertEqual(result["events"], [{"id": 1}])
            managed.events_since.assert_called_once_with(0)
            await server.managed_session_live("call-fixture", 1, "local-worker-fixture", "new-stream")
            managed.events_since.assert_called_with(1)

    async def test_failed_handoff_restores_previous_input_and_hold(self):
        controller, _response, _tts, _publish = self._controller()
        controller._held = True
        controller._app.audio_transport.input_participant_identity = "previous-agent"
        identity = "echoai-supervisor-fixture"
        await VoiceUiController.begin_supervisor_takeover(controller, identity)
        await VoiceUiController.cancel_supervisor_takeover(controller, identity)
        self.assertFalse(controller._supervisor_takeover)
        self.assertTrue(controller._held)
        controller._app.audio_transport.select_input_participant.assert_called_with("previous-agent")

    async def test_hold_cancels_ai_and_resume_releases_hold(self):
        controller, response_service, tts_service, published = self._controller()
        held = await VoiceUiController.apply_call_control(controller, "hold")
        self.assertTrue(held["held"])
        response_service.cancel_current_response.assert_awaited_once()
        tts_service.cancel_current_speech.assert_awaited_once_with(emit_interruption=False)
        resumed = await VoiceUiController.apply_call_control(controller, "resume")
        self.assertFalse(resumed["held"])
        published.assert_any_call("call_control", {"action": "resume", "held": False, "muted": False})
