import os
import csv
from io import StringIO
import asyncio
import json
import tempfile
import unittest
import jwt
from datetime import datetime, timedelta, timezone
from types import SimpleNamespace
from uuid import uuid4
from unittest.mock import AsyncMock, MagicMock, patch

from fastapi.testclient import TestClient
from fastapi import HTTPException
from fastapi.security import HTTPAuthorizationCredentials
from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker

from app.api.deps import get_current_user, get_db, require_admin
from app.core.security import create_access_token, hash_password
from app.db.base import Base
from app.db.session import engine as app_engine
from app.main import app
from app.models.campaign import Campaign
from app.models.cognitive import TurnIntelligence
from app.models.operations import Call, CallState, Lead, PostCallJob
from app.models.voice_session import VoiceSession
from app.models.user import AuthSession, User
from app.models.security import SecurityEvent
from app.core.time import utcnow
from app.services.voice_adapter import VoiceProviderError, parse_analysis_response
from app.services.post_call import process_next_job


class OperationalWorkflowTests(unittest.TestCase):
    """Core lifecycle tests run against a disposable SQLite database."""

    @classmethod
    def setUpClass(cls):
        cls.password_hash = hash_password("test-pass")

    def setUp(self):
        handle = tempfile.NamedTemporaryFile(suffix=".db", delete=False)
        handle.close()
        self.database_path = handle.name
        self.engine = create_engine(f"sqlite:///{self.database_path}", connect_args={"check_same_thread": False})
        Base.metadata.create_all(self.engine)
        self.Session = sessionmaker(autocommit=False, autoflush=False, bind=self.engine, expire_on_commit=False)
        session = self.Session()
        self.admin = User(id=str(uuid4()), name="Admin", email="admin@example.com", hashed_password=self.password_hash, role="admin")
        self.supervisor = User(id=str(uuid4()), name="Supervisor", email="supervisor@example.com", hashed_password=self.password_hash, role="supervisor")
        self.agent = User(id=str(uuid4()), name="Agent", email="agent@example.com", hashed_password=self.password_hash, role="agent")
        self.active_campaign = Campaign(id=str(uuid4()), name="Active Campaign", status="active")
        self.draft_campaign = Campaign(id=str(uuid4()), name="Draft Campaign", status="draft")
        self.lead = Lead(
            id=str(uuid4()), campaign_id=self.active_campaign.id, name="Test Lead",
            contact="lead@example.com", assigned_agent_id=self.agent.id,
        )
        session.add_all([self.admin, self.supervisor, self.agent, self.active_campaign, self.draft_campaign, self.lead])
        session.commit()
        session.close()
        self.current_user = self.admin

        def override_db():
            db = self.Session()
            try:
                yield db
            finally:
                db.close()

        app.dependency_overrides[get_db] = override_db
        app.dependency_overrides[get_current_user] = lambda: self.current_user
        app.dependency_overrides[require_admin] = lambda: self.current_user if self.current_user.role == "admin" else self._forbidden_admin()
        self.client = TestClient(app)

    def tearDown(self):
        app.dependency_overrides.clear()
        self.client.close()
        self.engine.dispose()
        app_engine.dispose()
        os.unlink(self.database_path)

    @staticmethod
    def _forbidden_admin():
        from fastapi import HTTPException
        raise HTTPException(status_code=403, detail="Admin access required")

    def test_explicit_campaign_assignment_without_leads(self):
        session = self.Session()
        campaign = Campaign(id=str(uuid4()), name="Assignment test", status="active")
        session.add(campaign)
        session.commit()
        session.close()
        path = f"/api/admin/campaigns/{campaign.id}/assignments"
        self.assertEqual(self.client.post(path, json={"agent_id": self.agent.id}).status_code, 200)
        self.assertEqual(self.client.post(path, json={"agent_id": self.agent.id}).status_code, 200)
        self.assertEqual(self.client.post(path, json={"agent_id": self.supervisor.id}).status_code, 422)
        self.assertEqual(self.client.post(f"/api/admin/campaigns/{self.draft_campaign.id}/assignments", json={"agent_id": self.agent.id}).status_code, 200)
        self.current_user = self.agent
        self.assertEqual(self.client.post(path, json={"agent_id": self.agent.id}).status_code, 403)
        campaigns = self.client.get("/api/agent/campaigns")
        self.assertEqual(campaigns.status_code, 200)
        self.assertIn(campaign.id, [item["id"] for item in campaigns.json()])
        self.assertNotIn(self.draft_campaign.id, [item["id"] for item in campaigns.json()])
        leads = self.client.get("/api/agent/leads")
        self.assertFalse(any(item["campaign_id"] == campaign.id for item in leads.json()))
        self.assertEqual(self.client.get(f"/api/knowledge?campaign_id={campaign.id}").status_code, 200)

    def test_campaign_numbers_are_validated_and_assigned_to_agent(self):
        invalid = self.client.post("/api/admin/campaigns", json={"name": "Bad numbers", "contact_numbers": ["not a phone"]})
        self.assertEqual(invalid.status_code, 422)
        duplicate = self.client.post("/api/admin/campaigns", json={"name": "Duplicates", "contact_numbers": ["+1 202 555 0101", "+12025550101"]})
        self.assertEqual(duplicate.status_code, 422)
        response = self.client.post("/api/admin/campaigns", json={"name": "Phone contacts", "contact_numbers": ["+1 202 555 0101", "+1 202 555 0102"]})
        self.assertEqual(response.status_code, 201)
        campaign_id = response.json()["id"]
        assignment = self.client.post(f"/api/admin/campaigns/{campaign_id}/assignments", json={"agent_id": self.agent.id})
        self.assertEqual(assignment.status_code, 200)
        self.assertEqual(assignment.json()["contacts_assigned"], 2)
        self.assertEqual(self.client.post(f"/api/admin/campaigns/{campaign_id}/assignments", json={"agent_id": self.agent.id}).json()["contacts_assigned"], 0)
        self.current_user = self.agent
        leads = self.client.get("/api/agent/leads").json()
        contacts = [lead for lead in leads if lead["campaign_id"] == campaign_id]
        self.assertEqual({lead["contact"] for lead in contacts}, {"+12025550101", "+12025550102"})

    def test_generate_campaign_script_is_admin_only_and_does_not_save(self):
        draft = json.dumps({"nodes": [
            {"type": "opening", "goal": "Introduce", "prompt": "Introduce the campaign."},
            {"type": "closing", "goal": "Close", "prompt": "Agree on a next step."},
        ]})
        with patch("app.api.routes.scripts.generate_reply", new_callable=AsyncMock, return_value=draft) as provider:
            response = self.client.post("/api/admin/scripts/generate", json={"campaign_id": self.draft_campaign.id, "instructions": "Keep it friendly"})
            self.assertEqual(response.status_code, 200)
            self.assertEqual(response.json()["nodes"][0]["next_node_ids"], ["node_2"])
            self.assertIn("Draft Campaign", provider.await_args.args[0])
            self.assertEqual(provider.await_args.kwargs["max_tokens"], 900)
            session = self.Session()
            self.assertIsNone(session.get(Campaign, self.draft_campaign.id).script_id)
            session.close()
            self.current_user = self.agent
            self.assertEqual(self.client.post("/api/admin/scripts/generate", json={"campaign_id": self.draft_campaign.id, "instructions": "Hello"}).status_code, 403)
            self.assertEqual(provider.await_count, 1)
        self.current_user = self.admin
        with patch("app.api.routes.scripts.generate_reply", new_callable=AsyncMock, return_value="not JSON"):
            self.assertEqual(self.client.post("/api/admin/scripts/generate", json={"campaign_id": self.draft_campaign.id, "instructions": "Hello"}).status_code, 502)
        from app.services.voice_adapter import VoiceProviderError
        with patch("app.api.routes.scripts.generate_reply", new_callable=AsyncMock, side_effect=VoiceProviderError("Groq is not configured")):
            error = self.client.post("/api/admin/scripts/generate", json={"campaign_id": self.draft_campaign.id, "instructions": "Hello"})
            self.assertEqual(error.status_code, 503)
            self.assertIn("--demo-cloud", error.json()["detail"])

    def test_setup_suggestions_are_review_only_and_admin_scoped(self):
        payload = {"kind": "campaign", "campaign_name": "Admissions", "instructions": "Help applicants"}
        draft = json.dumps({"name": "Admissions", "product": "Admissions guidance", "audience": "Applicants", "goal": "Discuss interests"})
        with patch("app.api.routes.scripts.generate_reply", new_callable=AsyncMock, return_value=draft) as provider:
            response = self.client.post("/api/admin/scripts/suggest", json=payload)
            self.assertEqual(response.status_code, 200)
            self.assertEqual(response.json()["audience"], "Applicants")
            self.assertEqual(provider.await_args.kwargs["max_tokens"], 600)
            self.current_user = self.agent
            self.assertEqual(self.client.post("/api/admin/scripts/suggest", json=payload).status_code, 403)
            self.assertEqual(provider.await_count, 1)
        self.current_user = self.admin
        objection = json.dumps({"category": "Fees", "trigger_terms": ["cost"], "response": "I can help verify the fee."})
        with patch("app.api.routes.scripts.generate_reply", new_callable=AsyncMock, return_value=objection):
            response = self.client.post("/api/admin/scripts/suggest", json={"kind": "objection", "instructions": "Concern about fees"})
            self.assertEqual(response.status_code, 200)
            self.assertEqual(response.json()["trigger_terms"], ["cost"])
        with patch("app.api.routes.scripts.generate_reply", new_callable=AsyncMock, return_value="bad response"):
            self.assertEqual(self.client.post("/api/admin/scripts/suggest", json=payload).status_code, 502)

    def test_scheduled_expiry_and_manual_removal_retain_history(self):
        from app.api.routes.campaigns import expire_campaigns
        today = utcnow().date()
        session = self.Session()
        campaign = session.get(Campaign, self.active_campaign.id)
        campaign.end_date = today - timedelta(days=1)
        session.commit()
        session.close()
        self.current_user = self.agent
        self.assertNotIn(self.active_campaign.id, [item["id"] for item in self.client.get("/api/agent/campaigns").json()])
        self.assertEqual(self.client.post("/api/calls", json={"campaign_id": self.active_campaign.id, "lead_id": self.lead.id}).status_code, 409)
        session = self.Session()
        self.assertEqual(expire_campaigns(session), 1)
        self.assertEqual(session.get(Campaign, self.active_campaign.id).status, "archived")
        self.assertIsNotNone(session.get(Lead, self.lead.id))
        session.close()
        self.current_user = self.admin
        self.assertEqual(self.client.delete(f"/api/admin/campaigns/{self.draft_campaign.id}").status_code, 204)
        session = self.Session()
        self.assertEqual(session.get(Campaign, self.draft_campaign.id).status, "archived")
        session.close()
        bad_dates = self.client.post("/api/admin/campaigns", json={"name": "Bad dates", "start_date": "2030-02-02", "end_date": "2030-02-01"})
        self.assertEqual(bad_dates.status_code, 422)

    def test_calls_require_active_campaign_and_completion_updates_lead(self):
        rejected = self.client.post("/api/calls", json={"campaign_id": self.draft_campaign.id})
        self.assertEqual(rejected.status_code, 409)

        created = self.client.post("/api/calls", json={"campaign_id": self.active_campaign.id, "lead_id": self.lead.id})
        self.assertEqual(created.status_code, 201)
        call_id = created.json()["id"]

        completed = self.client.post(f"/api/calls/{call_id}/complete", json={
            "outcome": "converted",
            "summary": "Lead accepted the proposal.",
            "analysis": {
                "start_sentiment": "neutral", "end_sentiment": "positive", "overall_sentiment": "positive",
                "intent": "purchase", "toxic_language": [{"phrase": "bad service", "speaker": "customer"}],
                "objections": ["price"],
                "extracted_lead_details": {"contact_details": [], "stated_needs": ["proposal"], "timeline": "", "budget_context": "", "decision_maker_context": ""},
            },
            "follow_up_recommendation": "Send onboarding details.",
        })
        self.assertEqual(completed.status_code, 200)

        lead = self.client.get(f"/api/agent/leads/{self.lead.id}")
        self.assertEqual(lead.status_code, 200)
        self.assertEqual(lead.json()["status"], "converted")
        self.assertEqual(lead.json()["calls"][0]["summary"], "Lead accepted the proposal.")
        report = self.client.get("/api/admin/reports/calls.csv")
        self.assertEqual(report.status_code, 200)
        self.assertIn("bad service", report.text)

    def test_document_upload_retrieves_scoped_evidence_on_the_live_callback(self):
        def upload(title, raw, **scope):
            return self.client.post("/api/knowledge/documents", data={"metadata": json.dumps({
                "title": title, "category": "Policy", "status": "published", **scope,
            })}, files={"file": ("policy.md", raw)})

        original = b"The cancellation fee for an annual membership is EUR 27."
        campaign_scope = {"campaign_id": self.active_campaign.id}
        entry = upload("Annual cancellation", original, **campaign_scope)
        self.assertEqual(entry.status_code, 201, entry.text)
        entry_id = entry.json()["id"]
        self.assertEqual(upload("Other campaign", b"The cancellation fee is EUR 999.",
                                campaign_id=self.draft_campaign.id).status_code, 201)
        self.assertEqual(upload("Not scoped", original).status_code, 422)
        self.assertEqual(self.client.get(f"/api/knowledge/{entry_id}/document").content, original)

        self.current_user = self.agent
        self.assertEqual(upload("Unauthorized", original, **campaign_scope).status_code, 403)
        self.assertEqual(self.client.get(f"/api/knowledge/{entry_id}/document").status_code, 403)
        call = self.client.post("/api/calls", json={**campaign_scope, "lead_id": self.lead.id})
        self.assertEqual(call.status_code, 201, call.text)
        path = f"/api/voice/sessions/internal/{call.json()['id']}/customer-turn"

        def callback(text, sequence):
            with patch("app.api.routes.voice_sessions.settings", SimpleNamespace(voice_worker_secret="test-worker")):
                response = self.client.post(path, json={"text": text, "turn_id": str(sequence)},
                                            headers={"X-EchoAI-Voice-Secret": "test-worker"})
            self.assertEqual(response.status_code, 200, response.text)
            return response.json()

        found = callback("What is the cancellation fee for annual membership?", 1)
        self.assertEqual([result["id"] for result in found["approved_knowledge"]], [entry_id])
        self.assertIn("EUR 27", found["approved_knowledge"][0]["content"])
        self.assertFalse(found["knowledge_lookup_missing"])
        miss = callback("What is the satellite battery warranty?", 2)
        self.assertEqual(miss["approved_knowledge"], [])
        self.assertTrue(miss["knowledge_lookup_missing"])
        self.assertEqual(miss["escalation"]["reason"], "Requested detail unavailable in approved knowledge")
        replay = callback("What is the satellite battery warranty?", 2)
        self.assertEqual(replay["escalation"]["id"], miss["escalation"]["id"])

        self.current_user = self.admin
        replacement = self.client.put(f"/api/knowledge/{entry_id}/document", data={"metadata": json.dumps({
            "title": "Annual cancellation", "category": "Policy", "status": "published", **campaign_scope,
        })}, files={"file": ("new-policy.txt", b"The cancellation fee for an annual membership is EUR 31.")})
        self.assertEqual(replacement.status_code, 200, replacement.text)
        new = callback("What is the cancellation fee for annual membership?", 3)["approved_knowledge"]
        self.assertEqual(len(new), 1)
        self.assertIn("EUR 31", new[0]["content"])
        self.assertNotIn("EUR 27", new[0]["content"])
        self.assertEqual(self.client.delete(f"/api/knowledge/{entry_id}").status_code, 204)
        self.assertEqual(callback("What is the cancellation fee for annual membership?", 4)["approved_knowledge"], [])

    def test_script_document_is_visible_only_to_the_attached_campaign_when_published(self):
        from app.models.script import Script
        from app.services.knowledge import retrieve_knowledge

        script_id = str(uuid4())
        with self.Session() as db:
            db.add(Script(id=script_id, title="Policy sales script", content="Script fixture"))
            db.get(Campaign, self.active_campaign.id).script_id = script_id
            db.commit()
        response = self.client.post("/api/knowledge/documents", data={"metadata": json.dumps({
            "title": "Warranty terms", "script_id": script_id,
        })}, files={"file": ("policy.txt", b"The dashboard warranty is two years.")})
        self.assertEqual(response.status_code, 201, response.text)
        entry_id = response.json()["id"]
        with self.Session() as db:
            self.assertEqual(retrieve_knowledge(db, self.active_campaign.id, script_id, "dashboard warranty"), [])
        self.assertEqual(self.client.put(f"/api/knowledge/{entry_id}", json={"status": "published"}).status_code, 200)
        with self.Session() as db:
            results = retrieve_knowledge(db, self.active_campaign.id, script_id, "dashboard warranty")
            self.assertEqual([(result["id"], result["scope"]) for result in results], [(entry_id, "script")])
            self.assertEqual(retrieve_knowledge(db, self.draft_campaign.id, None, "dashboard warranty"), [])

    def test_lead_cannot_have_multiple_active_calls(self):
        first = self.client.post("/api/calls", json={"campaign_id": self.active_campaign.id, "lead_id": self.lead.id})
        self.assertEqual(first.status_code, 201)
        second = self.client.post("/api/calls", json={"campaign_id": self.active_campaign.id, "lead_id": self.lead.id})
        self.assertEqual(second.status_code, 409)
        self.assertIn("already has an active call", second.json()["detail"])

    def test_recovery_is_single_use_and_revokes_sessions(self):
        app.dependency_overrides.pop(get_current_user)
        credentials = {"email": self.agent.email, "password": "test-pass"}
        def headers(password):
            login = self.client.post("/api/auth/login", json={**credentials, "password": password})
            self.assertEqual(login.status_code, 200, login.text)
            return {"Authorization": f"Bearer {login.json()['access_token']}"}
        first = headers("test-pass")
        self.assertEqual(self.client.get("/api/auth/session", headers=first).status_code, 204)
        with self.Session() as db:
            db.query(AuthSession).filter_by(user_id=self.agent.id).update({"last_activity_at": utcnow() - timedelta(minutes=31)})
            db.commit()
        self.assertEqual(self.client.post("/api/auth/activity", headers=first).status_code, 401)
        old = headers("test-pass")
        issued = self.client.post(f"/api/admin/users/{self.agent.id}/reset-password")
        self.assertEqual(issued.status_code, 200, issued.text)
        recovery = {"email": self.agent.email, "password": "new-recovered-password", "code": issued.json()["recovery_code"]}
        self.assertEqual(self.client.post("/api/auth/recover", json=recovery).status_code, 204)
        self.assertEqual(self.client.post("/api/auth/recover", json=recovery).status_code, 400)
        self.assertEqual(self.client.get("/api/auth/session", headers=old).status_code, 401)
        fresh = headers(recovery["password"])
        self.assertEqual(self.client.post("/api/auth/logout", headers=fresh).status_code, 204)
        self.assertEqual(self.client.get("/api/auth/session", headers=fresh).status_code, 401)

    def test_failed_login_locks_account(self):
        for _ in range(5):
            failed = self.client.post("/api/auth/login", json={"email": self.agent.email, "password": "wrong-password"})
            self.assertEqual(failed.status_code, 401)
        blocked = self.client.post("/api/auth/login", json={"email": self.agent.email, "password": "test-pass"})
        self.assertEqual(blocked.status_code, 403)

    def test_csv_uses_filters_neutralizes_cells_and_audits_admin(self):
        with self.Session() as db:
            db.get(Lead, self.lead.id).name = "  =untrusted-customer-field"
            db.commit()
        created = self.client.post("/api/calls", json={"campaign_id": self.active_campaign.id, "lead_id": self.lead.id})
        self.assertEqual(created.status_code, 201)
        day = utcnow().date().isoformat()
        report = self.client.get("/api/admin/reports/calls.csv", params={"campaign_id": self.active_campaign.id, "start": day, "end": day})
        self.assertEqual(report.status_code, 200)
        rows = list(csv.DictReader(StringIO(report.text)))
        self.assertEqual(len(rows), 1)
        self.assertEqual(rows[0]["lead_name"], "'  =untrusted-customer-field")
        empty = self.client.get("/api/admin/reports/calls.csv", params={"campaign_id": self.draft_campaign.id})
        self.assertFalse(list(csv.DictReader(StringIO(empty.text))))
        with self.Session() as db:
            self.assertEqual(db.query(SecurityEvent).filter_by(actor_id=self.admin.id, event="Call history export").count(), 2)
        self.current_user = self.agent
        self.assertEqual(self.client.get("/api/admin/reports/calls.csv").status_code, 403)

    def test_contact_opt_out_blocks_duplicate_lead_but_refusal_does_not(self):
        first = self.client.post("/api/calls", json={"campaign_id": self.active_campaign.id, "lead_id": self.lead.id})
        self.assertEqual(first.status_code, 201)
        call_id = first.json()["id"]
        def customer(sequence, transcript):
            return self.client.post(f"/api/calls/{call_id}/turns", json={
                "campaign_id": self.active_campaign.id, "sequence": sequence, "speaker": "customer", "transcript": transcript,
            })
        self.assertEqual(customer(0, "No thanks, I am not interested.").status_code, 200)
        with self.Session() as db:
            self.assertIsNone(db.get(Lead, self.lead.id).suppressed_at)
        self.assertEqual(customer(1, "Please don't call me again.").status_code, 200)
        with self.Session() as db:
            self.assertIsNotNone(db.get(Lead, self.lead.id).suppressed_at)
            duplicate = str(uuid4())
            db.add(Lead(id=duplicate, campaign_id=self.active_campaign.id, name="Duplicate", contact="LEAD@example.com"))
            db.commit()
        denied = self.client.post("/api/calls", json={"campaign_id": self.active_campaign.id, "lead_id": duplicate})
        self.assertEqual(denied.status_code, 409)
        self.assertIn("opted out", denied.json()["detail"])

    def test_invalid_or_unauthorized_audio_never_reaches_transcription(self):
        created = self.client.post("/api/calls", json={"campaign_id": self.active_campaign.id, "lead_id": self.lead.id})
        self.assertEqual(created.status_code, 201)
        url = f"/api/voice/calls/{created.json()['id']}/audio-turn"
        values = {"campaign_id": self.active_campaign.id, "sequence": "0"}
        with patch("app.api.routes.voice.transcribe_audio", new_callable=AsyncMock) as provider:
            self.current_user = self.supervisor
            denied = self.client.post(url, data=values, files={"audio": ("fixture.webm", b"fixture", "audio/webm")})
            self.assertEqual(denied.status_code, 403)
            self.current_user = self.admin
            invalid = self.client.post(url, data=values, files={"audio": ("fixture.txt", b"fixture", "text/plain")})
            self.assertEqual(invalid.status_code, 415)
            provider.assert_not_awaited()

    def test_browser_login_sets_httponly_cookie_without_exposing_bearer_token(self):
        app.dependency_overrides.pop(get_current_user)
        headers = {"x-echoai-browser": "1"}
        login = self.client.post("/api/auth/login", json={"email": self.agent.email, "password": "test-pass"}, headers=headers)
        self.assertEqual(login.status_code, 200, login.text)
        self.assertNotIn("access_token", login.json())
        self.assertIn("HttpOnly", login.headers["set-cookie"])
        self.assertIn("SameSite=strict", login.headers["set-cookie"])
        self.assertEqual(self.client.get("/api/auth/session").status_code, 401)
        self.assertEqual(self.client.get("/api/auth/session", headers=headers).status_code, 204)
        self.assertEqual(self.client.post("/api/auth/activity", headers=headers).status_code, 204)
        self.assertEqual(self.client.post("/api/auth/logout", headers=headers).status_code, 204)
        self.assertEqual(self.client.get("/api/auth/session", headers=headers).status_code, 401)

    def test_campaign_history_cannot_be_deleted(self):
        created = self.client.post("/api/calls", json={"campaign_id": self.active_campaign.id, "lead_id": self.lead.id})
        self.assertEqual(created.status_code, 201)
        response = self.client.delete(f"/api/admin/campaigns/{self.active_campaign.id}")
        self.assertEqual(response.status_code, 204)
        session = self.Session()
        self.assertEqual(session.get(Campaign, self.active_campaign.id).status, "archived")
        self.assertIsNotNone(session.get(Lead, self.lead.id))
        self.assertNotEqual(session.get(Call, created.json()["id"]).status, "active")
        session.close()

    def test_closed_campaign_configuration_is_read_only(self):
        self.assertEqual(self.client.post(f"/api/admin/campaigns/{self.active_campaign.id}/complete").status_code, 200)
        updated = self.client.put(f"/api/admin/campaigns/{self.active_campaign.id}", json={"goal": "Changed historical goal"})
        self.assertEqual(updated.status_code, 409)
        self.assertIn("read-only", updated.json()["detail"])
        self.assertEqual(self.client.post(f"/api/admin/campaigns/{self.active_campaign.id}/archive").status_code, 200)
        self.assertEqual(
            self.client.put(f"/api/admin/campaigns/{self.active_campaign.id}", json={"name": "Changed archive"}).status_code,
            409,
        )

    def test_closed_campaign_leads_are_read_only(self):
        self.assertEqual(self.client.post(f"/api/admin/campaigns/{self.active_campaign.id}/complete").status_code, 200)
        created = self.client.post("/api/admin/leads", json={
            "campaign_id": self.active_campaign.id, "name": "Late lead", "contact": "+12025550101",
        })
        self.assertEqual(created.status_code, 409)
        updated = self.client.put(f"/api/admin/leads/{self.lead.id}", json={"status": "follow_up"})
        self.assertEqual(updated.status_code, 409)

    def test_knowledge_scope_is_validated_and_closed_campaign_history_is_read_only(self):
        entry = self.client.post("/api/knowledge", json={
            "campaign_id": self.active_campaign.id, "title": "Campaign FAQ", "category": "faq",
            "content": "Current campaign guidance.", "status": "published",
        })
        self.assertEqual(entry.status_code, 201)
        self.assertEqual(
            self.client.put(f"/api/knowledge/{entry.json()['id']}", json={"campaign_id": str(uuid4())}).status_code,
            404,
        )
        self.assertEqual(self.client.post(f"/api/admin/campaigns/{self.active_campaign.id}/complete").status_code, 200)
        self.assertEqual(
            self.client.put(f"/api/knowledge/{entry.json()['id']}", json={"content": "Changed guidance."}).status_code,
            409,
        )
        self.assertEqual(self.client.delete(f"/api/knowledge/{entry.json()['id']}").status_code, 409)
        self.assertEqual(
            self.client.post("/api/knowledge", json={
                "campaign_id": self.active_campaign.id, "title": "Late FAQ", "category": "faq",
                "content": "This must not change history.", "status": "published",
            }).status_code,
            409,
        )

    def test_campaign_activation_requires_active_script_and_persona(self):
        draft = self.client.post("/api/admin/campaigns", json={
            "name": "Readiness Gate Campaign", "product": "EchoAI", "audience": "Sales teams",
            "goal": "Book a demo", "context": "Use approved product facts only.",
        })
        self.assertEqual(draft.status_code, 201)
        blocked = self.client.post(f"/api/admin/campaigns/{draft.json()['id']}/activate")
        self.assertEqual(blocked.status_code, 409)
        self.assertIn("script and persona", blocked.json()["detail"])

        script = self.client.post("/api/admin/scripts", json={
            "title": "Activation script", "summary": "Ready for activation",
            "content": "Opening node with a clear goal and follow-up pitch instructions for a valid campaign script.",
        })
        persona = self.client.post("/api/admin/personas", json={
            "name": "Professional", "tone": "Clear", "description": "A clear professional persona.",
        })
        self.assertEqual(script.status_code, 201)
        self.assertEqual(persona.status_code, 201)
        attached = self.client.put(f"/api/admin/campaigns/{draft.json()['id']}", json={
            "script_id": script.json()["id"], "persona_id": persona.json()["id"],
        })
        self.assertEqual(attached.status_code, 200)
        blocked_legacy_script = self.client.post(f"/api/admin/campaigns/{draft.json()['id']}/activate")
        self.assertEqual(blocked_legacy_script.status_code, 409)
        self.assertIn("node-based", blocked_legacy_script.json()["detail"])
        valid_content = json.dumps({"nodes": [
            {"id": "opening", "type": "opening", "goal": "Introduce", "prompt": "Introduce the call.", "next_node_ids": ["closing"]},
            {"id": "closing", "type": "closing", "goal": "Confirm next step", "prompt": "Ask for the next step.", "next_node_ids": []},
        ]})
        updated_script = self.client.put(f"/api/admin/scripts/{script.json()['id']}", json={"content": valid_content})
        self.assertEqual(updated_script.status_code, 200)
        blocked_unassigned = self.client.post(f"/api/admin/campaigns/{draft.json()['id']}/activate")
        self.assertEqual(blocked_unassigned.status_code, 409)
        self.assertIn("active agent", blocked_unassigned.json()["detail"])
        assignment = self.client.post(f"/api/admin/campaigns/{draft.json()['id']}/assignments", json={"agent_id": self.agent.id})
        self.assertEqual(assignment.status_code, 200)
        activated = self.client.post(f"/api/admin/campaigns/{draft.json()['id']}/activate")
        self.assertEqual(activated.status_code, 200)
        self.assertEqual(activated.json()["status"], "active")
        self.assertEqual(
            self.client.put(f"/api/admin/scripts/{script.json()['id']}", json={"is_active": False}).status_code,
            409,
        )
        self.assertEqual(
            self.client.put(f"/api/admin/personas/{persona.json()['id']}", json={"is_active": False}).status_code,
            409,
        )
        self.assertEqual(
            self.client.put(f"/api/admin/scripts/{script.json()['id']}", json={"content": valid_content}).status_code,
            409,
        )
        self.assertEqual(
            self.client.put(f"/api/admin/personas/{persona.json()['id']}", json={"tone": "Warm"}).status_code,
            409,
        )
        self.assertEqual(
            self.client.put(f"/api/admin/campaigns/{draft.json()['id']}", json={"goal": "Changed live goal"}).status_code,
            409,
        )
        self.assertEqual(
            self.client.post(f"/api/admin/scripts/{script.json()['id']}/objections", json={
                "category": "price", "trigger_terms": ["price"], "approved_response": "Approved response.",
            }).status_code,
            409,
        )
        paused = self.client.post(f"/api/admin/campaigns/{draft.json()['id']}/pause")
        self.assertEqual(paused.status_code, 200)
        self.assertEqual(
            self.client.put(f"/api/admin/campaigns/{draft.json()['id']}", json={"goal": "Changed paused goal"}).status_code,
            200,
        )

    def test_campaign_references_protect_scripts_and_personas_from_deletion(self):
        script = self.client.post("/api/admin/scripts", json={
            "title": "Retained script", "summary": "Campaign history dependency",
            "content": "A sufficiently long script body retained for historical campaign inspection and audit review.",
        })
        persona = self.client.post("/api/admin/personas", json={
            "name": "Retained persona", "tone": "Helpful", "description": "Campaign history dependency.",
        })
        self.assertEqual(script.status_code, 201)
        self.assertEqual(persona.status_code, 201)
        linked = self.client.put(f"/api/admin/campaigns/{self.draft_campaign.id}", json={
            "script_id": script.json()["id"], "persona_id": persona.json()["id"],
        })
        self.assertEqual(linked.status_code, 200)
        self.assertEqual(self.client.delete(f"/api/admin/scripts/{script.json()['id']}").status_code, 409)
        self.assertEqual(self.client.delete(f"/api/admin/personas/{persona.json()['id']}").status_code, 409)

    def test_campaign_rejects_dangling_script_and_persona_references(self):
        missing_script = self.client.post("/api/admin/campaigns", json={
            "name": "Broken Script Reference", "script_id": str(uuid4()),
        })
        self.assertEqual(missing_script.status_code, 404)
        missing_persona = self.client.put(f"/api/admin/campaigns/{self.draft_campaign.id}", json={"persona_id": str(uuid4())})
        self.assertEqual(missing_persona.status_code, 404)

    def test_agents_only_read_global_and_assigned_campaign_knowledge(self):
        session = self.Session()
        other_campaign = Campaign(id=str(uuid4()), name="Other Campaign", status="draft")
        session.add(other_campaign)
        session.commit()
        session.close()
        assigned_entry = self.client.post("/api/knowledge", json={
            "campaign_id": self.active_campaign.id, "title": "Assigned campaign", "category": "faq",
            "content": "Knowledge for the assigned campaign.", "status": "published",
        })
        other_entry = self.client.post("/api/knowledge", json={
            "campaign_id": other_campaign.id, "title": "Other campaign", "category": "faq",
            "content": "Knowledge for a different campaign.", "status": "published",
        })
        global_entry = self.client.post("/api/knowledge", json={
            "title": "Global knowledge", "category": "faq", "content": "Knowledge available everywhere.", "status": "published",
        })
        self.assertEqual(assigned_entry.status_code, 201)
        self.assertEqual(other_entry.status_code, 201)
        self.assertEqual(global_entry.status_code, 201)

        self.current_user = self.agent
        visible = self.client.get("/api/knowledge")
        self.assertEqual(visible.status_code, 200)
        visible_ids = {item["id"] for item in visible.json()}
        self.assertIn(assigned_entry.json()["id"], visible_ids)
        self.assertIn(global_entry.json()["id"], visible_ids)
        self.assertNotIn(other_entry.json()["id"], visible_ids)
        self.assertEqual(self.client.get(f"/api/knowledge?campaign_id={other_campaign.id}").status_code, 403)

    def test_completing_campaign_stops_live_calls_but_preserves_history(self):
        created = self.client.post("/api/calls", json={"campaign_id": self.active_campaign.id, "lead_id": self.lead.id})
        self.assertEqual(created.status_code, 201)
        call_id = created.json()["id"]
        with self.Session() as db:
            db.add(VoiceSession(id=str(uuid4()), call_id=call_id, room_name="local-test-room",
                                participant_identity="local-agent", status="active"))
            db.commit()

        completed_campaign = self.client.post(f"/api/admin/campaigns/{self.active_campaign.id}/complete")
        self.assertEqual(completed_campaign.status_code, 200)
        self.assertEqual(completed_campaign.json()["status"], "completed")

        call = self.client.get(f"/api/calls/{call_id}")
        self.assertEqual(call.status_code, 200)
        self.assertEqual(call.json()["status"], "stopped")
        self.assertEqual(call.json()["outcome"], "campaign_ended")
        self.assertTrue(call.json()["completed_at"])
        history = self.client.get("/api/calls", params={"status_filter": "terminal"})
        self.assertEqual(history.status_code, 200)
        self.assertIn(call_id, [item["id"] for item in history.json()])
        with self.Session() as db:
            self.assertEqual(db.get(PostCallJob, call_id).stop_media, 1)
            self.assertEqual(db.query(VoiceSession).filter_by(call_id=call_id).one().status, "ending")
        with patch("app.services.post_call.settings") as settings, patch(
            "app.services.post_call.httpx.AsyncClient"
        ) as http_client, patch(
            "app.services.post_call.analyze_terminal_call", new_callable=AsyncMock, return_value={"analysis_status": "ready"}
        ) as analysis:
            settings.voice_worker_url = "http://isolated-worker.invalid"
            settings.voice_worker_secret = "test-secret"
            worker = http_client.return_value.__aenter__.return_value
            worker.post.return_value = MagicMock(status_code=204)
            self.assertTrue(asyncio.run(process_next_job(self.Session)))
            self.assertTrue(worker.post.call_args.args[0].endswith(f"/{call_id}/end"))
            analysis.assert_awaited_once()
        with self.Session() as db:
            self.assertIsNone(db.get(PostCallJob, call_id))
            self.assertEqual(db.query(VoiceSession).filter_by(call_id=call_id).one().status, "ended")

        turn = self.client.post(
            f"/api/calls/{call_id}/turns",
            json={"campaign_id": self.active_campaign.id, "sequence": 1, "speaker": "customer", "transcript": "Can you hear me?"},
        )
        self.assertEqual(turn.status_code, 404)

    def test_paused_campaign_blocks_new_calls_but_allows_live_call_to_finish(self):
        created = self.client.post("/api/calls", json={"campaign_id": self.active_campaign.id, "lead_id": self.lead.id})
        self.assertEqual(created.status_code, 201)
        call_id = created.json()["id"]
        paused = self.client.post(f"/api/admin/campaigns/{self.active_campaign.id}/pause")
        self.assertEqual(paused.status_code, 200)
        self.assertEqual(paused.json()["status"], "paused")
        self.assertEqual(
            self.client.post("/api/calls", json={"campaign_id": self.active_campaign.id, "lead_id": self.lead.id}).status_code,
            409,
        )
        turn = self.client.post(f"/api/calls/{call_id}/turns", json={
            "campaign_id": self.active_campaign.id, "sequence": 1, "speaker": "customer", "transcript": "Please continue.",
        })
        self.assertEqual(turn.status_code, 200)
        completed = self.client.post(f"/api/calls/{call_id}/complete", json={"outcome": "completed"})
        self.assertEqual(completed.status_code, 200)

    def test_supervisor_preferences_are_role_protected_and_persisted(self):
        self.current_user = self.agent
        forbidden = self.client.get("/api/supervisor/preferences")
        self.assertEqual(forbidden.status_code, 403)

        self.current_user = self.supervisor
        initial = self.client.get("/api/supervisor/preferences")
        self.assertEqual(initial.status_code, 200)
        saved = self.client.put("/api/supervisor/preferences", json={
            "refresh_seconds": 30,
            "alert_sounds_enabled": False,
            "in_app_notifications_enabled": True,
            "default_landing_route": "/supervisor/escalations",
        })
        self.assertEqual(saved.status_code, 200)
        self.assertEqual(saved.json()["refresh_seconds"], 30)
        self.assertFalse(saved.json()["alert_sounds_enabled"])

    def test_admin_account_updates_create_security_audit_events(self):
        updated = self.client.put(f"/api/admin/users/{self.agent.id}", json={"status": "inactive"})
        self.assertEqual(updated.status_code, 200)
        events = self.client.get("/api/admin/users/events")
        self.assertEqual(events.status_code, 200)
        self.assertTrue(any(
            event["event"] == "Account status changed" and event["user_email"] == self.agent.email
            for event in events.json()
        ))

    def test_inactive_account_cannot_reuse_an_existing_token(self):
        token = create_access_token(subject=self.agent.id, role=self.agent.role)
        session = self.Session()
        user = session.query(User).filter(User.id == self.agent.id).first()
        user.status = "inactive"
        session.commit()
        credentials = HTTPAuthorizationCredentials(scheme="Bearer", credentials=token)
        with self.assertRaises(HTTPException) as error:
            get_current_user(credentials, session)
        self.assertEqual(error.exception.status_code, 403)
        self.assertEqual(error.exception.detail, "Account is not active")
        session.close()

    def test_final_active_admin_cannot_be_disabled_or_demoted(self):
        disabled = self.client.put(f"/api/admin/users/{self.admin.id}", json={"status": "inactive"})
        self.assertEqual(disabled.status_code, 409)
        demoted = self.client.put(f"/api/admin/users/{self.admin.id}", json={"role": "supervisor"})
        self.assertEqual(demoted.status_code, 409)

    def test_post_call_analysis_parser_accepts_fenced_json_and_rejects_invalid_shapes(self):
        valid_analysis = {
            "summary": "Clear outcome", "start_sentiment": "neutral", "end_sentiment": "positive",
            "overall_sentiment": "positive", "intent": "purchase", "outcome": "converted",
            "toxic_language": [], "objections": ["price"], "extracted_lead_details": {"contact_details": [], "stated_needs": ["proposal"], "timeline": "", "budget_context": "", "decision_maker_context": ""}, "follow_up_recommendation": "Send details.",
        }
        self.assertEqual(
            parse_analysis_response(f"```json\n{json.dumps(valid_analysis)}\n```"),
            valid_analysis,
        )
        with self.assertRaises(VoiceProviderError):
            parse_analysis_response("  {\"overall_sentiment\": \"positive\"}  ")
        with self.assertRaises(VoiceProviderError):
            parse_analysis_response("[\"not\", \"an object\"]")

    def test_temporary_voice_bridge_persists_customer_ai_and_post_call_analysis(self):
        created = self.client.post("/api/calls", json={"campaign_id": self.active_campaign.id, "lead_id": self.lead.id})
        self.assertEqual(created.status_code, 201)
        call_id = created.json()["id"]
        analysis = {
            "summary": "Customer requested a proposal.", "start_sentiment": "neutral", "end_sentiment": "positive",
            "overall_sentiment": "positive", "intent": "purchase", "outcome": "converted",
            "toxic_language": [], "objections": ["price"], "extracted_lead_details": {"contact_details": [], "stated_needs": ["proposal"], "timeline": "", "budget_context": "", "decision_maker_context": ""}, "follow_up_recommendation": "Send the proposal.",
        }
        with patch("app.api.routes.voice.generate_reply", new=AsyncMock(return_value="I can share a proposal.")), \
             patch("app.api.routes.voice.synthesize_audio", new=AsyncMock(return_value="ZmFrZS1hdWRpbw==")), \
             patch("app.api.routes.voice.analyze_call", new=AsyncMock(return_value=analysis)):
            turn = self.client.post(f"/api/voice/calls/{call_id}/text-turn", json={
                "campaign_id": self.active_campaign.id, "sequence": 0, "transcript": "Can you send a proposal?",
            })
            self.assertEqual(turn.status_code, 200)
            self.assertEqual(turn.json()["reply"], "I can share a proposal.")
            self.assertEqual(turn.json()["next_customer_sequence"], 2)
            completed = self.client.post(f"/api/voice/calls/{call_id}/complete-analysis")
            self.assertEqual(completed.status_code, 200)

        persisted = self.client.get(f"/api/calls/{call_id}")
        self.assertEqual(persisted.status_code, 200)
        self.assertEqual(persisted.json()["status"], "completed")
        self.assertEqual([turn["speaker"] for turn in persisted.json()["turns"]], ["customer", "ai"])
        self.assertEqual(persisted.json()["analysis"]["overall_sentiment"], "positive")

    def test_admin_system_settings_persist_and_enforce_call_limit(self):
        saved = self.client.put("/api/admin/settings", json={
            "workspace_name": "Test Workspace", "max_concurrent_calls": 1,
            "default_language": "English", "environment_mode": "Demo",
        })
        self.assertEqual(saved.status_code, 200)
        self.assertEqual(saved.json()["max_concurrent_calls"], 1)
        self.assertNotIn("api_key", str(saved.json()).lower())

        first = self.client.post("/api/calls", json={"campaign_id": self.active_campaign.id, "lead_id": self.lead.id})
        self.assertEqual(first.status_code, 201)
        second = self.client.post("/api/calls", json={"campaign_id": self.active_campaign.id, "lead_id": self.lead.id})
        self.assertEqual(second.status_code, 409)

    def test_admin_can_create_and_assign_a_lead_to_an_agent(self):
        created = self.client.post("/api/admin/leads", json={
            "campaign_id": self.active_campaign.id, "name": "Assigned Lead",
            "contact": "+12025550102", "assigned_agent_id": self.agent.id,
        })
        self.assertEqual(created.status_code, 201)
        leads = self.client.get("/api/agent/leads")
        self.assertEqual(leads.status_code, 200)
        self.assertTrue(any(lead["id"] == created.json()["id"] for lead in leads.json()))

    def test_quick_test_needs_assigned_active_campaign_and_is_excluded_from_analytics(self):
        self.current_user = self.agent
        self.assertEqual(self.client.post("/api/calls", json={"campaign_id": self.active_campaign.id}).status_code, 422)
        self.assertEqual(self.client.post("/api/calls", json={"campaign_id": self.active_campaign.id, "lead_id": self.lead.id, "is_test": True}).status_code, 422)
        result = self.client.post("/api/calls", json={"campaign_id": self.active_campaign.id, "is_test": True})
        self.assertEqual(result.status_code, 201)
        self.assertTrue(result.json()["is_test"])
        call_id = result.json()["id"]
        turn = self.client.post(f"/api/calls/{call_id}/turns", json={"campaign_id": self.active_campaign.id, "sequence": 0, "speaker": "customer", "transcript": "Please tell me more about this campaign."})
        self.assertEqual(turn.status_code, 200)
        escalation = self.client.post(f"/api/calls/{call_id}/escalate", json={"note": "Quick test supervisor request"})
        self.assertEqual(escalation.status_code, 200)
        calls = self.client.get("/api/calls").json()
        self.assertEqual(next(item for item in calls if item["id"] == call_id)["lead_name"], "Quick test (no lead)")
        session = self.Session()
        other = User(id=str(uuid4()), name="Other", email="other@example.com", hashed_password=self.password_hash, role="agent")
        session.add(other)
        session.commit()
        session.close()
        self.current_user = other
        self.assertEqual(self.client.post("/api/calls", json={"campaign_id": self.active_campaign.id, "is_test": True}).status_code, 403)
        self.current_user = self.admin
        overview = self.client.get("/api/analytics/overview").json()
        self.assertEqual(overview["summary"]["calls"], 0)
        self.assertEqual(self.client.get("/api/admin/analytics/campaigns").json()[0]["total_calls"], 0)

    def test_missing_fee_triggers_supervisor_alert_and_safe_reply_without_creating_lead(self):
        self.current_user = self.agent
        call_id = self.client.post("/api/calls", json={"campaign_id": self.active_campaign.id, "is_test": True}).json()["id"]
        with patch("app.api.routes.voice.synthesize_audio", new_callable=AsyncMock, return_value="") as tts, patch("app.api.routes.voice.generate_reply", new_callable=AsyncMock) as llm:
            response = self.client.post(f"/api/voice/calls/{call_id}/text-turn", json={"campaign_id": self.active_campaign.id, "sequence": 0, "transcript": "What is the fee?"})
        self.assertEqual(response.status_code, 200, response.text)
        self.assertEqual(response.json()["escalation"]["reason"], "Requested detail unavailable in approved knowledge")
        self.assertIn("Would you like a supervisor", response.json()["reply"])
        self.assertEqual(llm.await_count, 0)
        self.assertEqual(tts.await_count, 1)
        self.current_user = self.supervisor
        alerts = self.client.get("/api/supervisor/alerts").json()
        self.assertTrue(any(alert["call_id"] == call_id for alert in alerts))
        session = self.Session()
        self.assertIsNone(session.get(Call, call_id).lead_id)
        session.close()

    def test_new_leads_require_valid_phone_number(self):
        base = {"campaign_id": self.active_campaign.id, "name": "New Lead"}
        self.assertEqual(self.client.post("/api/admin/leads", json=base).status_code, 422)
        self.assertEqual(self.client.post("/api/admin/leads", json={**base, "contact": "person@example.com"}).status_code, 422)
        result = self.client.post("/api/admin/leads", json={**base, "contact": "+92 (300) 123-4567"})
        self.assertEqual(result.status_code, 201)
        self.assertEqual(result.json()["contact"], "+923001234567")

    def test_module8_directory_filters_and_lifecycle(self):
        with self.Session() as session:
            session.get(Lead, self.lead.id).contact = "+92 (300) 123-4567"
            other = Lead(id=str(uuid4()), name="Unassigned prospect", campaign_id=self.active_campaign.id)
            session.add(other)
            session.commit()
        self.current_user = self.agent
        root = "/api/crm/leads"
        path = f"{root}/{self.lead.id}"
        self.assertEqual(self.client.get(root, params={"q": "3001234567"}).json()["total"], 1)
        self.assertEqual(self.client.get(root, params={"q": "Unassigned"}).json()["total"], 0)
        self.assertEqual(self.client.get(root, params={"q": "%"}).json()["total"], 0)
        self.assertEqual(self.client.get(root, params={"temperature": "unscored"}).json()["total"], 1)
        self.assertEqual(self.client.put(path + "/status", json={"status": "invented"}).status_code, 422)
        self.assertEqual(self.client.put(path + "/status", json={"status": "qualified"}).status_code, 200)
        self.assertEqual(self.client.put(path + "/status", json={"status": "new"}).status_code, 409)
        events = self.client.get(path).json()["events"]
        self.assertEqual((events[0]["actor_id"], events[0]["previous_value"], events[0]["next_value"]),
                         (self.agent.id, "new", "qualified"))
        self.assertEqual(self.client.put(f"/api/agent/leads/{self.lead.id}", json={"assigned_agent_id": None}).status_code, 403)
        self.current_user = self.admin
        first = self.client.get(root, params={"page_size": 1}).json()
        second = self.client.get(root, params={"page_size": 1, "page": 2}).json()
        self.assertEqual(first["total"], 2)
        self.assertNotEqual(first["items"][0]["id"], second["items"][0]["id"])

    def test_module8_disconnect_queues_and_persists_crm_analysis_once(self):
        self.current_user = self.agent
        call = self.client.post("/api/calls", json={"campaign_id": self.active_campaign.id, "lead_id": self.lead.id}).json()
        call_id = call["id"]
        self.assertEqual(self.client.post(f"/api/calls/{call_id}/turns", json={
            "campaign_id": self.active_campaign.id, "sequence": 0, "speaker": "customer",
            "transcript": "Send the proposal to disconnected@example.com.",
        }).status_code, 200)
        with self.Session() as db:
            db.add(VoiceSession(id=str(uuid4()), call_id=call_id, room_name="fixture",
                                participant_identity="current-agent", status="active"))
            db.commit()
        callback = f"/api/voice/sessions/internal/{call_id}/disconnected"
        header = {"X-EchoAI-Voice-Secret": "fixture-secret"}
        with patch("app.api.routes.voice_sessions.settings", voice_worker_settings := MagicMock()):
            voice_worker_settings.voice_worker_secret = "fixture-secret"
            self.assertEqual(self.client.post(callback, json={"participant_identity": "current-agent"}).status_code, 401)
            self.assertEqual(self.client.post(callback, json={"participant_identity": "old-agent"}, headers=header).status_code, 409)
            for _ in range(2):
                self.assertEqual(self.client.post(callback, json={"participant_identity": "current-agent"}, headers=header).status_code, 200)
        path = f"/api/crm/leads/{self.lead.id}"
        self.assertTrue(self.client.get(path).json()["calls"][0]["analysis_pending"])
        with self.Session() as db:
            self.assertEqual(db.query(PostCallJob).count(), 1)
        result = {"summary": "Customer requested a proposal.", "outcome": "follow_up",
                  "key_points": ["Proposal"], "next_actions": ["Send the proposal"],
                  "follow_up_recommendation": "Send the proposal."}
        with patch("app.services.post_call.analyze_call", new_callable=AsyncMock, return_value=result) as analyzer:
            self.assertTrue(asyncio.run(process_next_job(self.Session)))
            self.assertFalse(asyncio.run(process_next_job(self.Session)))
            analyzer.assert_awaited_once()
            self.assertIn("disconnected@example.com", analyzer.call_args.args[0])
        lead = self.client.get(path).json()
        self.assertEqual(lead["summary"], result["summary"])
        interaction = lead["calls"][0]
        self.assertEqual(interaction["status"], "disconnected")
        self.assertFalse(interaction["analysis_pending"])
        self.assertEqual(interaction["facts"]["contact_details"], ["disconnected@example.com"])
        self.assertEqual(interaction["next_actions"], result["next_actions"])
        self.assertEqual(len(lead["follow_ups"]), 1)

    def test_module8_analysis_follow_up_due_and_reassignment(self):
        self.current_user = self.agent
        call = self.client.post("/api/calls", json={"campaign_id": self.active_campaign.id, "lead_id": self.lead.id}).json()
        call_id = call["id"]
        text = "Email me at fixture@example.com. We need reporting."
        self.assertEqual(self.client.post(f"/api/calls/{call_id}/turns", json={
            "campaign_id": self.active_campaign.id, "sequence": 0, "speaker": "customer", "transcript": text,
        }).status_code, 200)
        path = f"/api/crm/leads/{self.lead.id}"
        analysis = {"summary": "Customer requested reporting.", "outcome": "follow_up",
                    "key_points": ["Reporting"], "next_actions": ["Email details"],
                    "extracted_lead_details": {"stated_needs": ["Reporting"]},
                    "follow_up_recommendation": "Email the reporting details."}
        with patch("app.api.routes.voice.analyze_call", new_callable=AsyncMock, return_value=analysis) as provider:
            self.assertEqual(self.client.post(f"/api/voice/calls/{call_id}/complete-analysis").status_code, 200)
            self.assertEqual(self.client.post(f"/api/voice/calls/{call_id}/complete-analysis").status_code, 200)
            provider.assert_awaited_once()
        lead = self.client.get(path).json()
        self.assertEqual(lead["summary"], analysis["summary"])
        self.assertEqual(lead["calls"][0]["facts"]["contact_details"], ["fixture@example.com"])
        self.assertEqual(lead["calls"][0]["next_actions"], ["Email details"])
        self.assertEqual(len(lead["follow_ups"]), 1)
        task = lead["follow_ups"][0]
        self.assertEqual(task["source_call_id"], call_id)
        self.assertEqual(task["owner_id"], self.agent.id)
        self.assertIsNone(task["due_at"])
        self.assertFalse(task["due"])
        self.assertEqual(self.client.get("/api/crm/reminders").json()["total"], 0)
        self.assertIsNotNone(self.client.get(f"/api/leads/{self.lead.id}/score").json()["current"])
        task_path = f"{path}/follow-ups/{task['id']}"
        self.assertEqual(self.client.put(task_path, json={"due_at": "2000-01-01T10:00:00Z", "note": task["note"]}).status_code, 422)
        due_at = datetime.now(timezone.utc) + timedelta(hours=1)
        schedule = self.client.put(task_path, json={"due_at": due_at.isoformat(), "note": task["note"], "priority": "high"})
        self.assertEqual(schedule.status_code, 200, schedule.text)
        self.assertFalse(schedule.json()["due"])
        with self.Session() as session:
            replacement = User(id=str(uuid4()), name="Replacement", email="replacement@example.com",
                               hashed_password=self.agent.hashed_password, role="agent")
            session.add(replacement)
            session.commit()
        self.current_user = self.admin
        updated = self.client.put(f"/api/admin/leads/{self.lead.id}", json={"assigned_agent_id": replacement.id})
        self.assertEqual(updated.status_code, 200)
        self.current_user = self.agent
        self.assertEqual(self.client.get(path).status_code, 403)
        self.assertEqual(self.client.get(f"{path}/calls/{call_id}").status_code, 403)
        self.assertEqual(self.client.put(task_path + "/status", json={"status": "completed"}).status_code, 403)
        with patch("app.api.routes.crm.utcnow", return_value=due_at.replace(tzinfo=None)):
            self.assertEqual(self.client.get("/api/crm/reminders").json()["total"], 0)
            self.current_user = replacement
            due = self.client.get("/api/crm/reminders").json()
            self.assertEqual(due["items"][0]["id"], task["id"])
            self.assertEqual(due["items"][0]["owner_id"], replacement.id)
            transcript = self.client.get(f"{path}/calls/{call_id}").json()
            self.assertEqual(transcript["turns"][0]["transcript"], text)
            self.assertIsInstance(transcript["turns"][0]["sentiment_score"], float)
            done = self.client.put(task_path + "/status", json={"status": "completed"}).json()
            self.assertEqual(done["completed_by"], replacement.id)
            self.assertEqual(self.client.get("/api/crm/reminders").json()["total"], 0)
            self.assertEqual(self.client.get(path).json()["follow_ups"][0]["status"], "completed")
            self.assertEqual(self.client.put(task_path + "/status", json={"status": "cancelled"}).status_code, 409)

    def test_module7_snapshot_history_and_read_only_score(self):
        path = f"/api/leads/{self.lead.id}/score"
        self.current_user = self.agent
        self.assertIsNone(self.client.get(path).json()["current"])
        self.assertEqual(self.client.post(path + "/recalculate", json={}).status_code, 409)
        self.assertEqual(self.client.put(f"/api/agent/leads/{self.lead.id}", json={"score": 99}).status_code, 422)
        call = self.client.post("/api/calls", json={"campaign_id": self.active_campaign.id, "lead_id": self.lead.id}).json()
        finished = self.client.post(f"/api/calls/{call['id']}/complete", json={"outcome": "converted"})
        self.assertEqual(finished.status_code, 200, finished.text)
        score = self.client.get(path).json()["current"]
        self.assertEqual(score["score"], 65)
        self.assertEqual(score["call_id"], call["id"])
        self.assertEqual(score["source"], "call_finished")
        self.assertEqual(self.client.get(f"/api/agent/leads/{self.lead.id}").json()["score"], 65)
        self.current_user = self.supervisor
        recalculated = self.client.post(path + "/recalculate", json={}).json()
        self.assertEqual(recalculated["current"]["actor_id"], self.supervisor.id)
        self.assertEqual(recalculated["current"]["source"], "requested")
        self.assertEqual(len(recalculated["history"]), 2)
        with self.Session() as session:
            session.get(Lead, self.lead.id).assigned_agent_id = None
            session.commit()
        self.current_user = self.agent
        self.assertEqual(self.client.get(path).status_code, 403)
        self.assertEqual(self.client.post(path + "/recalculate", json={}).status_code, 403)

    def test_module7_sentiment_proportions_use_all_filtered_calls(self):
        with self.Session() as session:
            for index, (day, scores) in enumerate([
                (1, [0.4, 0.6]), (1, [0.2]), (1, [0]), (1, [-0.2]), (2, []),
            ]):
                call_id = f"sentiment-fixture-{index}"
                session.add(Call(id=call_id, campaign_id=self.active_campaign.id,
                                 started_at=datetime(2026, 1, day)))
                for turn, score in enumerate(scores):
                    session.add(TurnIntelligence(id=str(uuid4()), call_id=call_id,
                                                 call_turn_id=f"{call_id}-{turn}", sentiment_score=score))
            session.add(Call(id="other-campaign-call", campaign_id=self.draft_campaign.id,
                             started_at=datetime(2026, 1, 1)))
            session.commit()

        params = {"start": "2026-01-01", "end": "2026-01-03", "campaign_id": self.active_campaign.id}
        response = self.client.get("/api/analytics/overview", params=params)
        self.assertEqual(response.status_code, 200, response.text)
        data = response.json()
        self.assertEqual(data["sentiment"], {"positive": 2, "neutral": 1, "negative": 1, "unknown": 1})
        self.assertEqual(data["sentiment_shares"], {"positive": 40, "neutral": 20, "negative": 20, "unknown": 20})
        self.assertEqual(data["trend"][0]["sentiment_shares"],
                         {"positive": 50, "neutral": 25, "negative": 25, "unknown": 0})
        self.assertEqual(data["trend"][1]["sentiment_shares"],
                         {"positive": 0, "neutral": 0, "negative": 0, "unknown": 100})
        self.assertEqual(data["trend"][2]["sentiment_shares"], dict.fromkeys(data["sentiment"]))
        params["start"] = "2026-01-03"
        self.assertEqual(self.client.get("/api/analytics/overview", params=params).json()["sentiment_shares"],
                         dict.fromkeys(data["sentiment"]))

    def test_module7_filtered_analytics_uses_persisted_calls_and_role_scope(self):
        self.current_user = self.agent
        call = self.client.post("/api/calls", json={"campaign_id": self.active_campaign.id, "lead_id": self.lead.id}).json()
        turn = self.client.post(f"/api/calls/{call['id']}/turns", json={
            "campaign_id": self.active_campaign.id, "sequence": 0, "speaker": "customer",
            "transcript": "This is too expensive.",
        })
        self.assertEqual(turn.status_code, 200, turn.text)
        self.assertEqual(self.client.post(f"/api/calls/{call['id']}/complete", json={"outcome": "won"}).status_code, 200)
        path = "/api/analytics/overview"
        self.assertEqual(self.client.get(path).status_code, 403)
        day = self.client.get(f"/api/calls/{call['id']}").json()["started_at"][:10]
        for actor in (self.admin, self.supervisor):
            self.current_user = actor
            response = self.client.get(path, params={"start": day, "end": day, "campaign_id": self.active_campaign.id})
            self.assertEqual(response.status_code, 200, response.text)
            data = response.json()
            self.assertEqual(data["summary"]["calls"], 1)
            self.assertEqual(data["summary"]["conversion_rate"], 100.0)
            self.assertEqual(data["trend"][0]["calls"], 1)
            self.assertEqual(sum(data["sentiment"].values()), 1)
            self.assertEqual({item["stage"]: item["leads"] for item in data["funnel"]}["Converted"], 1)
            self.assertEqual(data["objections"][0]["category"], "price_budget")
            self.assertEqual(data["objections"][0]["success_rate"], 100.0)
            self.assertEqual(data["agents"][0]["id"], self.agent.id)
            self.assertIsNotNone(data["agents"][0]["average_lead_score"])
        self.assertEqual(self.client.get(path, params={"end": "2001-01-01"}).json()["summary"]["calls"], 0)
        self.assertEqual(self.client.get(path, params={"campaign_id": self.draft_campaign.id}).json()["summary"]["calls"], 0)
        self.assertEqual(self.client.get(path, params={"start": "2026-02-01", "end": "2026-01-01"}).status_code, 422)

    def test_lead_assignment_rejects_inactive_agents(self):
        self.client.put(f"/api/admin/users/{self.agent.id}", json={"status": "inactive"})
        rejected = self.client.post("/api/admin/leads", json={
            "campaign_id": self.active_campaign.id, "name": "Inactive Assignment",
            "contact": "+12025550103", "assigned_agent_id": self.agent.id,
        })
        self.assertEqual(rejected.status_code, 422)
        self.assertIn("active agent", rejected.json()["detail"])

    def test_turn_uses_campaign_knowledge_objection_guidance_and_escalation_workflow(self):
        script_content = json.dumps({"nodes": [
            {"id": "opening", "type": "opening", "goal": "Introduce", "prompt": "Introduce the offer.", "next_node_ids": ["pitch"]},
            {"id": "pitch", "type": "pitch", "goal": "Explain value", "prompt": "Explain value.", "next_node_ids": []},
        ]})
        script = self.client.post("/api/admin/scripts", json={
            "title": "Test node script", "content": script_content, "summary": "Node-based test script",
        })
        persona = self.client.post("/api/admin/personas", json={
            "name": "Test persona", "tone": "Helpful", "description": "A concise testing persona.",
        })
        self.assertEqual(script.status_code, 201)
        self.assertEqual(persona.status_code, 201)
        paused = self.client.post(f"/api/admin/campaigns/{self.active_campaign.id}/pause")
        self.assertEqual(paused.status_code, 200)
        attached = self.client.put(f"/api/admin/campaigns/{self.active_campaign.id}", json={
            "script_id": script.json()["id"], "persona_id": persona.json()["id"],
            "product": "EchoAI", "audience": "Sales teams", "goal": "Book a demo", "context": "Use approved facts only.",
        })
        self.assertEqual(attached.status_code, 200)
        objection = self.client.post(f"/api/admin/scripts/{script.json()['id']}/objections", json={
            "category": "price", "trigger_terms": ["price"], "approved_response": "The price includes onboarding support.",
        })
        self.assertEqual(objection.status_code, 201)
        reactivated = self.client.post(f"/api/admin/campaigns/{self.active_campaign.id}/activate")
        self.assertEqual(reactivated.status_code, 200)
        global_knowledge = self.client.post("/api/knowledge", json={
            "title": "Global price guidance", "category": "faq", "content": "Price guidance from global knowledge.", "status": "published",
        })
        campaign_knowledge = self.client.post("/api/knowledge", json={
            "campaign_id": self.active_campaign.id, "title": "Campaign price guidance", "category": "faq",
            "content": "Price guidance for this campaign.", "status": "published",
        })
        self.assertEqual(global_knowledge.status_code, 201)
        self.assertEqual(campaign_knowledge.status_code, 201)

        created = self.client.post("/api/calls", json={"campaign_id": self.active_campaign.id, "lead_id": self.lead.id})
        self.assertEqual(created.status_code, 201)
        out_of_order = self.client.post(f"/api/calls/{created.json()['id']}/turns", json={
            "campaign_id": self.active_campaign.id, "sequence": 3, "speaker": "customer",
            "transcript": "This should be rejected before changing call state.",
        })
        self.assertEqual(out_of_order.status_code, 422)
        turn = self.client.post(f"/api/calls/{created.json()['id']}/turns", json={
            "campaign_id": self.active_campaign.id, "sequence": 1, "speaker": "customer",
            "transcript": "The price is too high; I need a human supervisor.",
        })
        self.assertEqual(turn.status_code, 200)
        self.assertEqual(turn.json()["next_sequence"], 2)
        self.assertEqual(turn.json()["approved_objection_response"], "The price includes onboarding support.")
        self.assertEqual(turn.json()["retrieval_context"][0]["id"], campaign_knowledge.json()["id"])
        self.assertIn("Customer requested human", turn.json()["escalation"]["reason"])

        repeated_turn = self.client.post(f"/api/calls/{created.json()['id']}/turns", json={
            "campaign_id": self.active_campaign.id, "sequence": 2, "speaker": "customer",
            "transcript": "I still need a human supervisor.",
        })
        self.assertEqual(repeated_turn.status_code, 200)
        self.assertEqual(repeated_turn.json()["escalation"]["id"], turn.json()["escalation"]["id"])
        duplicate_turn = self.client.post(f"/api/calls/{created.json()['id']}/turns", json={
            "campaign_id": self.active_campaign.id, "sequence": 2, "speaker": "customer",
            "transcript": "I still need a human supervisor.",
        })
        self.assertEqual(duplicate_turn.status_code, 409)
        alerts = self.client.get("/api/supervisor/alerts")
        self.assertEqual(len(alerts.json()), 1)

        self.current_user = self.supervisor
        acknowledged = self.client.post(
            f"/api/supervisor/alerts/{turn.json()['escalation']['id']}/acknowledge",
            json={"note": "Supervisor reviewing customer request."},
        )
        self.assertEqual(acknowledged.status_code, 200)
        self.assertEqual(acknowledged.json()["status"], "acknowledged")
        resolved = self.client.post(
            f"/api/supervisor/alerts/{turn.json()['escalation']['id']}/resolve",
            json={"note": "Customer request completed."},
        )
        self.assertEqual(resolved.status_code, 200)
        self.assertEqual(resolved.json()["status"], "resolved")
        self.assertEqual(
            self.client.post(f"/api/supervisor/alerts/{turn.json()['escalation']['id']}/acknowledge", json={"note": "Late action"}).status_code,
            409,
        )
        self.assertEqual(
            self.client.post(f"/api/supervisor/alerts/{turn.json()['escalation']['id']}/takeover", json={"note": "Late action"}).status_code,
            409,
        )

    def test_agent_can_request_manual_escalation_with_audit_event(self):
        self.current_user = self.agent
        call = self.client.post("/api/calls", json={"campaign_id": self.active_campaign.id, "lead_id": self.lead.id})
        self.assertEqual(call.status_code, 201)
        requested = self.client.post(f"/api/calls/{call.json()['id']}/escalate", json={"note": "Customer asked to speak with a manager."})
        self.assertEqual(requested.status_code, 200)
        self.assertEqual(requested.json()["severity"], "high")

        self.current_user = self.supervisor
        alerts = self.client.get("/api/supervisor/alerts")
        self.assertEqual(alerts.status_code, 200)
        self.assertEqual(alerts.json()[0]["events"][0]["action"], "manual_request")

    def test_takeover_only_assigns_ownership_after_worker_confirms_join(self):
        self.current_user = self.agent
        call = self.client.post("/api/calls", json={"campaign_id": self.active_campaign.id, "lead_id": self.lead.id})
        self.assertEqual(call.status_code, 201)
        call_id = call.json()["id"]
        alert = self.client.post(f"/api/calls/{call_id}/escalate", json={"note": "Customer requested a supervisor."})
        self.assertEqual(alert.status_code, 200)
        session = self.Session()
        session.add(VoiceSession(
            id=str(uuid4()), call_id=call_id, room_name=f"echoai-call-{call_id}",
            participant_identity="echoai-agent-test", status="active",
        ))
        session.commit(); session.close()

        self.current_user = self.supervisor
        worker = MagicMock(); worker.raise_for_status.return_value = None
        with patch("app.api.routes.voice_sessions.settings") as settings, patch(
            "app.api.routes.voice_sessions.httpx.post", return_value=worker
        ) as post:
            settings.voice_worker_url = "http://isolated-worker.invalid"
            taken = self.client.post(f"/api/supervisor/alerts/{alert.json()['id']}/takeover", json={"note": "Taking over live audio."})
            self.assertEqual(taken.status_code, 200)
            self.assertTrue(taken.json()["takeover_requested"])
            post.assert_not_called()
            with self.Session() as db:
                state = db.query(CallState).filter_by(call_id=call_id).one()
                self.assertIsNone(state.takeover_actor_id)
                self.assertEqual(state.takeover_pending_actor_id, self.supervisor.id)
            import httpx
            post.side_effect = httpx.ConnectError("simulated worker outage")
            rejected = self.client.post(f"/api/voice/sessions/{call_id}/takeover/confirm")
            self.assertEqual(rejected.status_code, 503)
            with self.Session() as db:
                self.assertIsNone(db.query(CallState).filter_by(call_id=call_id).one().takeover_actor_id)
            post.side_effect = None
            confirmed = self.client.post(f"/api/voice/sessions/{call_id}/takeover/confirm")
            self.assertEqual(confirmed.status_code, 200, confirmed.text)
            self.assertTrue(post.call_args.args[0].endswith(f"/api/internal/sessions/{call_id}/takeover"))
        state_session = self.Session()
        state = state_session.query(CallState).filter(CallState.call_id == call_id).first()
        self.assertEqual(state.takeover_actor_id, self.supervisor.id)
        self.assertTrue(state.takeover_participant_identity.startswith(f"echoai-supervisor-{self.supervisor.id}"))
        state_session.close()

    def test_supervisor_observer_receives_listen_only_session_for_active_call(self):
        """Simulate the browser's monitor request without requiring a LiveKit server."""
        self.current_user = self.agent
        created = self.client.post("/api/calls", json={"campaign_id": self.active_campaign.id, "lead_id": self.lead.id})
        self.assertEqual(created.status_code, 201)
        call_id = created.json()["id"]
        session = self.Session()
        session.add(VoiceSession(id=str(uuid4()), call_id=call_id, room_name=f"echoai-call-{call_id}", participant_identity="echoai-agent-test", status="active"))
        session.commit(); session.close()

        self.current_user = self.supervisor
        with patch("app.api.routes.voice_sessions.settings") as settings:
            settings.livekit_url = "wss://simulated-livekit.example"
            settings.livekit_api_key = "test-key"
            settings.livekit_api_secret = "test-secret-with-at-least-thirty-two-bytes"
            observed = self.client.post(f"/api/voice/sessions/{call_id}/observe", json={})
        self.assertEqual(observed.status_code, 200)
        self.assertEqual(observed.json()["room_name"], f"echoai-call-{call_id}")
        self.assertTrue(observed.json()["participant_identity"].startswith(f"echoai-observer-{self.supervisor.id}"))
        self.assertTrue(observed.json()["participant_token"])
        claims = jwt.decode(observed.json()["participant_token"], "test-secret-with-at-least-thirty-two-bytes", algorithms=["HS256"], options={"verify_aud": False})
        self.assertFalse(claims["video"]["canPublish"])

    def test_call_controls_and_supervisor_whispers_are_persisted(self):
        self.current_user = self.agent
        call = self.client.post("/api/calls", json={"campaign_id": self.active_campaign.id, "lead_id": self.lead.id})
        self.assertEqual(call.status_code, 201)
        call_id = call.json()["id"]
        held = self.client.post(f"/api/calls/{call_id}/controls", json={"action": "hold"})
        self.assertEqual(held.status_code, 200)
        self.assertTrue(held.json()["is_held"])
        blocked_turn = self.client.post(f"/api/calls/{call_id}/turns", json={
            "campaign_id": self.active_campaign.id, "sequence": 0, "speaker": "customer", "transcript": "Can you hear me?",
        })
        self.assertEqual(blocked_turn.status_code, 409)
        self.assertEqual(self.client.post(f"/api/calls/{call_id}/controls", json={"action": "resume"}).status_code, 200)

        self.current_user = self.supervisor
        whisper = self.client.post(f"/api/calls/{call_id}/supervisor-messages", json={"message": "Ask one clarifying question before offering a discount."})
        self.assertEqual(whisper.status_code, 201)
        self.current_user = self.agent
        messages = self.client.get(f"/api/calls/{call_id}/supervisor-messages")
        self.assertEqual(messages.status_code, 200)
        self.assertEqual(messages.json()[0]["message"], "Ask one clarifying question before offering a discount.")

    def test_objection_guidance_can_be_updated_and_deleted_before_campaign_use(self):
        script = self.client.post("/api/admin/scripts", json={
            "title": "Editable objections", "summary": "Draft guidance",
            "content": json.dumps({"nodes": [
                {"id": "opening", "type": "opening", "goal": "Open", "prompt": "Open the call.", "next_node_ids": ["closing"]},
                {"id": "closing", "type": "closing", "goal": "Close", "prompt": "Close the call.", "next_node_ids": []},
            ]}),
        })
        self.assertEqual(script.status_code, 201)
        created = self.client.post(f"/api/admin/scripts/{script.json()['id']}/objections", json={
            "node_id": "opening", "category": "price", "trigger_terms": ["price"], "approved_response": "Original response.",
        })
        self.assertEqual(created.status_code, 201)
        updated = self.client.put(f"/api/admin/scripts/{script.json()['id']}/objections/{created.json()['id']}", json={
            "approved_response": "Updated approved response.", "trigger_terms": ["cost", "pricing"],
        })
        self.assertEqual(updated.status_code, 200)
        self.assertEqual(updated.json()["trigger_terms"], ["cost", "pricing"])
        self.assertEqual(self.client.delete(f"/api/admin/scripts/{script.json()['id']}/objections/{created.json()['id']}").status_code, 204)

    def test_campaign_activation_preserves_script_and_persona_snapshots(self):
        script = self.client.post("/api/admin/scripts", json={
            "title": "Snapshot script", "summary": "Initial version",
            "content": json.dumps({"nodes": [
                {"id": "opening", "type": "opening", "goal": "Open", "prompt": "Initial opening.", "next_node_ids": ["closing"]},
                {"id": "closing", "type": "closing", "goal": "Close", "prompt": "Initial close.", "next_node_ids": []},
            ]}),
        })
        persona = self.client.post("/api/admin/personas", json={"name": "Snapshot persona", "tone": "Friendly", "description": "Initial behavior."})
        self.assertEqual(script.status_code, 201)
        self.assertEqual(persona.status_code, 201)
        attached = self.client.put(f"/api/admin/campaigns/{self.draft_campaign.id}", json={
            "script_id": script.json()["id"], "persona_id": persona.json()["id"],
            "product": "EchoAI", "audience": "Sales teams", "goal": "Book a demo", "context": "Use approved facts only.",
        })
        self.assertEqual(attached.status_code, 200)
        self.assertEqual(self.client.post(f"/api/admin/campaigns/{self.draft_campaign.id}/assignments", json={"agent_id": self.agent.id}).status_code, 200)
        active = self.client.post(f"/api/admin/campaigns/{self.draft_campaign.id}/activate")
        self.assertEqual(active.status_code, 200)
        self.assertIn("Initial opening.", active.json()["script_snapshot_json"])
        self.assertIn("Initial behavior.", active.json()["persona_snapshot_json"])

    def test_agents_are_scoped_to_their_assigned_leads_and_calls(self):
        self.current_user = self.agent
        self.assertEqual(
            self.client.post("/api/calls", json={"campaign_id": self.active_campaign.id}).status_code,
            422,
        )
        created = self.client.post("/api/calls", json={"campaign_id": self.active_campaign.id, "lead_id": self.lead.id})
        self.assertEqual(created.status_code, 201)
        call_id = created.json()["id"]

        session = self.Session()
        other_agent = User(
            id=str(uuid4()), name="Other Agent", email="other-agent@example.com",
            hashed_password=hash_password("test-pass"), role="agent",
        )
        other_lead = Lead(
            id=str(uuid4()), campaign_id=self.active_campaign.id, name="Other Lead",
            assigned_agent_id=other_agent.id,
        )
        session.add_all([other_agent, other_lead])
        session.commit()
        session.close()

        visible_leads = self.client.get("/api/agent/leads")
        self.assertEqual(visible_leads.status_code, 200)
        self.assertEqual([item["id"] for item in visible_leads.json()], [self.lead.id])

        self.current_user = other_agent
        self.assertEqual(self.client.get(f"/api/calls/{call_id}").status_code, 403)
        self.assertEqual(self.client.get(f"/api/agent/leads/{self.lead.id}").status_code, 403)
        self.assertEqual(
            self.client.post(
                f"/api/calls/{call_id}/turns",
                json={"campaign_id": self.active_campaign.id, "sequence": 1, "speaker": "customer", "transcript": "Hello"},
            ).status_code,
            403,
        )

        self.current_user = self.supervisor
        self.assertEqual(self.client.get(f"/api/calls/{call_id}").status_code, 200)
        self.assertEqual(
            self.client.post(
                f"/api/calls/{call_id}/turns",
                json={"campaign_id": self.active_campaign.id, "sequence": 1, "speaker": "customer", "transcript": "Hello"},
            ).status_code,
            403,
        )


if __name__ == "__main__":
    unittest.main()
