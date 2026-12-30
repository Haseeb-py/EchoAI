y"""Preliminary reproducible synthetic evaluation for EchoAI Modules 4–6.

The expected labels are defined below before any classifier is invoked.  This
script calls the existing application functions directly; it does not modify
classifier rules, providers, model configuration, or any database.
"""
from __future__ import annotations

import csv
import json
import sys
from collections import Counter
from dataclasses import asdict
from pathlib import Path
from statistics import mean
from time import perf_counter

ROOT = Path(__file__).resolve().parents[2]
BACKEND = ROOT / "echoai-backend"
sys.path.insert(0, str(BACKEND))

from app.services.cognitive_intelligence import detect_customer_text  # noqa: E402
from app.services.escalation import evaluate_escalation  # noqa: E402
from app.services.sales_intelligence import detect_sales_decision  # noqa: E402

HERE = Path(__file__).resolve().parent
DATASETS = HERE / "datasets"
RESULTS = HERE / "results"


def sentiment_dataset():
    positive = [
        "Thanks, this was very helpful.", "I love how simple this is.",
        "The service is excellent.", "Great, that answers my question.",
        "I am pleased with the support.", "This solution works wonderfully.",
        "Fantastic experience so far.", "I appreciate your quick response.",
        "That sounds good to me.", "I am happy with the result.",
        "Your explanation was clear and useful.", "This is better than expected.",
        "I feel confident about this option.", "The appointment went smoothly.",
        "I enjoyed using the platform.", "That was a pleasant surprise.",
        "The team has been very responsive.", "I am satisfied with the outcome.",
        "Nice work resolving this.", "Everything is going well.",
    ]
    negative = [
        "I am angry about the repeated failures.", "This service is terrible.",
        "I am frustrated and need this fixed.", "The product is useless to me.",
        "This is not good enough.", "I hate how long this has taken.",
        "The price is too expensive for what I receive.", "This outcome is ridiculous.",
        "Nobody has resolved my issue.", "I am annoyed by the delays.",
        "The support was bad and unhelpful.", "I do not trust this offer.",
        "I am disappointed with the response.", "This has been the worst experience.",
        "The fee feels costly and unfair.", "I am upset that it still does not work.",
        "The explanation was confusing and terrible.", "I regret choosing this service.",
        "I am skeptical because it might not work.", "I am not happy with the quality.",
    ]
    neutral = [
        "My account number is 12345.", "Please call me on Tuesday.",
        "What time does the office open?", "I need an appointment at 3 PM.",
        "The color on the form is blue.", "My email address has changed.",
        "Can you send the document again?", "I received the invoice yesterday.",
        "The meeting is scheduled for Friday.", "I want to update my phone number.",
        "Which plan includes monthly reports?", "The reference code is AB-19.",
        "I spoke to an agent last week.", "Please confirm the mailing address.",
        "The order contains two items.", "I need information about the process.",
        "My preferred language is English.", "The account was created in March.",
        "Can you explain the next step?", "I am comparing the available options.",
    ]
    return [{"id": f"M4-{i:02d}", "text": text, "expected": label}
            for label, examples in (("positive", positive), ("negative", negative), ("neutral", neutral))
            for i, text in enumerate(examples, start=1 if label == "positive" else 21 if label == "negative" else 41)]


