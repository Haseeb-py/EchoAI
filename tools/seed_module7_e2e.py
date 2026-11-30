"""Create synthetic accounts and campaigns in the Module 7 acceptance DB."""

import json
import os
from uuid import uuid4

assert os.environ["DATABASE_URL"].endswith("/echoai-module7-e2e.db")

from app.core.security import hash_password
from app.db.session import SessionLocal
from app.main import app  # Initialize the acceptance database.
from app.models.campaign import Campaign
from app.models.operations import Lead
from app.models.user import User

suffix = uuid4().hex[:8]
password = "Module7-test-only-2026!"
with SessionLocal() as db:
    users = {
        role: User(id=str(uuid4()), name=f"Fixture {role}", email=f"{role}-{suffix}@example.com",
                   hashed_password=hash_password(password), role=role)
        for role in ("admin", "supervisor", "agent")
    }
    campaign = Campaign(id=str(uuid4()), name=f"Scoring fixture {suffix}", status="active")
    empty = Campaign(id=str(uuid4()), name=f"Empty fixture {suffix}", status="active")
    lead = Lead(id=str(uuid4()), name=f"Fixture lead {suffix}", campaign_id=campaign.id,
                assigned_agent_id=users["agent"].id)
    db.add_all([*users.values(), campaign, empty, lead])
    db.commit()
    print(json.dumps({
        "campaign": campaign.id, "emptyCampaign": empty.id, "lead": lead.id,
        "users": {role: {"email": user.email, "password": password} for role, user in users.items()},
    }))
