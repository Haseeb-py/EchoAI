# EchoAI testing and evaluation audit

Audit date: 2026-12-09. This report separates fresh executions from source-code assertions and from documentation-only/recorded acceptance claims.

## Fresh execution in this audit

| Suite | Command | Isolation | Fresh result |
|---|---|---|---|
| Backend automated suite | `echoai-backend\.venv\Scripts\python.exe -m unittest discover -s echoai-backend\tests -q` with `PYTHONPATH=echoai-backend` | Tests create temporary SQLite databases or use test fixtures; no demo/production database was selected. | **95/95 passed**. A deliberate mocked cognitive-inference failure is logged by its resilience test. |
| VoicePipeline suite | `VoicePipeline\.venv\Scripts\python.exe -m unittest discover -s VoicePipeline\tests -q` with `PYTHONPATH=VoicePipeline\src` | Mocked provider/session behaviour; no external call was intentionally made. | **25/25 passed**. Warnings are emitted by deliberate failure/recovery tests. |
| Frontend event unit test | `node --test tools\test-voice-events.mjs` | Pure local state test | **2/2 passed**. Node reports a non-failing module-type warning. |
| Preliminary Modules 4–6 evaluation | `echoai-backend\.venv\Scripts\python.exe evaluation\preliminary_synthetic_2026-12-09\run_evaluation.py` | No database connection; direct deterministic function calls | **Completed; 60 fixed synthetic examples per module.** Results below and in `results/metrics.json`. |

The Module 6–8 Playwright browser runners were **not re-run in this audit**: they need separately started HTTP processes, a fresh fixture database and, for the hosted path, configured external services. Their repository documentation records prior runs, but the prior temporary browser logs/screenshots are not versioned in this repository. They must not be described as a fresh run on 2026-12-09.

## Existing test and evidence inventory

There is no tracked `test-results/`, `evaluation/` (before this audit), confusion-matrix, precision/recall/F1, or recorded classifier-prediction artefact in the repository. The only pre-existing quantitative evaluation script is `tools/benchmark_knowledge.py`; it benchmarks synthetic in-memory retrieval latency (p50/p95) and does **not** evaluate Modules 4–6 classification accuracy.

