"""Build a local, clearly synthetic EchoAI demo database. No providers are used."""

import argparse
from contextlib import closing
import json
import os
from datetime import datetime, timedelta, timezone
from pathlib import Path
from random import Random
import sqlite3
from uuid import NAMESPACE_URL, uuid5


def fixture_id(name):
    return str(uuid5(NAMESPACE_URL, f"echoai-demo-v1/{name}"))


DOMAIN = "echoai-demo.example.com"
DEMO_APPLICATION_ID = 0x4543484F  # SQLite file marker: ECHO
DEMO_USERS = (
    ("admin", "Administrator", "admin", "AdminPass123"),
    ("supervisor", "Supervisor", "supervisor", "SupervisorPass123"),
    ("agent", "Agent Riley", "agent", "AgentPass123"),
    ("agent2", "Agent Casey", "agent", "AgentPass123"),
)

CAMPAIGNS = (
    ("reporting", "Reporting Pilot", "Northstar Reports", "active", 129, 38, 14, "automated weekly reports"),
    ("onboarding", "Team Onboarding", "Northstar Onboarding", "active", 119, 31, 10, "guided workspace setup"),
    ("renewal", "Renewal Check-in", "Northstar Support", "paused", 108, 48, 30, "priority ticket triage"),
    ("workshop", "Workshop Enrollment", "Northstar Workshops", "archived", 96, 26, 7, "hands-on training sessions"),
    ("expansion", "Workspace Expansion", "Northstar Workspaces", "active", 91, 20, 21, "shared workspace capacity"),
    ("handover", "Quarterly Handover", "Northstar Handover", "draft", 0, 0, 12, "structured handover checklists"),
)

SCENARIOS = (
    ("converted", "converted", "This is great. We are ready to proceed.", "Accepted a pilot for the operations team.", ""),
    ("follow_up", "follow_up", "That is too expensive for our budget. Could we review a smaller pilot?", "Budget is tight; requested a smaller pilot.", "Prepare the small-team pilot comparison."),
    ("follow_up", "qualified", "This looks useful. Can we review the pilot plan next week?", "Qualified the team's needs and agreed to review options.", "Review the pilot plan with the team lead."),
    ("lost", "lost", "Please don't call me again. This has been a frustrating experience.", "Declined and explicitly requested no further contact.", ""),
    ("follow_up", "follow_up", "We need approval from our manager before we can commit.", "Interested, but a manager must approve the decision.", "Prepare an approval brief."),
    ("converted", "converted", "The full rollout is too expensive, but the smaller pilot is a great fit. I'm ready to proceed.", "Accepted a smaller pilot after raising a budget objection.", ""),
    ("lost", "lost", "No thanks. Our team is not interested this quarter.", "Declined the current offer without an opt-out.", ""),
    ("converted", "converted", "I needed to ask my manager, and now we're ready to proceed. This is excellent.", "Received manager approval and accepted the pilot.", ""),
    ("follow_up", "qualified", "How do I know it is reliable? I'm interested if we can see a sample.", "Asked for proof of reliability before deciding.", "Review the example workflow at the next check-in."),
    ("follow_up", "follow_up", "We are too busy this week. Could you call later?", "Deferred the decision because of a workload peak.", "Check back at the agreed time."),
    ("lost", "lost", "This is not a fit. We already have a tool that covers this.", "Existing tool covers the team's needs.", ""),
    ("follow_up", "qualified", "I'm not sure. Could you clarify what the pilot includes?", "Requested a clearer explanation of pilot scope.", "Walk through the approved pilot scope."),
    ("converted", "converted", "I thought this might not work for our team, but the example answered my concern. Excellent. Please sign me up.", "Confirmed enrollment after reviewing a sample workflow.", ""),
)

ORGANIZATIONS = (
    "Arborline", "Bluequill", "Cedarloop", "Driftloom", "Emberpath",
    "Fablebrick", "Glassfern", "Harborquill", "Inkmeadow", "Juniperfold",
    "Kiteweave", "Lumenbrook", "Mossquarry", "Novafern", "Orchardveil",
)
TEAM_TYPES = ("Studio", "Workshop", "Labs", "Works", "Collective", "Group", "Guild", "Office", "Team")


def existing_fixture(path):
    if not path.exists():
        return False
    try:
        with closing(sqlite3.connect(path.as_uri() + "?mode=ro", uri=True)) as conn:
            if conn.execute("PRAGMA application_id").fetchone() == (DEMO_APPLICATION_ID,):
                return True
            admin = conn.execute("SELECT email FROM users WHERE id=?", (fixture_id("user/admin"),)).fetchone()
    except sqlite3.Error:
        admin = None
    if admin == (f"admin@{DOMAIN}",):
        raise ValueError("This is an older demo fixture; it was not changed. Clear ECHOAI_DEMO_DATABASE to use the new default workspace, or choose a new database path.")
    raise ValueError("Refusing to write to an existing database that is not an EchoAI demo fixture.")


