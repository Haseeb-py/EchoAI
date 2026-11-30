"""Build a local, clearly synthetic EchoAI demo database. No providers are used."""

import argparse
import json
import os
from datetime import datetime, timedelta, timezone
from pathlib import Path
import sqlite3
from uuid import NAMESPACE_URL, uuid5


def fixture_id(name):
    return str(uuid5(NAMESPACE_URL, f"echoai-demo-v1/{name}"))


DOMAIN = "echoai-demo.example.com"
ADMIN_EMAIL = f"admin@{DOMAIN}"
PASSWORD = "DemoOnly123!"

CAMPAIGNS = (
    ("reporting", "Reporting Pilot", "Northstar Reports", "active", 9),
    ("onboarding", "Team Onboarding", "Northstar Onboarding", "active", 8),
    ("renewal", "Renewal Check-in", "Northstar Support", "paused", 5),
    ("workshop", "Workshop Enrollment", "Northstar Workshops", "archived", 6),
    ("expansion", "Workspace Expansion", "Northstar Workspaces", "draft", 0),
)

SCENARIOS = (
    ("converted", "converted", "This is great. We are ready to proceed.", "Accepted a pilot for the operations team.", ""),
    ("follow_up", "follow_up", "That is too expensive for our budget. Could we review a smaller pilot?", "Budget is tight; requested a smaller pilot.", "Prepare the small-team pilot comparison."),
    ("follow_up", "qualified", "This looks useful. Can you share the reporting plan next week?", "Qualified the reporting need and agreed to review options.", "Review the reporting plan with the team lead."),
    ("lost", "lost", "Please don't call me again. This has been a frustrating experience.", "Declined and explicitly requested no further contact.", ""),
    ("follow_up", "follow_up", "We need approval from our manager before we can commit.", "Interested, but a manager must approve the decision.", "Prepare an approval brief."),
    ("converted", "converted", "The pricing was a concern, but I am ready to proceed.", "Accepted the proposed next step after clarifying the scope.", ""),
    ("lost", "lost", "No thanks. Our team is not interested this quarter.", "Declined the current offer without an opt-out.", ""),
)

NAMES = (
    "Arborline Studio", "Bluequill Workshop", "Cedarloop Labs", "Driftloom Studio",
    "Emberpath Works", "Fablebrick Studio", "Glassfern Labs", "Harborquill Works",
    "Inkmeadow Studio",
)


def existing_fixture(path):
    if not path.exists():
        return False
    try:
        with sqlite3.connect(path.as_uri() + "?mode=ro", uri=True) as conn:
            admin = conn.execute("SELECT email FROM users WHERE id=?", (fixture_id("user/admin"),)).fetchone()
    except sqlite3.Error:
        admin = None
    if admin != (ADMIN_EMAIL,):
        raise ValueError("Refusing to write to an existing database that is not an EchoAI demo fixture.")
    return True