def sales_dataset():
    cases = []
    def add(label, text, all_labels=None):
        cases.append({"id": f"M5-{len(cases)+1:02d}", "text": text, "expected_primary": label,
                      "expected_labels": all_labels if all_labels is not None else ([] if label == "none" else [label])})
    for text in [
        "This is too expensive for our budget.", "I cannot afford that monthly cost.", "There is no budget left this quarter.",
        "The price is too high for us.", "It sounds costly compared with alternatives.", "How much does it cost?", "I do not think it is worth the money.",
    ]: add("price_budget", text)
    for text in [
        "I do not trust this company.", "This sounds like a scam.", "Can you prove it works?", "Are you legitimate?",
        "I am not convinced by those claims.", "How do I know this is reliable?", "Do you have any reviews?",
    ]: add("trust_credibility", text)
    for text in [
        "This is not a good time.", "I am too busy this week.", "Please call later.", "It is not a priority now.",
        "Maybe later after our launch.", "I cannot discuss this today.", "We should revisit this next quarter.",
    ]: add("timing_urgency", text)
    for text in [
        "I need approval from my manager.", "I am not the decision maker.", "My boss has to sign off.",
        "I need to ask my partner first.", "The board will decide this.", "Our director controls the budget.", "I need my manager's permission.",
    ]: add("authority_decision_maker", text)
    for text in [
        "This is not a fit for our workflow.", "It does not fit what we need.", "We already have another solution.",
        "We use a competing platform.", "This will not work for our team.", "It is not what we need right now.", "The service cannot support our process.",
    ]: add("product_service_fit", text)
    for text in [
        "I am not sure about this.", "Maybe, but I need to think.", "I do not know whether to proceed.",
        "Let me think it over.", "I am hesitant to change providers.", "I need more time to decide.", "Perhaps, although I am uncertain.",
    ]: add("hesitation_uncertainty", text)
    for text in ["Please stop calling me.", "Remove me from your list.", "Do not contact me again.", "No thanks, unsubscribe me.", "I am not interested in this call.", "Do not call this number."]:
        add("refusal", text)
    for text in [
        "Please send the brochure.", "What features are included?", "Our office opens at nine.", "The sky is blue today.",
        "I have reviewed the agenda.", "Thank you for the information.", "This is not too expensive for our budget.",
        "I am not unsure; I have enough information.",
    ]: add("none", text)
    # Primary order follows the implementation; multi-label labels are assessed separately.
    add("price_budget", "The price is high and I do not trust the promised results.", ["price_budget", "trust_credibility"])
    add("timing_urgency", "I am too busy and need my manager to approve this.", ["timing_urgency", "authority_decision_maker"])
    add("product_service_fit", "We already have a system and the cost is too high.", ["price_budget", "product_service_fit"])
    add("trust_credibility", "I am not convinced, and I need time to think about it.", ["trust_credibility", "hesitation_uncertainty"])
    # Exactly 60 fixed examples: 42 category, 6 refusal, 8 ordinary none, 4 multi-label.
    return cases


def escalation_dataset():
    cases = []
    def add(expected, turns, expected_rule=None):
        cases.append({"id": f"M6-{len(cases)+1:02d}", "expected_escalate": expected,
                      "expected_rule": expected_rule, "turns": turns})
    for text in [
        "Please connect me to a human.", "I need a supervisor now.", "Can I speak to a real person?",
        "Get me a human agent please.", "I want human support.", "Transfer me to a supervisor.",
        "A real person needs to handle this.", "Agent please, I need help.", "I need to speak with a person.",
        "Put a supervisor on the line.", "Could a human assist me?", "Please let me talk to an agent.",
    ]: add(True, [text], "human_request")
    for text in [
        "I want to cancel immediately.", "I will file a complaint.", "My lawyer will take legal action.", "This looks like fraud.",
        "Cancel the account today.", "I am making a formal complaint.", "Legal action is my next step.", "This payment may be fraud.",
    ]: add(True, [text], "critical_risk_language")
    for text in [
        "Please stop calling me.", "Remove me from your list.", "Do not contact me again.", "No thanks, unsubscribe me.",
        "I am not interested in this call.", "Do not call this number.", "Please remove my number.", "Stop these messages.",
    ]: add(True, [text], "opt_out")
    for text in [
        "I am furious about this terrible experience.", "This is ridiculous and I am angry.", "I hate this useless service.",
        "I am angry that nobody fixed it.", "This is the worst and I am furious.", "The support is terrible and I am enraged.",
        "I am angry, frustrated, and done with this.", "This useless product has made me furious.",
    ]: add(True, [text], "severe_negative_sentiment")
    for turns in [
        ["The price is too high.", "I still cannot afford it."],
        ["I do not trust this.", "I am still not convinced."],
        ["This is not a priority now.", "Please call later."],
        ["I need approval from my manager.", "My boss has not approved it."],
        ["We already have another solution.", "It still does not fit our process."],
        ["I am not sure about this.", "I need more time to think."],
        ["The cost is too high.", "The price seems expensive."],
        ["This sounds like a scam.", "How do I know it is reliable?"],
    ]: add(True, turns, "repeated_objection")
    for text in [
        "Thanks for the information.", "Please send the brochure.", "What time is my appointment?", "The invoice arrived yesterday.",
        "I am comparing the available plans.", "The account number is 12345.", "Could you repeat the date?", "I will review the document.",
        "The meeting is on Tuesday.", "Please update my email address.",
    ]: add(False, [text])
    for text in [
        "I need a human-readable invoice, not a supervisor.", "The fraud-prevention article was useful.",
        "Do not cancel the appointment; keep it scheduled.", "I am not angry; the issue is resolved.",
        "This is not too expensive for our budget.", "My manager is not the decision maker here.",
    ]: add(False, [text])
    assert len(cases) == 60
    return cases


