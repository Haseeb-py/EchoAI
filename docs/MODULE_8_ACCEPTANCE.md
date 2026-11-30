# Module 8 CRM acceptance

Scope comes from section 1.7 and mockups M6 and M8 in `EchoAI_SRS_Final-2.docx`.

| Requirement | Implementation and check |
| --- | --- |
| FE-1, automatic lead information extraction | Post-call analysis persists structured lead facts on the linked call. Explicit customer email and phone text can also be extracted from the transcript. The CRM displays sourced facts per interaction alongside the existing lead contact. |
| FE-2, AI summaries with next actions | Intentional completion uses the configured analyzer. Confirmed disconnects enqueue the same analysis in the transaction that closes the call, and the backend drains the persisted queue. Summaries, key points, next actions, and recommendations are stored with the call. Calls disconnected before any speech is captured receive a factual no-transcript summary. Provider failure preserves the interaction and exposes a retry to authorized staff. |
| FE-3 and M6 FR-6, follow-ups | A call recommendation can create a single unscheduled suggestion. Staff can schedule it or create a separate task with date, time, note, and priority. The task inherits the lead owner. The CRM inbox refreshes every ten seconds and shows due tasks. Completion and cancellation retain attribution and history. |
| M6 FR-1 through FR-3, directory | The server paginates leads, sorts by latest interaction, searches name or contact, and filters by score temperature. Hot is 70–100, warm is 40–69, cold is 0–39. Leads without a computed score use a separate unscored filter. |
| M6 FR-4 and FR-5, disposition and summary | Authorized staff may move leads through new, qualified, follow-up, converted, or lost. Converted and lost are terminal. Campaign assignment remains fixed. Admins can reassign the agent, which moves pending tasks owned by the former agent. The backend audits status and ownership changes. |
| M8 FR-1 through FR-5, detail | Open lead pages refresh from the server every five seconds, including the score and expanded transcripts. The browser confirmed that a supervisor's status change and the disconnected call's AI output appeared without a manual refresh, and that the unsaved follow-up draft remained intact. Agents can see only their assigned lead details. |

Reminders are delivered in the EchoAI CRM inbox. A suggestion needs an explicit date and time before it becomes a reminder. Existing SQLite databases gain the follow-up columns and lead activity table when the backend starts.

## Reproduce the browser run

Use the configured Groq account for the synthetic call analysis. Run the following from the repository root.

```powershell
npm install --prefix "$env:TEMP\echoai-module8-browser" playwright-core
$env:DATABASE_URL = 'sqlite:///' + ($env:TEMP -replace '\\', '/') + '/echoai-module8-e2e.db'
$env:PYTHONPATH = Join-Path (Get-Location) 'echoai-backend'
& .\echoai-backend\.venv\Scripts\python.exe .\tools\seed_module8_e2e.py |
  Set-Content -Encoding ascii "$env:TEMP\echoai-module8-fixture.json"
```

Start the backend on port 18000 with the same database URL, `CORS_ORIGINS=http://localhost:13000`, and an empty `VOICE_WORKER_URL`. Start Next.js on port 13000 with `ECHOAI_BACKEND_ORIGIN=http://127.0.0.1:18000`. Run `node tools/module8-e2e.mjs`. The browser uses Microsoft Edge and a synthetic transcript, then ends the call through the voice disconnect endpoint. Seed a fresh fixture for each run.

## Recorded results

- All 79 backend tests and 21 voice-worker tests passed. The added coverage verifies authenticated disconnect reporting, duplicate and stale-session handling, and durable analysis tied to the original interaction.
- The browser run passed from UI lead creation through scheduled reminder delivery and supervisor completion. It used the configured Groq provider to generate a summary and follow-up recommendation after disconnect, and checked live refresh and draft preservation. The local phone-search request took 22 ms in that fixture.
- A legacy SQLite follow-up row survived the startup migration. Its original note and state were retained and the new default priority was available.
- The browser log is available in the test host's temporary directory as `echoai-module8-acceptance.log`.
- The Next.js production build passed, including lint and type checks.
