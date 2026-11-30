# Audit remediation checklist

The release unit is one isolated BPO installation using the existing WebRTC workflow. Phone campaign dispatch is excluded from this change. The SRS references below refer to `EchoAI_SRS_Final-2.docx`.

| Audit | Requirement and code boundary | Dependency or acceptance gate |
| --- | --- | --- |
| C1 | LI-5, CO-6, M2 FR-2. Phone dialing and batch dispatch. | Explicitly excluded. Do not run a dialer or message provider. |
| C2, H2 | Module 1, M1 and SEC-1–3. Auth configuration, bootstrap, sessions and account management. | Production rejects development configuration. Credential distribution and TLS are deployment tasks. |
| H1, H7 | Table 4, M3 FR-3, REL-1–3 and PER-3. Campaign finalization, post-call jobs and admission. | Exercise media cleanup and job retry with local fixtures. Set and measure rollout capacity separately. |
| H3 | M4 FR-4. Alert ownership, worker audio state and supervisor join. | Test interruption at the worker and browser boundaries. Network and real-media recovery remain staging gates. |
| H4, H5 | Modules 1, 5 and 6. Contact suppression, media authorization and development routes. | Apply before provider work. Persist explicit no-contact requests separately from routine objections. |
| H6, I3 | CO-5, SEC-3, M8 FR-2. Customer data and CSV exports. | Application controls and deployment runbook. Provider retention and production storage protection need operator verification. |
| I1 | M5 FR-3–4. Funnel and score semantics. | Clearly label current CRM state within the selected call cohort. Historical as-of reporting needs a separate metric contract. |
| I2 | M2 FR-3 and M4 FR-1. History filters and live supervisor preferences. | Verify the routed controls and preserve the required five-second live cadence. |
| I4 | CO-1, REL-1–3 and PER-1–3. Readiness, CI, DB upgrades and recovery. | Use offline fixtures. Hosted load, restore and fault drills remain release gates. |

## Verification

- The backend suite covers browser and bearer sessions, expired and revoked logins, recovery-code replay, opt-outs, upload checks before transcription, staged handoff, filtered exports, and call-stop cleanup. The worker suite simulates supervisor presence and rollback to the previous audio input.
- To repeat the local browser acceptance check without making provider requests, use a fresh temporary SQLite database named `echoai-module8-e2e.db`. Set `DATABASE_URL` to that database and `PYTHONPATH` to the backend directory, then run `python tools/verify_offline.py tools.seed_module8_e2e` and save its output as `echoai-module8-fixture.json` in the fixture directory. Run `python tools/verify_offline.py tools.serve_audit_fixture` in the same environment. Use the Node version and browser dependency described in [Module 8 acceptance](MODULE_8_ACCEPTANCE.md).
- Build Next.js with `ECHOAI_BACKEND_ORIGIN=http://127.0.0.1:18000` and run it on localhost port 13000. With `ECHOAI_FIXTURE_DIR` pointing to the fixture directory, run `node tools/module8-e2e.mjs`. It uses the actual sign-in form and rejects non-loopback browser requests. This uses synthetic transcripts and a deterministic analysis provider, not a live media room.

## Deployment and recovery

- Use a separate database, internal voice credential, and LiveKit project per installation. Account roles govern use inside one organization; they do not provide tenant isolation.
- Set `ECHOAI_ENV=production` on both Python processes. Set a strong `SECRET_KEY`, explicit HTTPS `CORS_ORIGINS`, and a distinct `ECHOAI_INTERNAL_VOICE_SECRET` when installing the managed voice worker. Keep the worker and backend off public interfaces. Limit request bodies at the reverse proxy before they reach multipart parsing.
- Browser API requests are same-origin by default. If Next.js runs on a different host from FastAPI, set `ECHOAI_BACKEND_ORIGIN` at frontend build time to the private FastAPI origin.
- From `echoai-backend`, run `python provision_admin.py <email>` against the explicitly selected database. Use its `--unlock` option for break-glass recovery. Deliver staff recovery codes only after verifying identity using the organization's approved channel. The app does not send them.
- Use `/api/health` for liveness and `/api/ready` for the database and the configured worker's authenticated capability endpoint. A ready response is not a check of a voice room, cloud provider, or capacity. Drain active calls before updating the worker and backend together.
- Back up the database to encrypted, access-controlled storage before deployment. Use SQLite's online backup API or an operationally consistent snapshot; do not copy only a live database file while its write-ahead log is active. Restore to an isolated environment, run `PRAGMA integrity_check`, and check sample retained calls and follow-ups before switching traffic. Record restore times and rehearse rollback.
- Get approval for contact, transcript, export, and backup retention before onboarding customer data. Review provider retention and use only restricted export destinations. Infrastructure protections, retention/redaction policy, and production restore drills are not verified by this repository.

## Open release gates

- Run a real LiveKit handoff, reconnect, and interruption drill with consenting test participants. Existing LiveKit grants are short-lived but connected former participants are not forcibly evicted. Verify provider-side permission revocation before a production handoff can be considered isolated from the former participant.
- Add migration-controlled schema changes and foreign keys only after inspecting a restore for orphaned records and documenting delete/retention semantics. Today's upgrading path is additive and SQLite-specific.
- Exercise representative load and provider outages with staging-only data. Establish working limits and time-to-recovery before committing to production SLAs.
- Historical CRM snapshots and causal objection resolution are not inferred from the current funnel or conversion reports.
