# Preliminary synthetic evaluation: Modules 4–6

This package is reproducible exploratory evidence for the viva. It evaluates the existing deterministic application functions directly; it does not change application source, provider settings, or any database.

The 60 examples per module are synthetic and AI-assisted. Their labels were defined in `run_evaluation.py` before predictions were generated. They are preliminary labels and have **not** been independently validated by human experts; these figures are not production accuracy claims.

## Reproduce

From the EchoAI repository root in PowerShell:

```powershell
$env:PYTHONPATH = (Resolve-Path .\echoai-backend).Path
& .\echoai-backend\.venv\Scripts\python.exe .\evaluation\preliminary_synthetic_2026-12-09\run_evaluation.py
```

No database connection is made. The script writes the exact input datasets to `datasets/` and writes predictions, metrics, confusion matrices (within `metrics.json`), and failures to `results/`.

## Functions evaluated

- Module 4 sentiment: `app.services.cognitive_intelligence.detect_customer_text`
- Module 5 objection detection: `app.services.sales_intelligence.detect_sales_decision`
- Module 6 escalation: `app.services.escalation.evaluate_escalation`, with cognitive and sales inputs from the two existing functions above. Multi-turn cases increment unresolved objections exactly as the customer-turn path does.

## Limitations

- It is a small, synthetic English-language dataset, not a held-out production corpus.
- Rule/VADER behaviour is sensitive to exact wording; deliberately included paraphrases and negations expose this limitation.
- It does not evaluate audio STT, TTS, LLM response quality, telephony, latency under load, or human-supervisor decisions.
