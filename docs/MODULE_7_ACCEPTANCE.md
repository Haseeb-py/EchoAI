# Module 7 scoring and analytics

Scope comes from SRS section 1.7 and Mockup M5 in `EchoAI_SRS_Final-2.docx`. The call-end response and Mockup M6 lead-score display also cross-reference the scoring feature.

## Scoring contract

`lead-rules-v1` uses the most recent finished call with persisted intelligence or a recorded outcome. Leads without that evidence remain unscored. Scores are calculated when calls finish and can be recalculated on demand. A snapshot records the call, contributing factors, calculation time, rule version, source, and actor when known. The API returns the latest 50 snapshots. The existing startup migration creates the new `lead_scores` table. Legacy scores without a snapshot appear as unscored and can be recalculated from retained evidence.

| Factor | Points |
| --- | --- |
| Baseline | 40 |
| Sentiment | Mean customer-turn sentiment multiplied by 20 and rounded |
| Intent | Purchase interest +15, opt-out −25 with priority |
| Buying signal | Commitment +20, interest +8 |
| Objections | −5 per objection turn, capped at −15 |
| Outcome | Conversion +25 or loss −25 |
| Recency | −5 per full week at calculation time, capped at −20 |

Missing factors contribute zero. Scores are bounded to 0–100 and the explanation includes any bounds adjustment. The score is a prioritization index. Score overrides are disabled.

## Analytics contract

- Inclusive UTC dates filter calls by start date. All accepted calls count toward volume. Completed and disconnected calls count as handled. Conversion rate uses converted handled calls divided by handled calls.
- Sentiment is the average of persisted customer-turn scores per call, grouped as positive at 0.2 or above, negative at −0.2 or below, neutral in between, or unknown if no result exists.
- Each sentiment percentage divides its call count by all calls in the selected date and campaign cohort, including unknown. Daily shares use all calls on that UTC day. Empty days have no percentage. Displayed shares are rounded to one decimal and may total 99.9% or 100.1%. The dashboard offers separate daily call-volume and sentiment-share views.
- The funnel counts each lead with a call in the date range once. Conversion and loss come from the selected calls' outcomes. Qualified and nurture use the current CRM disposition. The remaining leads are contacted.
- Objection success is the conversion rate among finished calls with that category. A category counts once per call.
- Agent and campaign averages use the current calculated score of each distinct scored lead in the group.
- Administrators and supervisors can view aggregate analytics. Agents can read and recalculate their assigned lead scores. Both dashboards poll every five seconds and share the date and campaign filters.

## Reproduce the browser acceptance test

From the repository root, install Playwright Core for the Edge-only test and seed the isolated database.

```powershell
npm install --prefix "$env:TEMP\echoai-module7-browser" playwright-core
$env:DATABASE_URL = 'sqlite:///' + ($env:TEMP -replace '\\', '/') + '/echoai-module7-e2e.db'
$env:PYTHONPATH = Join-Path (Get-Location) 'echoai-backend'
& .\echoai-backend\.venv\Scripts\python.exe .\tools\seed_module7_e2e.py |
  Set-Content -Encoding ascii "$env:TEMP\echoai-module7-fixture.json"
```

Start the backend on port 18000 with the same `DATABASE_URL` and `CORS_ORIGINS=http://localhost:13000`. Start Next.js on port 13000 with `ECHOAI_BACKEND_ORIGIN=http://127.0.0.1:18000`. Run `node tools/module7-e2e.mjs` from the repository root. Use a fresh fixture for each run. The test uses real browser and HTTP paths with synthetic calls and persists the turns through the backend.

## Acceptance results

The Edge acceptance run passed against the isolated backend and SQLite database. The full backend suite passed all 76 tests. The Next.js production build passed, including lint and type checks. The browser run log is available in the test host's temporary directory as `echoai-module7-acceptance.log`.

| SRS requirement | Verification |
| --- | --- |
| FE-1 and FE-3, rule-based scoring | Fixed input produced 83 with exact factor values. Bounds and their explanations passed at 0 and 100. A completed call wrote a score snapshot, and recalculation appended another snapshot with the actor ID. Direct score edits and unassigned agent access were rejected. |
| Call-end response and Mockup M6 FR-4, score persistence and display | Completing a call persists the score and its evidence. Edge verified the assigned agent's lead detail and the admin lead score panel show the calculated score and that recalculation history is visible to the assigned agent. |
| FE-2 and M5 FR-1, volume and objections | Edge displayed an empty campaign, then refreshed after calls were persisted. Date and campaign filters, manual refresh, empty results, and an injected server error were exercised. A price objection and conversion appeared in the objection breakdown. |
| M5 FR-2, sentiment proportions | A mixed API fixture produced 40% positive, 20% neutral, 20% negative, and 20% unknown across five calls. The API checks also cover daily shares, an all-unknown day, and empty periods. The browser test checks the denominator and the daily chart mode on the shared dashboard. |
| M5 FR-3, lead funnel | Integration assertions verified the converted cohort count. The browser displayed the funnel after the fixture call finished. |
| M5 FR-4, agent performance | Edge displayed agent and campaign tables, conversion values, and sort controls. API tests verified the agent identity and average lead score. |