def seed():
    from app.main import app  # noqa: F401 - initialize the local schema
    from app.core.security import hash_password
    from app.db.session import SessionLocal
    from app.models.campaign import Campaign
    from app.models.operations import (Call, CallState, CallTurn, EscalationAlert, EscalationEvent, FollowUp,
                                       KnowledgeEntry, Lead, LeadEvent, ObjectionEntry, SupervisorMessage)
    from app.models.persona import Persona
    from app.models.script import Script
    from app.models.security import SecurityEvent
    from app.models.user import User
    from app.services.cognitive_intelligence import aggregate_call_experience, persist_turn_intelligence
    from app.services.lead_scoring import refresh_lead_score
    from app.services.sales_intelligence import aggregate_call_sales_intelligence, persist_turn_sales_intelligence

    now = datetime.now(timezone.utc).replace(tzinfo=None, microsecond=0)
    created = now - timedelta(days=42)
    password = hash_password(PASSWORD)
    users = {login: User(id=fixture_id(f"user/{login}"), email=f"{login}@{DOMAIN}",
                         name=f"Demo {name}", hashed_password=password, role=role, created_at=created)
             for login, name, role in (("admin", "Administrator", "admin"), ("supervisor", "Supervisor", "supervisor"),
                                       ("agent", "Agent Riley", "agent"), ("agent2", "Agent Casey", "agent"))}
    with SessionLocal() as db:
        db.add_all(users.values())
        for slug, label, product, status, count in CAMPAIGNS:
            nodes = [
                {"id": "opening", "type": "opening", "goal": "Introduce the pilot",
                 "prompt": f"Introduce {product} and ask permission to continue.", "next_node_ids": ["discovery"]},
                {"id": "discovery", "type": "discovery", "goal": "Confirm the team's needs",
                 "prompt": "Ask how the team works today and what would make a pilot useful.", "next_node_ids": ["closing"]},
                {"id": "closing", "type": "closing", "goal": "Agree a next step",
                 "prompt": "Confirm only the next step the prospect agreed to.", "next_node_ids": []},
            ]
            script = Script(id=fixture_id(f"script/{slug}"), title=f"[Demo] {label} script",
                            summary="Fictional sales walkthrough.", content=json.dumps({"nodes": nodes}))
            persona = Persona(id=fixture_id(f"persona/{slug}"), name=f"[Demo] {label} advisor",
                              tone="Warm and consultative", description="Use approved facts and respect opt-outs.")
            closed = now - timedelta(days=2) if status == "archived" else None
            campaign = Campaign(
                id=fixture_id(f"campaign/{slug}"), name=f"[Demo] {label}", product=product, status=status,
                goal="Agree a practical next step.", audience="Fictional operations teams",
                context="Demonstration data only. Do not contact any lead.", script_id=script.id, persona_id=persona.id,
                created_at=created, updated_at=closed or now, activated_at=created + timedelta(days=1) if status != "draft" else None,
                completed_at=closed, archived_at=closed + timedelta(hours=1) if closed else None,
                script_snapshot_json=json.dumps({"id": script.id, "title": script.title, "content": script.content}) if status != "draft" else "{}",
                persona_snapshot_json=json.dumps({"id": persona.id, "name": persona.name, "tone": persona.tone,
                                                  "description": persona.description}) if status != "draft" else "{}",
            )
            db.add_all([script, persona, campaign, KnowledgeEntry(
                id=fixture_id(f"knowledge/{slug}"), campaign_id=campaign.id, title=f"[Demo] {product} pilot FAQ",
                category="faq", content="Confirm pilot size before discussing price. Offer a scope review, not an unapproved discount.",
                status="approved", created_at=created, updated_at=created,
            ), ObjectionEntry(
                id=fixture_id(f"objection/{slug}"), script_id=script.id, node_id="discovery", category="price",
                trigger_terms_json='["budget", "expensive"]', approved_response="Let's compare a smaller pilot before discussing price.",
                created_at=created,
            )])

            for index in range(count):
                key = f"{slug}/{index}"
                second_agent = (index % 3 == 1 and index != 1) or (slug == "onboarding" and index in {0, 1})
                agent = users["agent2" if second_agent else "agent"]
                live = status == "active" and index == 0
                no_call = status == "active" and index == count - 1
                outcome, disposition, remark, summary, recommendation = SCENARIOS[index % len(SCENARIOS)]
                contact = f"{slug}-{index + 1}@{DOMAIN}"
                lead = Lead(id=fixture_id(f"lead/{key}"), campaign_id=campaign.id, assigned_agent_id=agent.id,
                            name=f"[Demo] {NAMES[index]} — {label}", contact=contact, created_at=created + timedelta(days=2),
                            status="new" if live or no_call else disposition, summary="" if live or no_call else summary)
                db.add_all([lead, LeadEvent(id=fixture_id(f"assignment/{key}"), lead_id=lead.id, actor_id=users["admin"].id,
                                            action="assigned", next_value=agent.id, created_at=lead.created_at)])
                if no_call:
                    continue
                started = now - (timedelta(minutes=5 + index) if live else timedelta(
                    days=(index * 3 + (3 if status == "archived" else 0)) % 28, minutes=40 + index * 11))
                completed = None if live else started + timedelta(minutes=3 + index % 4)
                risk = live and slug == "reporting"
                if live:
                    remark = ("I am very frustrated. I want to speak with a supervisor." if risk
                              else "How would a pilot work for a team of twelve?")
                first_remark = f"We have twelve people and are evaluating {product}. My test contact is {contact}."
                call = Call(
                    id=fixture_id(f"call/{key}"), campaign_id=campaign.id, lead_id=lead.id, agent_id=agent.id,
                    status="active" if live else ("disconnected" if index == 4 else "completed"),
                    started_at=started, completed_at=completed, outcome=None if live else outcome, summary="" if live else summary,
                    follow_up_recommendation="" if live else recommendation,
                    analysis_json=json.dumps({} if live else {
                        "analysis_status": "ready", "summary": summary, "key_points": [summary],
                        "next_actions": [recommendation] if recommendation else [],
                        "extracted_lead_details": {"contact_details": [contact], "stated_needs": ["Pilot for a twelve-person team"]},
                    }),
                )
                db.add_all([call, CallState(call_id=call.id, current_node_id="discovery" if live else "closing",
                                           completed_node_ids_json='["opening"]', updated_at=completed or now)])
                for seq, (speaker, phrase) in enumerate((
                    ("ai", f"Hello, let's discuss a pilot for {product}."),
                    ("customer", first_remark),
                    ("ai", "What would you need to know before choosing a next step?"),
                    ("customer", remark),
                )):
                    turn = CallTurn(id=fixture_id(f"turn/{key}/{seq}"), call_id=call.id, sequence=seq,
                                    speaker=speaker, transcript=phrase, occurred_at=started + timedelta(seconds=24 * seq))
                    db.add(turn)
                    if speaker == "customer":
                        cognitive, _ = persist_turn_intelligence(db, call, turn, commit=False)
                        sales, _ = persist_turn_sales_intelligence(db, call, turn, cognitive, commit=False)
                        cognitive.created_at = sales.created_at = turn.occurred_at
                db.flush()
                experience = aggregate_call_experience(db, call, commit=False)
                aggregate_call_sales_intelligence(db, call, commit=False)
                if not live:
                    analysis = json.loads(call.analysis_json)
                    for field in ("start_sentiment", "end_sentiment", "overall_sentiment"):
                        analysis[field] = getattr(experience, field)
                    call.analysis_json = json.dumps(analysis)
                    refresh_lead_score(db, lead.id, actor_id=agent.id, source="demo_seed", finished_call_id=call.id)
                    db.add(LeadEvent(id=fixture_id(f"status/{key}"), lead_id=lead.id, actor_id=agent.id,
                                     action="status_changed", previous_value="new", next_value=disposition, created_at=completed))
                    if index % len(SCENARIOS) == 3:
                        lead.suppressed_at, lead.suppressed_contact = completed, contact
                if recommendation and completed:
                    done = index % 4 == 2 or status == "archived"
                    if done:
                        due = completed + timedelta(hours=1)
                    elif index == 1:
                        due = now - timedelta(minutes=20)
                    elif index % 2 == 0:
                        due = now + timedelta(days=2)
                    else:
                        due = None
                    db.add(FollowUp(id=fixture_id(f"follow-up/{key}"), lead_id=lead.id, source_call_id=call.id,
                                    owner_id=agent.id, note=recommendation, priority="high" if index == 1 else "normal",
                                    status="completed" if done else "pending", due_at=due, created_at=completed,
                                    completed_at=due if done else None, completed_by=users["supervisor"].id if done else None))
                if risk or (completed and index == 3):
                    alert = EscalationAlert(
                        id=fixture_id(f"alert/{key}"), call_id=call.id, campaign_id=campaign.id,
                        reason="Customer requested a supervisor" if risk else "Explicit opt-out flagged for supervisor review",
                        severity="high", status="new" if risk else "resolved", created_at=started + timedelta(seconds=72),
                        acknowledged_at=None if risk else completed, resolved_at=None if risk else completed,
                        resolution_note="" if risk else "Opt-out recorded. No further contact.",
                    )
                    db.add(alert)
                    for action in ("auto_triggered",) if risk else ("auto_triggered", "acknowledge", "resolve"):
                        db.add(EscalationEvent(id=fixture_id(f"alert/{key}/{action}"), alert_id=alert.id,
                                               actor_id=agent.id if action == "auto_triggered" else users["supervisor"].id,
                                               action=action, note="[Demo] Simulated escalation activity.",
                                               created_at=alert.created_at if action == "auto_triggered" else completed))
                if risk:
                    db.add(SupervisorMessage(id=fixture_id(f"coaching/{key}"), call_id=call.id,
                                             supervisor_id=users["supervisor"].id,
                                             message="[Demo] Acknowledge the concern and offer the supervisor handoff.",
                                             created_at=started + timedelta(minutes=2)))
        for role, event, severity, hours in (("agent", "Login successful", "info", 2),
                                             ("agent2", "Login failed", "warning", 6),
                                             ("supervisor", "Login successful", "info", 3),
                                             ("admin", "Call history export", "info", 8)):
            db.add(SecurityEvent(id=fixture_id(f"security/{role}"), actor_id=users[role].id, user_email=users[role].email,
                                 event=event, severity=severity, context="[Demo] Simulated audit entry.", created_at=now - timedelta(hours=hours)))
        db.commit()


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--database", type=Path, required=True, help="Explicit path ending in echoai-demo.db")
    args = parser.parse_args()
    path = args.database.resolve()
    if path.name != "echoai-demo.db" or not path.parent.is_dir() or args.database.is_symlink():
        parser.error("Choose a local directory and a database named echoai-demo.db.")
    if os.getenv("ECHOAI_ENV", "").strip().lower() == "production":
        parser.error("Demo data cannot be installed in production.")
    try:
        if existing_fixture(path):
            print(f"Demo fixture already exists; no changes made: {path}")
            return
    except ValueError as error:
        parser.error(str(error))
    os.environ["PYTHON_DOTENV_DISABLED"] = "1"
    os.environ["DATABASE_URL"] = f"sqlite:///{path.as_posix()}"
    seed()
    print(f"Seeded local demo fixture: {path}")


if __name__ == "__main__":
    main()
