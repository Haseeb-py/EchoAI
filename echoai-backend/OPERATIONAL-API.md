# Operational MVP API

Run the backend with:

```powershell
uvicorn app.main:app --reload
```

`app.main` is the canonical application entry point. It includes the operational API alongside the existing authentication and admin APIs.

## 3A → 3B transcript handoff

1. Create a call with `POST /api/calls` using an active `campaign_id`.
2. Post every final Deepgram turn to `POST /api/calls/{call_id}/turns`.

```json
{
  "campaign_id": "campaign-id",
  "sequence": 1,
  "speaker": "customer",
  "transcript": "The price seems too high. Can I speak to a supervisor?",
  "is_final": true
}
```

The response includes the current script node, next node, matching approved objection response, campaign-first/global-second retrieved knowledge, escalation state, and an `llm_prompt`. Track 3A sends that prompt to Llama 3.1 and plays the resulting reply through Deepgram TTS.

## Completion and analysis handoff

When a call ends, 3A obtains the prompt-engineered analysis task from `GET /api/calls/{call_id}/analysis-prompt`, runs it through Llama 3.1, then persists the JSON result with `POST /api/calls/{call_id}/complete`.

```json
{
  "outcome": "follow_up_requested",
  "summary": "The customer asked for a pricing follow-up next week.",
  "analysis": {
    "start_sentiment": "neutral",
    "end_sentiment": "positive",
    "overall_sentiment": "positive",
    "intent": "evaluate pricing",
    "toxic_language": [],
    "objections": ["price"]
  },
  "follow_up_recommendation": "Send pricing options and schedule a call next week."
}
```

## Campaign retention

Campaigns follow `draft -> active -> paused -> completed -> archived`. Campaign deletion is intentionally rejected so completed and archived campaign history, including calls and statistics, remains available to admins.

## Knowledge base endpoints

- `GET /api/knowledge?campaign_id={optional-id}` lists entries. Agents see published material within their assignments.
- `POST /api/knowledge` creates a typed note. `PUT /api/knowledge/{entry_id}` edits a note or document metadata. Both require an administrator.
- `POST /api/knowledge/documents` uploads a document. `PUT /api/knowledge/{entry_id}/document` replaces it. Both take multipart `file` and a `metadata` field containing JSON with `title`, `category`, `status`, and exactly one of `campaign_id` or `script_id`.
- `GET /api/knowledge/{entry_id}/document` downloads the original. `DELETE /api/knowledge/{entry_id}` removes the original and all indexed chunks. Both require an administrator.

In **Admin → Knowledge Base**, choose the scope, upload the file, and preview the extracted text before publishing. Supported formats are UTF-8 TXT, Markdown, DOCX, and text PDFs up to 2 MiB, 100,000 extracted characters, and 40 PDF pages. Scanned PDFs need OCR before upload. A replacement that fails to parse leaves the existing file and index intact. Deployments should also enforce an upload limit at the reverse proxy.

Only published sources in the active campaign or its attached script are searched. Existing explicitly global notes remain shared. Campaign-scoped content cannot be changed after the campaign completes or archives. The SQLite startup path adds the scope and filename fields and indexes existing published notes. Existing non-SQLite deployments need an equivalent schema migration before rollout.

The finalized voice-turn callback performs one local search, reused by sales intelligence and response generation. Indexed term matches select at most 48 candidates; normalized feature-hash embeddings rerank them. The worker receives at most four 900-character excerpts and treats them as reference material, not instructions. An explicit detail question with no credible match uses a short “I don't have that detail” reply without an LLM request. The recognizer is deliberately conservative and does not cover every paraphrase, language, or ambiguous reference. Keep critical figures in clearly labelled prose and review extracted wording before publishing.

Repeated searches, including no-match results, use a bounded in-memory cache of 256 entries per backend database engine. The cache keys include the campaign, attached script, and normalized query. Each search checks a small database revision row so that committed uploads, replacements, scope changes, publishing changes, and deletions invalidate old results in every backend process. The cache stores excerpts, not generated replies, and requires no Redis or external service.

To repeat the latency measurement, from `echoai-backend` run:

```powershell
$env:PYTHONPATH = (Get-Location).Path
.\.venv\Scripts\python.exe -B ..\tools\benchmark_knowledge.py
```

This synthetic benchmark measures only the local retrieval step, not speech recognition, response generation, TTS, or production concurrency.

## Script node migration format

Until the original script CRUD endpoint is migrated, store this JSON in a script's existing `content` field:

```json
{
  "nodes": [
    {"id": "opening", "type": "opening", "goal": "Introduce the call", "prompt": "Introduce yourself and ask permission to continue.", "next_node_ids": ["discovery"]},
    {"id": "discovery", "type": "discovery", "goal": "Identify the customer need", "prompt": "Ask one discovery question.", "next_node_ids": ["pitch"]},
    {"id": "pitch", "type": "pitch", "goal": "Present the campaign offer", "prompt": "Connect the offer to the stated need.", "next_node_ids": ["closing"]},
    {"id": "closing", "type": "closing", "goal": "Agree the next action", "prompt": "Confirm the agreed next step.", "next_node_ids": []}
  ]
}
```

Admin objection endpoints are `POST` and `GET /api/admin/scripts/{script_id}/objections`.
