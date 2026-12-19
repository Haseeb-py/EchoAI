"""Aggregate a UTC call cohort without inferring events from chart defaults."""

from collections import Counter, defaultdict
import json
from datetime import date, datetime, time, timedelta

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.models.campaign import Campaign
from app.models.cognitive import TurnIntelligence
from app.models.lead_score import LeadScore
from app.models.operations import Call, EscalationAlert, Lead
from app.models.sales import TurnSalesIntelligence
from app.models.user import User
from app.services.lead_scoring import CONVERTED, LOST, TERMINAL, normalized_outcome

STAGES = ("Contacted", "Qualified", "Nurture", "Converted", "Lost")
SENTIMENT_LABELS = ("positive", "neutral", "negative", "unknown")


def rate(numerator: int, denominator: int) -> float | None:
    return round(100 * numerator / denominator, 1) if denominator else None


def sentiment_shares(counts: Counter) -> dict[str, float | None]:
    total = sum(counts.values())
    return {label: rate(counts[label], total) for label in SENTIMENT_LABELS}


def summarize_calls(db: Session, start: date, end: date, campaign_id: str | None) -> dict:
    query = select(Call).where(Call.is_test.is_(False), Call.started_at >= datetime.combine(start, time.min),
                               Call.started_at < datetime.combine(end + timedelta(days=1), time.min))
    if campaign_id:
        query = query.where(Call.campaign_id == campaign_id)
    calls = list(db.scalars(query.order_by(Call.started_at, Call.id)))
    cohort = query.with_only_columns(Call.id)
    sentiment = defaultdict(list)
    for row in db.scalars(select(TurnIntelligence).where(TurnIntelligence.call_id.in_(cohort))):
        sentiment[row.call_id].append(row.sentiment_score)
    objections = defaultdict(set)
    for row in db.scalars(select(TurnSalesIntelligence).where(TurnSalesIntelligence.call_id.in_(cohort))):
        categories = json.loads(row.objection_types_json or "[]")
        objections[row.call_id].update(category for category in [row.objection_type, *categories]
                                        if category not in {"", "none"})
    escalation_counts = Counter(db.scalars(select(EscalationAlert.call_id).where(EscalationAlert.call_id.in_(cohort))))

    campaign_names = dict(db.execute(select(Campaign.id, Campaign.name)).all())
    agent_names = dict(db.execute(select(User.id, User.name).where(User.id.in_(
        query.with_only_columns(Call.agent_id).where(Call.agent_id.is_not(None)),
    ))).all())
    lead_ids = {call.lead_id for call in calls if call.lead_id}
    leads = {lead.id: lead for lead in db.scalars(select(Lead).where(Lead.id.in_(lead_ids)))}
    scored = set(db.scalars(select(LeadScore.lead_id).where(LeadScore.lead_id.in_(lead_ids)).distinct()))
    metrics = {
        "sentiment": Counter(dict.fromkeys(SENTIMENT_LABELS, 0)),
        "daily": defaultdict(Counter), "campaigns": defaultdict(list), "agents": defaultdict(list),
        "objections": defaultdict(Counter), "leads": defaultdict(list),
    }
    sentiment_labels = {}
    for call in calls:
        scores = sentiment.get(call.id)
        mean = sum(scores) / len(scores) if scores else None
        label = "unknown" if mean is None else "positive" if mean >= .2 else "negative" if mean <= -.2 else "neutral"
        sentiment_labels[call.id] = label
        metrics["sentiment"][label] += 1
        metrics["daily"][call.started_at.date()][label] += 1
        metrics["campaigns"][call.campaign_id].append(call)
        metrics["agents"][call.agent_id].append(call)
        if call.lead_id:
            metrics["leads"][call.lead_id].append(call)
        if call.status in TERMINAL:
            for category in objections[call.id]:
                metrics["objections"][category]["handled"] += 1
                metrics["objections"][category]["converted"] += normalized_outcome(call.outcome) in CONVERTED

    def totals(group: list[Call]) -> dict:
        handled = sum(call.status in TERMINAL for call in group)
        converted = sum(call.status in TERMINAL and normalized_outcome(call.outcome) in CONVERTED for call in group)
        ids = {call.lead_id for call in group} & scored & leads.keys()
        labels = Counter(sentiment_labels[call.id] for call in group)
        measured = len(group) - labels["unknown"]
        return {"calls": len(group), "handled": handled, "converted": converted,
                "conversion_rate": rate(converted, handled),
                "escalations": sum(escalation_counts[call.id] for call in group),
                "positive_sentiment_rate": rate(labels["positive"], measured),
                "negative_sentiment_rate": rate(labels["negative"], measured),
                "average_lead_score": round(sum(leads[key].score for key in ids) / len(ids), 1) if ids else None}

    funnel = Counter(dict.fromkeys(STAGES, 0))
    for lead_id, history in metrics["leads"].items():
        outcomes = {normalized_outcome(call.outcome) for call in history if call.status in TERMINAL}
        status = leads[lead_id].status if lead_id in leads else ""
        stage = ("Converted" if outcomes & CONVERTED else "Lost" if outcomes & LOST or status == "lost"
                 else "Nurture" if status == "follow_up" else "Qualified" if status == "qualified" else "Contacted")
        funnel[stage] += 1

    days = (start + timedelta(days=index) for index in range((end - start).days + 1))
    return {
        "start": start, "end": end, "summary": totals(calls),
        "campaign_options": [{"id": key, "name": name} for key, name in sorted(campaign_names.items(), key=lambda item: item[1])],
        "trend": [{
            "date": day, "calls": sum(metrics["daily"][day].values()),
            **{label: metrics["daily"][day][label] for label in SENTIMENT_LABELS},
            "sentiment_shares": sentiment_shares(metrics["daily"][day]),
        } for day in days],
        "sentiment": dict(metrics["sentiment"]),
        "sentiment_shares": sentiment_shares(metrics["sentiment"]),
        "funnel": [{"stage": stage, "leads": funnel[stage]} for stage in STAGES],
        "objections": [{"category": key, **counts, "success_rate": rate(counts["converted"], counts["handled"])}
                       for key, counts in sorted(metrics["objections"].items())],
        "campaigns": [{"id": key, "name": campaign_names.get(key, "Unknown campaign"), **totals(group)}
                      for key, group in metrics["campaigns"].items()],
        "agents": [{"id": key, "name": agent_names.get(key, "Unassigned"), **totals(group)}
                   for key, group in metrics["agents"].items()],
    }
