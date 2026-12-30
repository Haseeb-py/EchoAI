# SynchTravel independent Loom demo

Use `synchtravel-loom-script.json` as a JSON upload. Confirm the opening node and global conversation rules appear in the editor. Assign your existing published SynchTravel product knowledge to the same campaign, choose a persona and assign a test lead. Pause/reactivate or create a new draft if the existing frozen configuration contains the default script. Historical snapshots are not overwritten.

Stop the old launcher; restart both backend and voice worker from this revision (`Start-EchoAI.bat --workspace`). Verify readiness before starting a call. The updated worker capability rejects the previous worker contract rather than silently using an old process.

Suggested conversation:
1. We receive around 500 enquiries per month and prepare quotations manually. How can SynchTravel help?
2. Does it support multiple flight and hotel suppliers?
3. That sounds useful, but I'm concerned it might be too expensive for my agency.
4. I'm interested in a demo tomorrow.
5. I'd like to speak to a human representative about pricing.

Verify the exact greeting, direct answers, persistent transcript, price objection and buying signals, actual escalation event, lead scoring, and post-call summary after completing the call. Do not claim real transfers, appointments or production concurrency without evidence. A post-call job may be pending or unavailable if the provider fails; the existing retry behaviour was not changed.

Offline checks:
- VoicePipeline: `python -B -m unittest discover -s VoicePipeline/tests` (with VoicePipeline installed).
- Backend: `cd echoai-backend; python -B ../tools/verify_offline.py unittest discover -s tests`.
- Frontend: `node --experimental-strip-types --test tools/test-voice-events.mjs`.
- CI also runs lint and build.

Live providers and microphone require the configured local workspace. No provider credentials are included in this branch.