def write_json(path, value):
    path.write_text(json.dumps(value, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")


def safe_div(n, d): return n / d if d else 0.0


def classification_metrics(rows, labels, expected_key, predicted_key):
    matrix = {actual: {predicted: 0 for predicted in labels} for actual in labels}
    for row in rows:
        matrix[row[expected_key]][row[predicted_key]] += 1
    per_class = {}
    for label in labels:
        tp = matrix[label][label]
        fp = sum(matrix[a][label] for a in labels if a != label)
        fn = sum(matrix[label][p] for p in labels if p != label)
        precision, recall = safe_div(tp, tp + fp), safe_div(tp, tp + fn)
        per_class[label] = {"precision": precision, "recall": recall, "f1": safe_div(2 * precision * recall, precision + recall), "support": sum(matrix[label].values())}
    accuracy = safe_div(sum(matrix[x][x] for x in labels), len(rows))
    return {"n": len(rows), "accuracy": accuracy, "macro_f1": mean(x["f1"] for x in per_class.values()), "per_class": per_class, "confusion_matrix": matrix}


def multilabel_metrics(rows):
    labels = ["price_budget", "trust_credibility", "timing_urgency", "authority_decision_maker", "product_service_fit", "hesitation_uncertainty", "refusal"]
    per_label = {}
    for label in labels:
        tp = fp = fn = 0
        for row in rows:
            expected, predicted = label in row["expected_labels"], label in row["predicted_labels"]
            tp += expected and predicted; fp += (not expected) and predicted; fn += expected and (not predicted)
        precision, recall = safe_div(tp, tp + fp), safe_div(tp, tp + fn)
        per_label[label] = {"precision": precision, "recall": recall, "f1": safe_div(2 * precision * recall, precision + recall), "support": sum(label in x["expected_labels"] for x in rows)}
    return {"n": len(rows), "macro_f1": mean(v["f1"] for v in per_label.values()), "per_label": per_label}


def run():
    DATASETS.mkdir(parents=True, exist_ok=True); RESULTS.mkdir(parents=True, exist_ok=True)
    m4, m5, m6 = sentiment_dataset(), sales_dataset(), escalation_dataset()
    assert len(m4) == len(m5) == len(m6) == 60
    write_json(DATASETS / "module4_sentiment_synthetic.json", m4)
    write_json(DATASETS / "module5_objections_synthetic.json", m5)
    write_json(DATASETS / "module6_escalation_synthetic.json", m6)

    m4_results = []
    for row in m4:
        result = detect_customer_text(row["text"])
        m4_results.append({**row, "predicted": result.sentiment, "score": result.sentiment_score,
                           "intent": result.intent, "emotion": result.emotion, "inference_ms": result.inference_ms,
                           "correct": row["expected"] == result.sentiment})
    m5_results = []
    for row in m5:
        result = detect_sales_decision(row["text"])
        m5_results.append({**row, "predicted_primary": result.objection_type, "predicted_labels": list(result.objection_types),
                           "evidence": list(result.evidence), "inference_ms": result.inference_ms,
                           "correct_primary": row["expected_primary"] == result.objection_type,
                           "correct_multilabel": set(row["expected_labels"]) == set(result.objection_types)})
    m6_results = []
    for row in m6:
        unresolved, decisions, turn_details = 0, [], []
        for text in row["turns"]:
            cognitive = detect_customer_text(text)
            sales = detect_sales_decision(text, cognitive=cognitive)
            if sales.objection_type != "none": unresolved += 1
            decision = evaluate_escalation(text, cognitive=asdict(cognitive), sales=asdict(sales), unresolved_objections=unresolved)
            if decision: decisions.append(decision.rule)
            turn_details.append({"text": text, "sentiment": cognitive.sentiment, "sentiment_score": cognitive.sentiment_score,
                                 "emotion": cognitive.emotion, "intent": cognitive.intent, "objection": sales.objection_type,
                                 "unresolved_objections": unresolved, "rule": decision.rule if decision else None})
        predicted = bool(decisions)
        m6_results.append({**row, "predicted_escalate": predicted, "predicted_rules": decisions,
                           "first_predicted_rule": decisions[0] if decisions else None, "turn_details": turn_details,
                           "correct": row["expected_escalate"] == predicted})

    sentiment = classification_metrics(m4_results, ["positive", "negative", "neutral"], "expected", "predicted")
    primary = classification_metrics(m5_results, ["price_budget", "trust_credibility", "timing_urgency", "authority_decision_maker", "product_service_fit", "hesitation_uncertainty", "refusal", "none"], "expected_primary", "predicted_primary")
    binary_rows = [{"expected": "escalate" if r["expected_escalate"] else "no_escalate", "predicted": "escalate" if r["predicted_escalate"] else "no_escalate"} for r in m6_results]
    escalation = classification_metrics(binary_rows, ["escalate", "no_escalate"], "expected", "predicted")
    metrics = {"dataset_notice": "Synthetic, AI-assisted, preliminary labels; not independently validated by human experts.",
               "module4_sentiment": {**sentiment, "mean_inference_ms": mean(x["inference_ms"] for x in m4_results)},
               "module5_objection_primary": {**primary, "mean_inference_ms": mean(x["inference_ms"] for x in m5_results)},
               "module5_objection_multilabel": multilabel_metrics(m5_results), "module6_escalation_binary": escalation}
    write_json(RESULTS / "metrics.json", metrics)
    write_json(RESULTS / "module4_predictions.json", m4_results)
    write_json(RESULTS / "module5_predictions.json", m5_results)
    write_json(RESULTS / "module6_predictions.json", m6_results)
    for name, rows, key in (("module4_misclassified.csv", m4_results, "correct"), ("module5_misclassified.csv", m5_results, "correct_primary"), ("module6_misclassified.csv", m6_results, "correct")):
        failed = [x for x in rows if not x[key]]
        fields = ["id", "text", "expected", "predicted"] if name.startswith("module4") else ["id", "text", "expected_primary", "predicted_primary", "expected_labels", "predicted_labels"] if name.startswith("module5") else ["id", "expected_escalate", "expected_rule", "predicted_escalate", "first_predicted_rule", "turns"]
        with (RESULTS / name).open("w", newline="", encoding="utf-8") as handle:
            writer = csv.DictWriter(handle, fieldnames=fields); writer.writeheader()
            for item in failed: writer.writerow({field: item.get(field, "") for field in fields})
    print(json.dumps(metrics, indent=2))


if __name__ == "__main__":
    run()