def seed():
    from app.main import app  # noqa: F401 - initialize the local schema
    from app.core.security import hash_password
    from app.db.session import SessionLocal
    from app.models.campaign import Campaign
    from app.models.knowledge import KnowledgeFile
    from app.models.operations import (Call, CallState, CallTurn, EscalationAlert, EscalationEvent, FollowUp,
                                       KnowledgeEntry, Lead, LeadEvent, ObjectionEntry, SupervisorMessage)
    from app.models.persona import Persona
    from app.models.script import Script
    from app.models.security import SecurityEvent
    from app.models.user import User
    from app.services.cognitive_intelligence import aggregate_call_experience, persist_turn_intelligence
    from app.services.knowledge import index_entry, mark_knowledge_changed
    from app.services.lead_scoring import refresh_lead_score
    from app.services.sales_intelligence import aggregate_call_sales_intelligence, persist_turn_sales_intelligence

    now = datetime.now(timezone.utc).replace(tzinfo=None, microsecond=0)
    rng = Random(704)
    created = now - timedelta(days=42)
    users = {login: User(id=fixture_id(f"user/{login}"), email=f"{login}@echoai.com",
                         name=f"Demo {name}", hashed_password=hash_password(password), role=role, created_at=created)
             for login, name, role, password in DEMO_USERS}
    with SessionLocal() as db:
        db.add_all(users.values())
        for slug, label, product, status, count, conversion_weight, pilot_days, use_case in CAMPAIGNS:
            nodes = [
                {"id": "opening", "type": "opening", "goal": "Introduce the pilot",
                 "prompt": f"Introduce {product} and ask permission to continue.", "next_node_ids": ["discovery"]},
                {"id": "discovery", "type": "discovery", "goal": "Confirm the team's needs",
                 "prompt": f"Ask how the team handles {use_case} and who signs off on a pilot.", "next_node_ids": ["closing"]},
                {"id": "closing", "type": "closing", "goal": "Agree a next step",
                 "prompt": "Confirm only the next step the prospect agreed to.", "next_node_ids": []},
            ]
            script = Script(id=fixture_id(f"script/{slug}"), title=f"[Demo] {label} script",
                            summary="Fictional sales walkthrough.", content=json.dumps({"nodes": nodes}))
            persona = Persona(id=fixture_id(f"persona/{slug}"), name=f"[Demo] {label} advisor",
                              tone="Warm and consultative", description="Use approved facts and respect opt-outs.")
            closed = now - timedelta(days=3) if status == "archived" else None
            paused = now - timedelta(days=2) if status == "paused" else None
            campaign = Campaign(
                id=fixture_id(f"campaign/{slug}"), name=f"[Demo] {label}", product=product, status=status,
                goal=f"Qualify a pilot for {use_case}.", audience="Fictional operations teams",
                context="Demonstration data only. Do not contact any lead.", script_id=script.id, persona_id=persona.id,
                created_at=created, updated_at=closed or paused or now, activated_at=created + timedelta(days=1) if status != "draft" else None,
                completed_at=closed, archived_at=closed + timedelta(hours=1) if closed else None,
                script_snapshot_json=json.dumps({"id": script.id, "title": script.title, "content": script.content}) if status != "draft" else "{}",
                persona_snapshot_json=json.dumps({"id": persona.id, "name": persona.name, "tone": persona.tone,
                                                  "description": persona.description}) if status != "draft" else "{}",
            )
            db.add_all([script, persona, campaign, ObjectionEntry(
                id=fixture_id(f"objection/{slug}"), script_id=script.id, node_id="discovery", category="price",
                trigger_terms_json='["budget", "expensive"]', approved_response="Let's compare a smaller pilot before discussing price.",
                created_at=created,
            )])
            for scope, title, body in (
                ("campaign", "Pilot policy", f"{product} includes a {pilot_days}-day pilot for {use_case}. "
                 "The pilot clock starts after the kickoff checklist is signed. Pilot access ends automatically; "
                 "there is no automatic conversion to a paid plan."),
                ("script", "Eligibility and approvals", f"{product} pilot eligibility requires a named team owner "
                 "and two participants. Confirm the participant count before offering a scope review. "
                 "Declined pilots and opt-outs must not be reopened without fresh permission."),
            ):
                content = f"[Demo] {product}: {title}\n\n{body}\n\nFictional terms for the EchoAI demonstration only."
                entry = KnowledgeEntry(
                    id=fixture_id(f"knowledge/{slug}/{scope}"), title=f"[Demo] {product} {title}",
                    campaign_id=campaign.id if scope == "campaign" else None,
                    script_id=script.id if scope == "script" else None,
                    filename=f"{slug}-{scope}-demo.txt", category="faq", content=content,
                    status="published" if status != "draft" else "draft",
                    created_at=created, updated_at=created,
                )
                db.add_all([entry, KnowledgeFile(entry_id=entry.id, data=content.encode())])
                if entry.status == "published":
                    index_entry(db, entry)

            for index in range(count):
                key = f"{slug}/{index}"
                second_agent = (index % 3 == 1 and index != 1) or (slug == "onboarding" and index in {0, 1})
                agent = users["agent2" if second_agent else "agent"]
                live = slug in {"reporting", "onboarding"} and index == 0
                no_call = status == "active" and index == count - 1
                ticket = rng.randrange(100)
                choices = (0, 5, 7, 12) if ticket < conversion_weight else (
                    (3, 6, 10) if ticket >= 79 else (1, 2, 4, 8, 9, 11))
                scenario = 1 if index == 1 else 3 if index == 3 else rng.choice(choices)
                outcome, disposition, remark, summary, recommendation = SCENARIOS[scenario]
                name = f"{ORGANIZATIONS[index % len(ORGANIZATIONS)]} {TEAM_TYPES[index // len(ORGANIZATIONS)]}"
                seats = (6, 8, 12, 16, 24, 32)[index % 6]
                contact = f"{slug}-{index + 1}@{DOMAIN}"
                lead = Lead(id=fixture_id(f"lead/{key}"), campaign_id=campaign.id, assigned_agent_id=agent.id,
                            name=f"[Demo] {name} — {label}", contact=contact, created_at=created + timedelta(days=2),
                            status="new" if live or no_call else disposition, summary="" if live or no_call else summary)
                db.add_all([lead, LeadEvent(id=fixture_id(f"assignment/{key}"), lead_id=lead.id, actor_id=users["admin"].id,
                                            action="assigned", next_value=agent.id, created_at=lead.created_at)])
                if no_call:
                    continue
                # Keep finished calls inside the default 30-day analytics window.
                # Active campaigns skew recent; closed campaigns have no later calls.
                min_age = 4 if closed else 3 if paused else 0
                age = min_age + int(rng.random() ** (1.35 if status == "active" else 1) * (28 - min_age))
                started = now - (timedelta(minutes=5 + index) if live else timedelta(
                    days=age, minutes=rng.randrange(30, 1000)))
                completed = None if live else started + timedelta(minutes=rng.randrange(3, 10))
                risk = live and slug == "reporting"
                if live:
                    remark = ("I am very frustrated. I want to speak with a supervisor." if risk
                              else "How would a pilot work for a team of twelve?")
                first_remark = f"We have {seats} people and are evaluating {product} for {use_case}. My test contact is {contact}."
                call = Call(
                    id=fixture_id(f"call/{key}"), campaign_id=campaign.id, lead_id=lead.id, agent_id=agent.id,
                    status="active" if live else ("disconnected" if index % 19 == 4 and outcome != "converted" else "completed"),
                    started_at=started, completed_at=completed, outcome=None if live else outcome, summary="" if live else summary,
                    follow_up_recommendation="" if live else recommendation,
                    analysis_json=json.dumps({} if live else {
                        "analysis_status": "ready", "summary": summary, "key_points": [summary, f"{seats} participants; needs {use_case}."],
                        "next_actions": [recommendation] if recommendation else [],
                        "extracted_lead_details": {"contact_details": [contact], "stated_needs": [f"{use_case} for a team of {seats}"]},
                    }),
                )
                db.add_all([call, CallState(call_id=call.id, current_node_id="discovery" if live else "closing",
                                           completed_node_ids_json='["opening"]', updated_at=completed or now)])
                for seq, (speaker, phrase) in enumerate((
                    ("ai", f"Hello, let's discuss a pilot for {product}."),
                    ("customer", first_remark),
                    ("ai", "What would you need to know before choosing a next step?"),
                    ("customer", remark),
                    *((("ai", "Understood. I will record your decision and only the next step we agreed on."),) if not live else ()),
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
                    if scenario == 3:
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
                if risk or (completed and scenario == 3 and index % 4 == 3):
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
        mark_knowledge_changed(db)
        db.connection().exec_driver_sql(f"PRAGMA application_id = {DEMO_APPLICATION_ID}")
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
