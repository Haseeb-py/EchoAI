# Module 6 acceptance test

Scope comes from section 1.6 and mockup M4 of `EchoAI_SRS_Final-2.docx`. The implementation plan also requires an audit trail and role-based access checks.

| Requirement | Acceptance check |
| --- | --- |
| FE-1 automatic escalation | Play prerecorded high-risk speech through the agent browser microphone into LiveKit. Deepgram finalizes a turn and the backend creates a single rule-generated alert. Backend tests cover sentiment thresholds and additional trigger rules. |
| FE-2 flag delivery | Open the supervisor alert feed before the call and wait for the new call's alert without clicking refresh. |
| FE-3, FR-4 takeover | Acknowledge and take over from the call cockpit. Join the room from the supervisor browser, verify the former agent disconnects and cannot end the call, confirm a separate customer receives audible supervisor speech, and verify the worker continues persisting customer transcripts without generating further AI replies. |
| FR-1 active calls | Check the live activity view for the test call's agent name and sentiment. The implementation polls every five seconds and orders measured sentiment from most negative to most positive. |
| FR-2 monitor | Open the call from the live activity view, check its transcript, and confirm that the listen-only browser receives audio RTP. |
| FR-3 whisper | Send text in the cockpit, check it appears in the assigned agent's panel, and verify the endpoint rejects anonymous users, another agent, a supervisor, and an admin. |
| Audit and roles | Resolve with a note, check the audit from an admin browser, verify the recorded actor for the three actions, and end the transferred call from the supervisor cockpit. An agent cannot open supervisor pages, access alerts, observe a room, or take over. |

## Run on Windows

Use the repository's configured LiveKit and Deepgram accounts and installed project dependencies. The test sends only synthetic speech and creates a dedicated SQLite fixture database in the Windows temporary directory.

Start the backend in its own PowerShell terminal from `echoai-backend`.

```powershell
$env:DATABASE_URL = 'sqlite:///' + ($env:TEMP -replace '\\', '/') + '/echoai-module6-e2e.db'
$env:VOICE_WORKER_URL = 'http://127.0.0.1:18081'
$env:CORS_ORIGINS = 'http://localhost:13000'
& .\.venv\Scripts\python.exe -m uvicorn app.main:app --port 18000
```

Start the worker from `VoicePipeline`.

```powershell
$env:ECHOAI_BACKEND_URL = 'http://127.0.0.1:18000'
& .\.venv\Scripts\python.exe -m uvicorn echoai_voice.ui.server:app --port 18081
```

Start Next.js from the repository root.

```powershell
$env:ECHOAI_BACKEND_ORIGIN = 'http://127.0.0.1:18000'
node node_modules/next/dist/bin/next dev --hostname localhost --port 13000
```

With those processes running, prepare the fixtures and run the browser script from the root. The script uses Microsoft Edge with a prerecorded microphone feed. The independent customer joins the same LiveKit room through the Python RTC SDK.

```powershell
npm install --prefix "$env:TEMP\echoai-module6-browser" playwright-core
& .\tools\prepare-module6-e2e.ps1
node tools/module6-e2e.mjs
```

The script writes `alert.png`, `takeover.png`, and `audit.png` under `%TEMP%\echoai-module6-evidence` and prints each verified step. The test exercises the LiveKit customer leg over WebRTC. It does not dial a PSTN number.

## Recorded result

The 2026-11-29 live run passed in Microsoft Edge against the configured LiveKit and Deepgram services. It verified alert delivery without refresh, sentiment ordering, observer RTP, private guidance, mute and hold, supervisor playback and publishing, audible supervisor speech at the customer, continued customer transcription without AI replies, resolution and actor attribution, and supervisor termination of the live session.

Supporting checks passed with 71 backend tests, 20 voice-worker tests, and a standalone TypeScript check. The live run log and screenshots are in the acceptance evidence directory above.

## No-charge handoff regression

The loopback fixture uses two tabs in one browser profile: the agent uses `127.0.0.1:13000` and the supervisor uses `localhost:13000`. It sends actual WebRTC audio through a local LiveKit server. The two synthetic audio cues produce deterministic test transcripts; Deepgram, Groq, telephony, and hosted LiveKit are not used.

To reproduce, use a disposable folder and fixture-only credentials. Start local LiveKit on `127.0.0.1:17880` (RTC/TCP 17881 and RTC/UDP 17882), then start the backend on 18000, `tools/module6_local_voice_worker.py` with the worker Python on 18081, and Next.js on 13000. Point Next to `ECHOAI_BACKEND_ORIGIN=http://127.0.0.1:18000`. Configure both services with the same local LiveKit key and secret and the same internal secret. Set the worker's `LIVEKIT_URL=ws://127.0.0.1:17880`, `ECHOAI_BACKEND_URL=http://127.0.0.1:18000`, and both provider keys to `mock-key`. Point the backend's `VOICE_WORKER_URL` at port 18081, disable dotenv loading, and leave its provider keys unset.

Seed `tools/seed_module6_e2e.py` with `PYTHONPATH` set to the backend directory and `DATABASE_URL` pointing to an isolated `echoai-module6-e2e.db`. Save the seed output as `fixture.json` in that folder. Set `ECHOAI_MODULE6_FIXTURE_DIR` to the folder and `ECHOAI_PLAYWRIGHT_PREFIX` to a directory with Playwright Core installed. In the same shell, export the local LiveKit URL and fixture credentials and run `node tools/module6_local_e2e.mjs`. Seed a new fixture before repeating the run.

The December 3, 2026 local run passed threshold-to-alert delivery in both browser tabs, listening and private coaching, mute and hold controls, failed confirmation before joining, recovery after denied supervisor microphone access, and successful retry. It verified non-silent audio in both directions after takeover, continued customer transcription without an AI reply, resolution history, and supervisor termination. The test used real WebRTC and fixture speech providers; it did not certify a hosted speech or production deployment.