| Module | Actual automated test paths and functions | Parameters / expected result / assertion | Type and available metrics |
|---|---|---|---|
| 1 Security and access | `echoai-backend/tests/test_operational_workflows.py`: `test_browser_login_sets_httponly_cookie_without_exposing_bearer_token`, `test_failed_login_locks_account`, `test_inactive_account_cannot_reuse_an_existing_token`, `test_final_active_admin_cannot_be_disabled_or_demoted`, `test_admin_account_updates_create_security_audit_events`, `test_recovery_is_single_use_and_revokes_sessions`; `tools/test-voice-events.mjs`: two event-state tests. | Inputs include valid/invalid credentials, account status, role, token/session state and security actions. Expected outputs are 2xx/403/401 as applicable, lockout/revocation/audit state, and deduplicated browser events; assertions use `assertEqual`, `assertIn`, status assertions, and Node `assert`. | Unit/integration/security regression. No classifier accuracy metrics; fresh backend and Node runs pass. |
| 2 Scripts, personas and campaigns | `echoai-backend/tests/test_operational_workflows.py`: `test_campaign_activation_requires_active_script_and_persona`, `test_campaign_references_protect_scripts_and_personas_from_deletion`, `test_campaign_rejects_dangling_script_and_persona_references`, `test_campaign_activation_preserves_script_and_persona_snapshots`, `test_closed_campaign_configuration_is_read_only`, `test_completing_campaign_stops_live_calls_but_preserves_history`, `test_paused_campaign_blocks_new_calls_but_allows_live_call_to_finish`; `tests/test_live_call_flow.py`: branch/snapshot/opening tests. | Inputs: campaign status, script/persona IDs, nodes and worker call events. Expected: activation blocked or allowed correctly, immutable snapshots/history, valid graph transition only, safe call state. Assertions compare persisted values and error/status outcomes. | Backend integration and lifecycle tests. No ML metrics. |
| 3 Voice pipeline | `VoicePipeline/tests/test_stt_lifecycle.py::test_start_stop_restart_registers_exactly_one_audio_callback`; `test_stt_final_deduplication.py::test_replayed_flux_end_of_turn_publishes_one_logical_final`; `test_response_generation_service.py` (16 tests); `test_supervisor_controls.py` (7 tests); backend `tests/test_live_call_flow.py` (19 tests); `tests/test_voice_adapter_analysis.py` (2 tests). | Inputs: mocked audio callbacks/final turns, call/session IDs, campaign context, provider failure and supervisor control events. Expected: one final transcript/response per turn, safe response on missing context/failure, correct hold/takeover stream state. Assertions check calls, emitted events, state and safe fallback text. | Voice-worker unit/async integration. Fresh VoicePipeline run: 25/25 passed. No STT WER, TTS MOS, real-call latency or provider reliability metric recorded. |
| 4 Cognitive intelligence | `echoai-backend/tests/test_cognitive_intelligence.py`: `test_text_detection_is_fast_and_does_not_claim_vader_detects_intent_or_emotion`, `test_campaign_agnostic_intents_do_not_treat_product_words_as_scheduling`, `test_value_and_trust_concerns_are_not_misclassified_as_positive`, `test_refusal_has_opt_out_precedence_over_purchase_interest`, plus persistence/aggregation/RBAC tests. Implementation: `app/services/cognitive_intelligence.py::detect_customer_text`. | Inputs are customer text such as “frustrated…pricing sounds expensive”, “HP leadbook”, refusal and trust/value statements. Expected: rule intent/emotion/sentiment, sub-100 ms test inference, isolation/idempotency. Assertions include exact labels and `assertLess`. | Unit + persistence integration. New preliminary metrics: 60 synthetic texts, accuracy **0.9167**, macro-F1 **0.9170**; matrix and per-class values in `results/metrics.json`. |
| 5 Sales intelligence | `echoai-backend/tests/test_sales_intelligence.py`: `test_all_objection_categories_and_unknown_are_generic`, `test_interest_is_not_a_confirmed_commitment`, `test_persistence_is_idempotent_and_call_isolated`, `test_refusal_strategy_does_not_suggest_script_progression`, `test_price_and_trust_can_coexist_and_commitment_survives_later_neutral_turns`, and two further rule tests. Implementation: `app/services/sales_intelligence.py::detect_sales_decision`. | Inputs cover price, trust, timing, authority, fit, hesitation, refusal, neutral text, commitment and multi-objection text. Expected: category, buying signal, aggregate/persistence and refusal-safe strategy. Assertions use exact label/boolean/set/state comparisons. | Unit + persistence integration. New preliminary primary-label metrics: 60 synthetic texts, accuracy **0.7667**, macro-F1 **0.7956**. Multi-label macro-F1 **0.8440**. |
| 6 Human escalation/takeover | `echoai-backend/tests/test_escalation.py`: `test_explicit_human_request_wins_over_other_signals`, `test_severe_negative_sentiment_has_an_inclusive_threshold`, `test_refusal_and_repeated_objections_are_actionable`; operational workflow tests `test_agent_can_request_manual_escalation_with_audit_event`, `test_takeover_only_assigns_ownership_after_worker_confirms_join`, `test_supervisor_observer_receives_listen_only_session_for_active_call`, `test_call_controls_and_supervisor_whispers_are_persisted`; E2E: `tools/module6-e2e.mjs`, `tools/module6_local_e2e.mjs`, with `tools/prepare-module6-e2e.ps1` and seed scripts. | Rule function parameters: `text`, `cognitive`, `sales`, `unresolved_objections`. Expected priority: human request, critical language, opt-out, severe negative score/emotion, repeated objection. Assertions check rule name, inclusive `-0.65` boundary, no alert at `-0.64`, call ownership/audit/audio/UI expectations. | Unit/integration/browser-WebRTC E2E. New preliminary binary evaluation: 60 synthetic sequences, accuracy **0.8333**, escalation precision **0.9048**, recall **0.8636**, F1 **0.8837**. `docs/MODULE_6_ACCEPTANCE.md` records prior live/local runs, not a fresh audit run. |
| 7 Lead scoring and analytics | `echoai-backend/tests/test_lead_scoring.py`: `test_fixed_inputs_produce_expected_score_and_factors`, `test_bounds_explanation_reconciles_at_both_ends`; `test_operational_workflows.py`: `test_module7_snapshot_history_and_read_only_score`, `test_module7_sentiment_proportions_use_all_filtered_calls`, `test_module7_filtered_analytics_uses_persisted_calls_and_role_scope`; E2E: `tools/module7-e2e.mjs`, seed `tools/seed_module7_e2e.py`. | Inputs include fixed score factors, score bounds, completed calls and date/campaign/role filters. Expected: exact score/factors, 0/100 reconciliation, immutable snapshots and correct analytics denominator/scope. Assertions compare numeric scores, API payloads and browser-visible headings/charts. | Unit/integration/browser E2E. `docs/MODULE_7_ACCEPTANCE.md` records a previous Edge acceptance run and 76 backend tests. No classifier confusion matrix applies. |
| 8 CRM and follow-up management | `echoai-backend/tests/test_operational_workflows.py`: `test_module8_directory_filters_and_lifecycle`, `test_module8_disconnect_queues_and_persists_crm_analysis_once`, `test_module8_analysis_follow_up_due_and_reassignment`, plus lead/call access tests; `tests/test_post_call_worker.py::test_sync_database_work_runs_off_the_http_event_loop`; E2E: `tools/module8-e2e.mjs`, seed `tools/seed_module8_e2e.py`. | Inputs include synthetic disconnect transcript, lead status/owner, due date/time, priority and request role. Expected: exactly-once analysis queue, CRM facts/summary/task persistence, terminal lifecycle, assignment and RBAC boundaries. Assertions inspect durable records, response status and browser UI. | Integration/async/browser E2E. `docs/MODULE_8_ACCEPTANCE.md` records a previous browser run and 79 backend/21 voice-worker tests. No classifier confusion matrix applies. |

