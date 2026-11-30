"""Seed the isolated CRM browser test with synthetic users and one campaign."""

import json
import os
from uuid import uuid4

assert os.environ["DATABASE_URL"].endswith("/echoai-module8-e2e.db")

from app.core.security import hash_password
from app.db.session import SessionLocal
from app.main import app  # Initialize the database.
from app.models.campaign import Campaign
from app.models.user import User

suffix = uuid4().hex[:8]
password = "Module8-test-only-2026!"
with SessionLocal() as db:
    users = {}
    for label, role in [("admin", "admin"), ("supervisor", "supervisor"), ("agent", "agent"), ("other", "agent")]:
        users[label] = User(id=str(uuid4()), name=f"CRM {label} {suffix}", email=f"crm-{label}-{suffix}@example.com",
                            hashed_password=hash_password(password), role=role)
    campaign = Campaign(id=str(uuid4()), name=f"CRM fixture {suffix}", status="active")
    db.add_all([*users.values(), campaign])
    db.commit()
    print(json.dumps({"campaign": campaign.id, "suffix": suffix, "users": {
        label: {"email": user.email, "password": password} for label, user in users.items()
    }}))
