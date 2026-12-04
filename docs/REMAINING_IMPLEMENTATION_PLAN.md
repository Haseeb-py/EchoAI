# EchoAI Module Completion and Production Readiness Plan

## How to use this plan

The official EchoAI scope contains eight modules. This plan follows that exact order.

- **Modules 1–5 are the completed baseline.** Do not reopen them while completing remaining scope unless a defect blocks Module 6, 7, or 8.
- **Complete Modules 6–8 first.** Each task below is independently checkable and names the code area it affects.
- **Only after all eight modules pass their completion checks, begin the production-readiness phase.** That is where security, leaks, resilience, test coverage, dead buttons, deployment, and polish are addressed system-wide.

## Manual walkthrough for Modules 1–8

For a populated presentation, double-click `Start-EchoAI.bat` or `Start-EchoAI-Demo.bat`. Both open the public homepage, where you can choose **Operator Login**. Stop any EchoAI stack already running on ports 3000, 8000, or 8081 first. Look for **Demo workspace** on the homepage and in the admin header. Use `./Start-EchoAI.bat --workspace` to open the regular configured database without fixture data.

The default launcher seeds `echoai-backend/.local-demo/echoai-demo.db` once and reopens it on later launches. It disables cloud voice and AI and never seeds the regular configured database. All roles use the same local workspace. They sign in with their existing development credentials; agent access is still limited to assigned leads and calls. If you need multiple roles open at the same time, use separate browser profiles so one login doesn't replace another. To check startup and populated data without leaving the app running, run `./Start-EchoAI-Demo.bat --check --no-browser`.

| Local login | Local password | Start here |
| --- | --- | --- |
| `agent@echoai.com` | `AgentPass123` | Agent Dashboard, Leads, Call History, and due follow-ups. |
| `agent2@echoai.com` | `AgentPass123` | Agent Dashboard and Leads to verify the assignment boundary. |
| `supervisor@echoai.com` | `SupervisorPass123` | Overview, Live Activity, Escalations, Performance, and Leads. |
| `admin@echoai.com` | `AdminPass123` | Campaigns, Analytics, Reports, Users, Security, and Knowledge. |

Demo mode creates 540 synthetic calls and 543 leads across six campaigns (five with history and one draft). Completed calls have transcripts, sentiment and intent timelines, sales signals and objections, prepared summaries, and rule-based lead scores. The fixture also includes pending and completed follow-ups, supervisor alerts and coaching, six scripts and personas, and 12 downloadable campaign- or script-scoped knowledge documents. Check **Admin → Global Analytics** for call activity by sentiment, campaign conversion rates, lead stages, and conversion by objection. All charts use the existing date and campaign filters; conversion is recorded outcomes divided by handled calls, not an ML prediction.

Active fixture calls are simulated database records. They have no LiveKit room, so use the transcript and history views rather than trying to join them. Demo call dates are set at first launch and aren't rewritten later. If older calls fall outside the default 30-day analytics window, widen the date filter to include the dates from Call History.

No environment variable is required to keep the default database. For a separate fresh fixture, set `$env:ECHOAI_DEMO_DATABASE` to a new `echoai-demo.db` path in an existing local directory. To seed without starting the stack, run the command below from `echoai-backend`. Reseeding a supported demo database is a no-op and preserves edits. The seeder refuses non-demo databases, legacy fixtures, and production. If you previously pinned an older demo database, clear the override with `Remove-Item Env:ECHOAI_DEMO_DATABASE` before launching; the old database is not overwritten.

```powershell
.\.venv\Scripts\python.exe -B seed_demo.py --database "C:\path\to\echoai-demo.db"
```

The steps below use the separate **clean** test fixture so you can check actions without relying on seeded history.

Start in the repository folder on Windows with Node.js 22+ and installed Python environments. Use Python 3.11 or 3.12 for a new VoicePipeline environment, as declared by its package.

