from datetime import datetime, timedelta
import unittest

from app.models.cognitive import TurnIntelligence
from app.models.operations import Call
from app.models.sales import TurnSalesIntelligence
from app.services.lead_scoring import calculate_score


class LeadScoringTests(unittest.TestCase):
    def test_fixed_inputs_produce_expected_score_and_factors(self):
        now = datetime(2026, 1, 20)
        call = Call(outcome="sale", completed_at=now - timedelta(days=15))
        cognitive = [TurnIntelligence(intent="purchase_interest", sentiment_score=0.5)]
        sales = [TurnSalesIntelligence(buying_signal="interest", objection_type="price", commitment_confirmed=False)]
        score, factors = calculate_score(call, cognitive, sales, now=now)
        self.assertEqual(score, 83)
        self.assertEqual({factor.code: factor.points for factor in factors}, {
            "baseline": 40, "sentiment": 10, "intent": 15, "buying_signal": 8,
            "objections": -5, "outcome": 25, "recency": -10,
        })

    def test_bounds_explanation_reconciles_at_both_ends(self):
        now = datetime(2026, 1, 20)
        for outcome, sentiment, intent, commitment, expected in [
            ("converted", 1, "purchase_interest", True, 100),
            ("lost", -1, "opt_out", False, 0),
        ]:
            call = Call(outcome=outcome, completed_at=now)
            cognitive = [TurnIntelligence(sentiment_score=sentiment, intent=intent)]
            sales = [TurnSalesIntelligence(buying_signal="none", objection_type="none", commitment_confirmed=commitment)]
            score, factors = calculate_score(call, cognitive, sales, now=now)
            self.assertEqual(score, expected)
            self.assertEqual(sum(factor.points for factor in factors), expected)
