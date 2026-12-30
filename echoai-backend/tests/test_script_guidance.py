import unittest

from app.services.script_guidance import conversation_rules, opening_instruction


class ScriptGuidanceTests(unittest.TestCase):
    def test_legacy_document_title_is_not_spoken(self):
        nodes = [
            {"type": "opening", "prompt": "CAMPAIGN: SynchTravel - Sales\nTYPE: Outbound"},
            {"type": "discovery", "prompt": "OPENING\nSay exactly: \"Hi, I'm Sarah.\""},
            {"type": "discovery", "prompt": "VOICE RESPONSE RULES\nKeep replies below 25 words."},
            {"type": "closing", "prompt": "BOUNDARIES\nNever invent prices."},
        ]
        self.assertEqual(opening_instruction(nodes), 'Say exactly: "Hi, I\'m Sarah."')
        self.assertEqual(conversation_rules(nodes), ["Keep replies below 25 words.", "Never invent prices."])

    def test_separate_heading_and_spoken_dialogue(self):
        nodes = [{"type": "opening", "prompt": "OPENING"},
                 {"type": "discovery", "prompt": "Hi, how can I help?"},
                 {"type": "closing", "prompt": "CONVERSATION RULES"},
                 {"type": "closing", "prompt": "Do not ask unnecessary questions."}]
        self.assertEqual(opening_instruction(nodes), "Hi, how can I help?")
        self.assertEqual(conversation_rules(nodes), ["Do not ask unnecessary questions."])

    def test_structured_script_rules_and_opening(self):
        nodes = [{"type": "opening", "prompt": "Introduce the product.",
                  "conversation_rules": ["Answer directly.", "Answer directly."]}]
        self.assertEqual(opening_instruction(nodes), "Introduce the product.")
        self.assertEqual(conversation_rules(nodes), ["Answer directly."])