```powershell
.\Start-EchoAI.bat --check
.\Start-EchoAI.bat --offline
```

The first command checks the three services and actual same-origin sign-in, then shuts them down. The second opens [the public homepage](http://127.0.0.1:3000/) and keeps the services running. Choose **Operator Login**. Each offline run creates a fresh temporary SQLite database and disables cloud voice and AI. Leave the launcher open and use separate browser profiles for each role so their cookies do not overwrite one another.

| Role | Offline fixture email | Password |
| --- | --- | --- |
| Admin | `admin@echoai.com` | `AdminPass123` |
| Supervisor | `supervisor@echoai.com` | `SupervisorPass123` |
| Agent | `agent@echoai.com` | `AgentPass123` |

Do not use these accounts or real customer data outside the offline fixture. Use `example.com` addresses for leads. If the browser does not open, use the URL printed by the launcher. If a port is already in use, close the existing development stack. The launcher does not replace it. Stop your run with Ctrl+C.

| Module | Perform | Pass when |
| --- | --- | --- |
| **1. Security and access** | Sign in under each role. As admin, create a second temporary agent via **Users**. As the first agent, try opening `/admin/users` and another agent's lead URL. On the temporary account, try five bad passwords, then the correct one. As admin, restore it to Active, issue a reset code, and redeem it through **Recover**. Try the same code twice. | Roles land on the right dashboards, restricted pages do not expose data, the account locks, the recovered password works, the code cannot be reused, and a browser session from before the reset no longer authorizes requests. |
| **2. Scripts, personas, campaigns** | In **Admin → Campaigns**, create an `Acceptance Demo` draft. Try to activate before setup. Open setup, enter product, goal, and audience, create a persona, and add a sales script with an opening, a discovery question, and a closing. Save, reload, and activate. Create a synthetic lead and assign it to the first agent. | Incomplete activation is blocked. Setup survives reload. The active campaign appears for the assigned agent. Activated script and persona settings are locked for that campaign. |
| **3. Call lifecycle** | As that agent, open the assigned lead, launch it in the Voice Lab, and choose **Start Temporary Call**. Try to start another call for the same lead while it is active. Use the scripted customer turns below. Refresh before ending to check active-call recovery. | Only one active call exists for that lead, the original call is recovered, and the accepted turns appear in the transcript. This offline check does not cover microphone, playback, or streaming. |
| **4. Cognitive intelligence** | Submit one positive turn, then a clearly negative or angry turn. Open the same call from supervisor Live Activity or agent Call History. Compare the intelligence timeline against the transcript. | Each finalized utterance has its own sentiment and intent evidence. Call-level intelligence persists after completion and reload. Do not treat rule outputs as proof of real-world accuracy. |
| **5. Sales and objections** | Before placing the test call, save approved price-objection guidance in Setup and add a relevant campaign knowledge entry. Submit “That is too expensive for our budget.” Then submit “I’m ready to proceed. What are the next steps?” | The call records a price objection with relevant guidance, then a buying signal. For the offline path, check the persisted sales timeline or turn response. Judge the spoken reply only in the live-media check. |
| **6. Escalations** | In another profile, keep **Supervisor → Escalations** open. Send “I want to speak with a supervisor.” Open the call cockpit, acknowledge the alert, send private guidance, then resolve with a note. Use a second call for the test-mic drill below. | The alert appears without a manual refresh, actions persist after reload, and the assigned agent can retrieve the private guidance. Escalation alone never transfers a call. Without a live room, takeover must not succeed. |
| **7. Scoring and analytics** | Finish that call using a simulated outcome as described below. Open its lead score as the assigned agent. In **Admin → Analytics** and **Supervisor → Performance**, choose the campaign and today's UTC date range, then choose a non-matching range. | A finished call automatically yields a score between 0 and 100 with contributing factors and history. There is no manual recalculation button. Charts and counts change with the cohort, and the non-matching range is empty. |
| **8. CRM and follow-ups** | Find the lead by name and contact, then filter by score temperature. Open the interaction and compare its transcript, summary, and details. Schedule a suggestion or create a follow-up due in about one minute. Check the due reminder as the assigned agent, complete it as supervisor, then refresh. As admin, export the campaign's date-filtered CSV. | Search and filters match the saved lead. The task appears when due, disappears from pending after completion, and remains in history with the completing user. The export contains only matching records. |

### Simulating a call without provider charges

Use [FastAPI Swagger](http://127.0.0.1:8000/docs) with the offline launcher. Run `POST /api/auth/login` using the fixture agent's email and password. Click **Authorize**, enter the returned `access_token`, and never put that token in screenshots. Find the active call and campaign IDs with `GET /api/calls?status_filter=active`. Submit this body with the actual campaign ID to `POST /api/calls/{call_id}/turns`. Start sequence at 0 and increase by one for each new customer turn.

```json
{"campaign_id":"CAMPAIGN_ID","sequence":0,"speaker":"customer","transcript":"That is too expensive for our budget.","is_final":true}
```

While the call is active, the assigned agent can verify private coaching offline with `GET /api/calls/{call_id}/supervisor-messages`. The in-call coaching panel requires a connected media session.

Before ending, use `GET /api/calls/{call_id}` to inspect the transcript, `intelligence_timeline`, and `sales_timeline`. For the fixture finish, post the following to `POST /api/calls/{call_id}/complete`. **This is a simulated post-call result**, not a test of AI generation. The text box in the Voice Lab uses the cloud adapter even when typing, so use the API above for offline turns.

```json
{
  "outcome": "follow_up",
  "summary": "Synthetic prospect requested a reporting plan.",
  "analysis": {
    "overall_sentiment": "positive",
    "extracted_lead_details": {
      "contact_details": ["prospect@example.com"],
      "stated_needs": ["Reporting for a twelve-person team"]
    }
  },
  "follow_up_recommendation": "Prepare a draft reporting plan."
}
```

Two useful negative checks: on a new synthetic lead submit “Please don’t call me again,” finish the call, then try starting another call on a lead with the same contact. Expect it to be blocked. Complete a campaign with an active fixture call and verify the record is retained as `stopped` and the campaign cannot start another call.

### Live-media gate, only with an approved test account

The offline run cannot prove WebRTC audio or generated summaries. Only run this stage when your team has approved the LiveKit, speech, and AI environment and any usage charges. Use consenting test participants and synthetic contacts. Do not enable or use phone dialing or outbound messaging.

1. Use the normal launcher with your local test configuration and a disposable database. For backend and worker, set the same private `ECHOAI_INTERNAL_VOICE_SECRET`. Sign in as the assigned agent and supervisor in separate profiles.
2. On an active available call, click **Connect audio**, grant mic access, and speak the objection and escalation phrases. Check a finalized transcript, audible AI response, and automatic alert. Try **Mute**, **Hold**, **Resume**, **Listen live**, and private guidance. The observer cannot speak and the guidance is only shown to the assigned agent.
3. Click **Takeover** but do not join yet. The agent must retain control. On one attempt deny the supervisor mic and check that ownership does not transfer. Then retry, choose **Join takeover**, and confirm the supervisor takes control only after media connects. Use the separate customer leg described in [Module 6 acceptance](MODULE_6_ACCEPTANCE.md) to verify both directions of human audio. Two dashboard tabs alone cannot prove that.
4. Check the agent mic disconnects, cannot end the supervisor's call, and the worker still transcribes the independent customer without generating further AI replies. End from the supervisor cockpit, resolve with a note, and verify retained history. Check AI summary generation on a separate normal completed call. Record real reconnect and former-participant room revocation as separate checks.

Record **Pass**, **Fail**, or **Blocked** for each module with role, call ID, expected result, and a screenshot or log line. Keep the live-media gate marked **Blocked** if it was skipped. The offline PASS does not close it.

## Module baseline — completed scope (Modules 1–5)

| Module | Scope | Current baseline | Rule for this plan |
|---|---|---|---|
| 1 | Security and Access Control | Authentication, JWT, RBAC, account status, middleware, and admin user management are implemented. | Fix only blockers found while completing Modules 6–8. |
| 2 | Script and Persona Setup | Script/persona/campaign CRUD, validation, activation, and snapshots are implemented. | Fix only blockers found while completing Modules 6–8. |
| 3 | Voice-Enabled Conversational Interface | Call state and script flow are implemented; the continuous production voice transport must be treated as the integration dependency for downstream modules. | Use the existing `VoicePipeline` and `voice_sessions` contract; do not redesign Module 3 while completing Modules 6–8. |
| 4 | Cognitive Intelligence and Emotion Engine | Intelligence persistence and aggregation exist. | Use its outputs as the input to escalation and analytics. |
| 5 | Dynamic Sales and Objection Handling Agent | Objection/knowledge logic and sales intelligence exist. | Use its outputs in live escalation, scoring, analytics, and CRM workflows. |

## Module 6 — Intelligent Escalation and Supervisor Alerts

**Goal:** a negative/high-risk live call reliably creates an actionable alert; supervisors can see it, take over, resolve it, and leave an auditable outcome.

- [x] **Define and centralize escalation rules** — Review `echoai-backend/app/services/cognitive_intelligence.py`, `echoai-backend/app/services/sales_intelligence.py`, and `echoai-backend/app/api/routes/operations.py`; document the exact sentiment, toxicity, objection, and explicit-request conditions that create an alert.\
  **Outcome:** escalation is deterministic rather than dependent on scattered UI or route behavior.\
  **Verify:** fixture calls at/below/above each threshold produce the documented alert result.

- [x] **Connect live Module 3 events to Module 6 alerts** — Complete the worker-to-backend path in `VoicePipeline/src/echoai_voice` and `echoai-backend/app/api/routes/voice_sessions.py` so finalized live turns trigger the same persisted intelligence and escalation evaluation as text/demo calls.\
  **Depends on:** active Module 3 voice session.\
  **Outcome:** real streamed calls produce `escalation_alerts` records without manual refresh or manual creation.\
  **Verify:** one real/test LiveKit call with a negative trigger appears in `/supervisor/alerts`.

- [x] **Finish supervisor takeover behavior** — Wire the takeover action in `src/components/supervisor/EscalationsPage.tsx`, `CallCockpitPage.tsx`, and `PersistedSupervisorCallCockpitPage.tsx` to a clear live-call transport behavior: ownership/state changes, agent/worker notification, and safe audio/session handling.\
  **Outcome:** “Takeover” is an operational action, not only a persisted status.\
  **Verify:** a supervisor takes over a live test call; the agent and supervisor screens show the same state and the audit record is present.

- [x] **Add Module 6 end-to-end tests** — Extend `echoai-backend/tests/test_operational_workflows.py` and add browser-level coverage for alert creation, acknowledgement, takeover, resolution, and unauthorized access.\
  **Outcome:** no escalation action silently fails or bypasses roles.\
  **Verify:** tests cover agent, supervisor, and admin roles and pass from a clean environment.

- [x] **Define Module 6 completion evidence** — Add a short test record under `docs/` with screenshots/log references for trigger, alert display, takeover, resolution, and audit trail.\
  **Outcome:** the module is demonstrably complete for review/viva.\
  **Verify:** each acceptance step is repeatable by another team member.

## Module 7 — Predictive Lead Scoring and Analytics

**Goal:** scores and analytics are calculated from persisted call data, explainable, role-appropriate, and not editable as arbitrary UI values.

- [x] **Specify the scoring contract** — Create `echoai-backend/app/services/lead_scoring.py` and corresponding schemas/tests. Define the 0–100 calculation using persisted Module 4 sentiment/intent, Module 5 objections/buying signals, call outcome, and recency.\
  **Depends on:** persisted Modules 4 and 5 outputs.\
  **Outcome:** a score has a documented formula and reason codes.\
  **Verify:** fixed call fixtures always produce the expected score and explanation.

- [x] **Persist score history and recalculation metadata** — Add model/schema/migration support near `echoai-backend/app/models/operations.py` for score, factors, scored timestamp, model/rule version, and manual override audit if overrides are permitted.\
  **Outcome:** scores are traceable rather than transient or manually altered without history.\
  **Verify:** each recalculation creates or updates a traceable score record.

- [x] **Expose score and analytics APIs** — Add role-protected endpoints in `echoai-backend/app/api/routes/operations.py` for lead score detail, score recalculation, conversion funnel, trend data, objection success rate, and campaign/agent performance.\
  **Outcome:** dashboards consume backend-derived data.\
  **Verify:** agent access is limited to assigned data; supervisor/admin aggregate views are correct.

- [x] **Complete analytics UI integration** — Connect `src/app/admin/analytics/page.tsx`, `src/components/admin/GlobalAnalyticsPage.tsx`, supervisor performance pages, and lead views to the new APIs; show loading, empty, error, and date-range states.\
  **Outcome:** every visible chart/card reflects real persisted data and has no dead filter/control.\
  **Verify:** change the database fixture data and confirm every displayed metric changes consistently.

- [x] **Add Module 7 test and acceptance evidence** — Add unit tests for scoring, API integration tests for RBAC/aggregation, and UI tests for all dashboard controls.\
  **Outcome:** scoring and analytics are reliable and reviewable.\
  **Verify:** test suite proves score accuracy, access boundaries, and chart/filter behavior.

## Module 8 — CRM and Lead Management System

**Goal:** the CRM becomes the authoritative operational record for leads, assignment, calls, summaries, follow-ups, and outcomes.

- [x] **Audit and finalize the lead lifecycle** — Review `echoai-backend/app/models/operations.py`, `echoai-backend/app/api/routes/operations.py`, and `src/components/admin/PersistedOperationsPages.tsx`. Define allowed lead statuses, ownership changes, campaign association, and terminal states.\
  **Outcome:** lead progression is validated by the backend.\
  **Verify:** invalid status transitions return a clear validation error; valid transitions are audited.

- [x] **Implement real follow-up management** — Add models/schemas/routes for follow-up date, owner, priority, status, notes, and completion; surface them in admin, agent, and supervisor lead pages.\
  **Depends on:** finalized lead lifecycle.\
  **Outcome:** follow-up recommendations from completed calls become actionable CRM tasks.\
  **Verify:** completing a call can create a follow-up that is assigned, listed, completed, and retained in history.

- [x] **Link AI call outputs to CRM records** — Ensure `live_call_flow.py`, `cognitive_intelligence.py`, and `sales_intelligence.py` write summaries, extracted lead facts, outcomes, objections, score inputs, and follow-up recommendations to the correct lead/call record.\
  **Outcome:** users do not re-enter data already generated during a call.\
  **Verify:** one completed call appears in the lead detail page with transcript, summary, intelligence, score explanation, and follow-up.

- [x] **Complete lead search, filtering, and assignment controls** — Finish API-backed pagination/filtering/search and assignment in agent/admin CRM screens, including empty/error states and unauthorized assignment prevention.\
  **Outcome:** no visible CRM control is a local-only or dead control.\
  **Verify:** search/filter/assignment persist after refresh and are correctly restricted by role.

- [x] **Add Module 8 test and acceptance evidence** — Add lifecycle, follow-up, assignment, call-linkage, RBAC, and UI interaction tests.\
  **Outcome:** the CRM is complete as a system of record.\
  **Verify:** an end-to-end fixture covers lead creation through follow-up completion.

## Cross-module completion gate — required before polishing

- [ ] **Run one complete business scenario** — Admin configures a campaign; agent starts a voice call; Module 4/5 outputs are stored; Module 6 escalates/takes over if needed; Module 7 scores/updates analytics; Module 8 retains the lead record and follow-up.\
  **Outcome:** all eight modules work as one system.\
  **Verify:** the scenario passes with a saved database and no manual database edits.

- [ ] **Perform a dead-control audit** — For every button, form, navigation item, filter, export, and status indicator under `src/app` and `src/components`, record its backing route/action and add a test or explicitly remove it.\
  **Outcome:** no decorative control is presented as working functionality.\
  **Verify:** the audit checklist maps every control to a successful action, a documented disabled state, or removal.

- [ ] **Freeze module acceptance tests** — Create an acceptance suite/document for Modules 1–8, with a pass/fail result for each module’s official requirements.\
  **Outcome:** “system complete” is a measurable state.\
  **Verify:** all eight module acceptance sections pass before beginning production hardening.

## After all modules are complete — production readiness and perfection phase

### Security and data protection

- [ ] **Remove hardcoded/default secrets and rotate existing values** — Update `.env.example`, `app/core/config.py`, and deployment configuration; enforce secure secret loading and never commit credentials.\
  **Verify:** secret scans find no credentials and production startup rejects defaults.

- [ ] **Harden authentication and sessions** — Move away from JavaScript-readable long-lived token storage where practical; add refresh/revocation strategy, secure cookie settings, login rate limits, password policy, and audit coverage.\
  **Verify:** security tests cover token theft/reuse, expired sessions, locked accounts, and brute-force protection.

- [ ] **Perform authorization and data-isolation testing** — Test every API route and UI screen against agent, supervisor, and admin identities, including direct URL/API access.\
  **Verify:** no role can read or mutate another role’s restricted data.

### Reliability, leak prevention, and observability

- [ ] **Introduce versioned database migrations and backups** — Replace startup schema mutation in `echoai-backend/app/main.py` with Alembic; document backups and restoration.\
  **Verify:** blank, upgraded, backed-up, and restored databases all pass smoke tests.

- [ ] **Eliminate resource leaks** — Test browser media tracks, LiveKit rooms, worker controllers, HTTP clients, database sessions, background polling, event subscriptions, and object URLs through repeated start/end/failure cycles.\
  **Verify:** 50 consecutive call/session cycles leave no growing process, socket, room, or memory count.

- [ ] **Add structured logging, metrics, and alerting** — Instrument API errors, provider failures, voice latency, call lifecycle, escalation events, scoring jobs, and database errors.\
  **Verify:** an induced failure is visible in logs/metrics and triggers the documented operational alert.

- [ ] **Implement resilient external-provider behavior** — Add timeouts, safe retries, circuit breaking/fallback behavior, idempotency, and cleanup for LiveKit, Deepgram, and Groq calls.\
  **Verify:** simulated provider outages do not duplicate turns, expose secrets, or leave calls/CRM records stuck.

### Quality assurance and release

- [ ] **Make automated tests reproducible** — Add tracked backend dev dependencies including `pytest`; add frontend component/E2E tests and run all suites in CI.\
  **Verify:** a clean checkout runs lint, build, backend tests, voice tests, and browser tests without manual fixes.

- [ ] **Perform performance and load testing** — Establish limits for concurrent calls, API throughput, analytics jobs, and database queries; test the stated voice-latency target under realistic network conditions.\
  **Verify:** results meet agreed service-level targets and identify capacity limits.

- [ ] **Complete deployment and operations documentation** — Rewrite the root `README.md` and add staging/production runbooks covering supported Python versions, configuration, migrations, HTTPS, monitoring, backups, rollback, and incident response.\
  **Verify:** a separate developer can deploy staging from the documentation alone.

- [ ] **Conduct final release review** — Run security, dead-control, accessibility, cross-browser, mobile/responsive, failure-recovery, and data-retention checklists.\
  **Verify:** all findings are closed or explicitly accepted with an owner and deadline before release.
