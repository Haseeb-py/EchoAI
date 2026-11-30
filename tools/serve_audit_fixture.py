"""Loopback-only audit fixture. Invoke through tools/verify_offline.py."""

import os
import tempfile
from pathlib import Path

import uvicorn

database = os.environ["DATABASE_URL"]
path = Path(database.removeprefix("sqlite:///")).resolve()
if (not database.startswith("sqlite:///") or path.name != "echoai-module8-e2e.db" or
        not path.is_relative_to(Path(tempfile.gettempdir()).resolve())):
    raise RuntimeError("The audit fixture requires the dedicated temporary SQLite database")
if not os.environ.get("PYTHON_DOTENV_DISABLED"):
    raise RuntimeError("Start this fixture through verify_offline.py")

from app.main import app
from app.services import post_call


async def analyze_fixture(_prompt: str) -> dict:
    return {
        "summary": "The synthetic customer requested a reporting plan.",
        "outcome": "follow_up",
        "start_sentiment": "neutral",
        "end_sentiment": "positive",
        "overall_sentiment": "positive",
        "intent": "request_information",
        "objections": [],
        "extracted_lead_details": {
            "contact_details": ["browser-fixture@example.com"],
            "stated_needs": ["Automated reporting for twelve users"],
        },
        "follow_up_recommendation": "Prepare the synthetic reporting plan.",
    }


post_call.analyze_call = analyze_fixture
uvicorn.run(app, host="127.0.0.1", port=18000)
