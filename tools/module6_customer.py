"""Exercise the trusted customer leg with real LiveKit media and synthetic speech."""

import asyncio
import os
from pathlib import Path
import sys
import wave

from livekit import api, rtc
from echoai_voice.config.settings import get_settings


async def main(call_id):
    settings = get_settings()
    grants = api.VideoGrants(room_join=True, room=f"echoai-call-{call_id}")
    token = (api.AccessToken(settings.livekit_api_key, settings.livekit_api_secret)
             .with_identity(f"echoai-customer-{call_id}").with_grants(grants).to_jwt())
    room = rtc.Room()
    source = rtc.AudioSource(48000, 1)
    heard_supervisor = asyncio.Event()
    tasks = set()

    async def listen(track):
        stream = rtc.AudioStream(track)
        try:
            async for item in stream:
                if max(map(abs, item.frame.data), default=0) > 100:
                    heard_supervisor.set()
                    return
        finally:
            await stream.aclose()

    @room.on("track_subscribed")
    def subscribed(track, _, participant):
        if isinstance(track, rtc.RemoteAudioTrack) and participant.identity.startswith("echoai-supervisor-"):
            task = asyncio.create_task(listen(track))
            tasks.add(task)
            task.add_done_callback(tasks.discard)

    try:
        await room.connect(settings.livekit_url, token)
        track = rtc.LocalAudioTrack.create_audio_track("customer-mic", source)
        await room.local_participant.publish_track(track, rtc.TrackPublishOptions(source=rtc.TrackSource.SOURCE_MICROPHONE))
        with wave.open(str(Path(os.environ["TEMP"]) / "echoai-module6-customer.wav"), "rb") as audio:
            assert (audio.getframerate(), audio.getnchannels(), audio.getsampwidth()) == (48000, 1, 2)
            while pcm := audio.readframes(960):
                await source.capture_frame(rtc.AudioFrame(pcm, 48000, 1, len(pcm) // 2))
        await source.wait_for_playout()
        await asyncio.wait_for(heard_supervisor.wait(), 15)
        print("PASS independent customer received audible supervisor audio")
    finally:
        await room.disconnect()
        for task in tuple(tasks):
            task.cancel()
        await asyncio.gather(*tasks, return_exceptions=True)
        await source.aclose()


asyncio.run(asyncio.wait_for(main(sys.argv[1]), 45))
