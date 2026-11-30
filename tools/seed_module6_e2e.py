"""Seed synthetic Module 6 fixtures in the dedicated acceptance database."""

import json
import os
from uuid import uuid4

assert os.environ["DATABASE_URL"].endswith("/echoai-module6-e2e.db")

from app.core.security import hash_password
from app.db.session import SessionLocal
from app.main import app  # Register model metadata.
from app.models.campaign import Campaign
from app.models.operations import Lead
from app.models.user import User

suffix = uuid4().hex[:8]
password = "Module6-test-only-2026!"
roles = {"agent": "Test Agent", "supervisor": "Test Supervisor", "admin": "Test Admin", "other": "Other Agent"}
nodes = [{"id": "opening", "type": "opening", "goal": "Listen", "prompt": "How can I help?", "next_node_ids": []}]
with SessionLocal() as db:
    users = {
        key: User(id=str(uuid4()), name=name, email=f"{key}-{suffix}@example.com",
                  hashed_password=hash_password(password), role="agent" if key == "other" else key)
        for key, name in roles.items()
    }
    campaign = Campaign(id=str(uuid4()), name=f"Module 6 Test {suffix}", status="active", call_direction="inbound",
                        script_snapshot_json=json.dumps({"content": json.dumps({"nodes": nodes})}))
    lead = Lead(id=str(uuid4()), name=f"Synthetic Customer {suffix}", campaign_id=campaign.id,
                assigned_agent_id=users["agent"].id)
    comparison = Lead(id=str(uuid4()), name=f"Comparison Customer {suffix}", campaign_id=campaign.id,
                      assigned_agent_id=users["other"].id)
    db.add_all([*users.values(), campaign, lead, comparison])
    db.commit()
    print(json.dumps({"users": {key: {"email": user.email, "password": password} for key, user in users.items()},
                      "campaign": campaign.id, "lead": lead.id, "leadName": lead.name,
                      "comparisonLead": comparison.id}))
