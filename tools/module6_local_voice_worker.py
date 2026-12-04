"""Test-only worker: real LiveKit media, deterministic transcripts from two synthetic tones."""

from array import array
import asyncio
from datetime import datetime, timezone
import os

import uvicorn

if os.environ.get("LIVEKIT_URL") != "ws://127.0.0.1:17880" or os.environ.get("ECHOAI_BACKEND_URL") != "http://127.0.0.1:18000":
    raise RuntimeError("Use this fixture only with the dedicated loopback LiveKit and backend ports.")
if os.environ.get("DEEPGRAM_API_KEY") != "mock-key" or os.environ.get("GROQ_API_KEY") != "mock-key":
    raise RuntimeError("Provider keys must be set to mock-key for the local fixture.")

from echoai_voice.models.transcript import TranscriptEvent
from echoai_voice.providers.deepgram.stt_provider import DeepgramStreamingSttProvider
from echoai_voice.ui.server import app


async def consume_tones(provider):
    heard = set()
    frames = {}
    while chunk := await provider._audio_queue.get():
        samples = array("h", chunk.pcm16)
        if not samples or max(map(abs, samples)) < 300:
            continue
        crossings = sum((left >= 0) != (right >= 0) for left, right in zip(samples, samples[1:]))
        frequency = crossings * chunk.sample_rate / (2 * len(samples))
        if 330 < frequency < 510:
            tone = "agent"
            text = "I am furious. I hate this terrible and awful experience."
        elif 740 < frequency < 1040:
            tone = "customer"
            text = "The independent customer is still on the call."
        else:
            continue
        frames[tone] = frames.get(tone, 0) + 1
        if frames[tone] < 6 or tone in heard:
            continue
        heard.add(tone)
        at = datetime.now(timezone.utc)
        await provider.transcript_bus.publish(TranscriptEvent(
            call_id=provider._call_id, turn_id=len(heard), speaker="customer", text=text,
            is_final=True, confidence=1, timestamp_start=at, timestamp_end=at,
        ))


async def start_offline(provider):
    provider._stop_event.clear()
    provider._run_task = asyncio.create_task(consume_tones(provider))


DeepgramStreamingSttProvider.start = start_offline
uvicorn.run(app, host="127.0.0.1", port=18081)