## Acceptance reports and other reproducibility files

- `docs/MODULE_6_ACCEPTANCE.md` — requirements, isolated DB/browser commands, and **recorded** 2026-11-29 hosted / 2026-12-03 local outcomes.
- `docs/MODULE_7_ACCEPTANCE.md` — scoring contract, isolated DB browser commands and **recorded** acceptance outcome.
- `docs/MODULE_8_ACCEPTANCE.md` — CRM contract, isolated DB browser commands and **recorded** acceptance outcome.
- `docs/MODULE_6_ESCALATION_RULES.md` — escalation rule specification.
- `tools/benchmark_knowledge.py` — synthetic retrieval p50/p95 benchmark code, with no committed result file.
- `tools/verify-demo.mjs` and `tools/verify_offline.py` — demo/offline verification helpers.

## Preliminary evaluation design and actual results

All 180 labels were fixed before execution in `run_evaluation.py`, which then wrote immutable copies of the inputs under `datasets/`. The functions evaluated were the real application functions:

1. Module 4 `detect_customer_text(text)` — 20 each positive/negative/neutral statements. It includes negation, mixed/value concern text, unseen wording and ordinary neutral requests.
2. Module 5 `detect_sales_decision(text)` — all six configured objection categories, refusal and none; known phrases, paraphrases absent from rules, misleading text, negated objections and four multi-label cases.
3. Module 6 `evaluate_escalation(text, cognitive, sales, unresolved_objections)` — outputs from the real Module 4/5 functions feed the real escalation rule. It includes explicit human requests, critical terms, opt-outs, strongly negative text, eight two-turn repeated-objection sequences, routine conversations and six false-positive edge cases.

| Evaluation | N | Accuracy | Precision | Recall | F1 | Macro F1 |
|---|---:|---:|---:|---:|---:|---:|
| Module 4 sentiment | 60 | 0.9167 | Per class in JSON | Per class in JSON | Per class in JSON | 0.9170 |
| Module 5 primary objection | 60 | 0.7667 | Per class in JSON | Per class in JSON | Per class in JSON | 0.7956 |
| Module 5 multi-label objection | 60 | N/A | Per label in JSON | Per label in JSON | Per label in JSON | 0.8440 |
| Module 6 binary escalation | 60 | 0.8333 | 0.9048 | 0.8636 | 0.8837 | 0.7948 |

Confusion matrices, per-class metrics, raw predictions, elapsed classifier output and misclassifications are saved in `results/`. Module 4 confusion matrix has 55/60 correct; Module 5 primary has 46/60 correct; Module 6 has 50/60 correct.

### Error interpretation

- Module 4 missed “appointment went smoothly” and “nobody has resolved my issue” because those phrases do not carry enough VADER/rule lexicon polarity. It marked three neutral operational phrases containing “call”, “confirm” or “created” as positive, which illustrates lexical sentiment limits.
- Module 5 missed paraphrases not in the literal phrase tables (for example “costly compared with alternatives”, “board will decide”, “need more time to decide”) and the refusal “Do not contact me again”. It produced a false positive for “not too expensive” because the literal “too expensive” trigger has no negation parser. One multi-label primary error shows deliberate category priority: “already have a system and cost is too high” returns price first even though the expected primary was fit.
- Module 6 misses human/opt-out paraphrases and repeated objections when Module 5 does not recognize enough literal objection phrases. It false-positively escalates “human-readable”, “fraud-prevention” and “do not cancel” because escalation uses raw substring checks without contextual negation/boundary interpretation. These are evaluation findings; no rules were changed.

## Viva commands

```powershell
cd F:\EAF\EchoAI
$env:PYTHONPATH = (Resolve-Path .\echoai-backend).Path
& .\echoai-backend\.venv\Scripts\python.exe -m unittest discover -s .\echoai-backend\tests -q

$env:PYTHONPATH = (Resolve-Path .\VoicePipeline\src).Path
& .\VoicePipeline\.venv\Scripts\python.exe -m unittest discover -s .\VoicePipeline\tests -q

node --test .\tools\test-voice-events.mjs

$env:PYTHONPATH = (Resolve-Path .\echoai-backend).Path
& .\echoai-backend\.venv\Scripts\python.exe .\evaluation\preliminary_synthetic_2026-12-09\run_evaluation.py
```

For the separate Module 6/7/8 browser demos, use the exact isolated-database commands in the three acceptance reports; do not use the demo or production database.

## Evaluation limitations

These numbers are preliminary exploratory results, not production accuracy. Data is small, synthetic, AI-assisted, English-only and not human-expert validated. Samples are not an independently held-out real-customer corpus. Metrics do not assess STT word-error rate, TTS quality, LLM response factuality, external provider failure/retry rates, PSTN telephony, privacy/security penetration, production load or human escalation quality. Existing E2E documents demonstrate workflow behaviour; they are not substitutes for a statistical real-world evaluation.
