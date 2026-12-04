"""Publish a synthetic customer tone and prove audible supervisor media over local WebRTC."""

import asyncio
from array import array
from math import sin, tau
from os import environ
import sys

from livekit import api, rtc


async def main(call_id):
    url = environ["LIVEKIT_URL"]
    if url != "ws://127.0.0.1:17880":
        raise RuntimeError("This test requires a loopback LiveKit server")
    token = (api.AccessToken(environ["LIVEKIT_API_KEY"], environ["LIVEKIT_API_SECRET"])
             .with_identity(f"echoai-customer-{call_id}")
             .with_grants(api.VideoGrants(room_join=True, room=f"echoai-call-{call_id}")).to_jwt())
    room = rtc.Room()
    source = rtc.AudioSource(48000, 1)
    heard = asyncio.Event()
    tasks = []

    async def listen(track):
        stream = rtc.AudioStream(track)
        try:
            async for packet in stream:
                if max(map(abs, packet.frame.data), default=0) > 300:
                    heard.set()
                    break
        finally:
            await stream.aclose()

    @room.on("track_subscribed")
    def subscribed(track, _publication, participant):
        if isinstance(track, rtc.RemoteAudioTrack) and participant.identity.startswith("echoai-supervisor-"):
            tasks.append(asyncio.create_task(listen(track)))

    try:
        await room.connect(url, token)
        await room.local_participant.publish_track(
            rtc.LocalAudioTrack.create_audio_track("synthetic customer", source),
            rtc.TrackPublishOptions(source=rtc.TrackSource.SOURCE_MICROPHONE),
        )
        index = 0
        for _ in range(240):
            samples = array("h", (int(8000 * sin(tau * 880 * i / 48000)) for i in range(index, index + 960)))
            index += 960
            await source.capture_frame(rtc.AudioFrame(samples.tobytes(), 48000, 1, 960))
        await source.wait_for_playout()
        await heard.wait()
        print("PASS independent customer received audible supervisor audio.")
    finally:
        await room.disconnect()
        for task in tasks:
            task.cancel()
        await asyncio.gather(*tasks, return_exceptions=True)
        await source.aclose()


asyncio.run(asyncio.wait_for(main(sys.argv[1]), 35))
