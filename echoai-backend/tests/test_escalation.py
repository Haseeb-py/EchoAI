"""Module 6 deterministic escalation-rule boundary tests."""

import unittest

from app.services.escalation import evaluate_escalation, SEVERE_NEGATIVE_SENTIMENT


class EscalationRuleTests(unittest.TestCase):
    def test_explicit_human_request_wins_over_other_signals(self):
        decision = evaluate_escalation("This is terrible, get me a human supervisor", cognitive={"emotion": "angry"})
        self.assertEqual(decision.rule, "human_request")

    def test_severe_negative_sentiment_has_an_inclusive_threshold(self):
        self.assertEqual(
            evaluate_escalation("bad", cognitive={"sentiment_score": SEVERE_NEGATIVE_SENTIMENT}).rule,
            "severe_negative_sentiment",
        )
        self.assertIsNone(evaluate_escalation("bad", cognitive={"sentiment_score": SEVERE_NEGATIVE_SENTIMENT + 0.01}))

    def test_refusal_and_repeated_objections_are_actionable(self):
        self.assertEqual(evaluate_escalation("please stop", sales={"objection_type": "refusal"}).rule, "opt_out")
        self.assertEqual(evaluate_escalation("price is high", unresolved_objections=2).rule, "repeated_objection")
        self.assertIsNone(evaluate_escalation("price is high", unresolved_objections=1))


if __name__ == "__main__":
    unittest.main()
