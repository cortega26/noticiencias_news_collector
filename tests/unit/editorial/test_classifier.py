import unittest
from unittest.mock import MagicMock

from news_collector.editorial.classifier import EditorialClassifier


class TestEditorialClassifier(unittest.TestCase):
    def setUp(self):
        self.mock_llm = MagicMock()
        self.classifier = EditorialClassifier(llm_client=self.mock_llm)

    def test_classify_returns_valid_category(self):
        self.mock_llm.generate_sync.return_value = "SALUD"
        result = self.classifier.classify_article("Title", "Summary about health")
        self.assertEqual(result, "SALUD")

    def test_classify_cleans_output(self):
        self.mock_llm.generate_sync.return_value = "  tecnología. "
        result = self.classifier.classify_article("Title", "Tech stuff")
        self.assertEqual(result, "TECNOLOGÍA")

    def test_classify_accepts_ascii_variant_for_accented_category(self):
        self.mock_llm.generate_sync.return_value = "astronomia"
        result = self.classifier.classify_article("Title", "Space stuff")
        self.assertEqual(result, "ASTRONOMÍA")

    def test_classify_rejects_editorial_when_not_allowed(self):
        self.mock_llm.generate_sync.return_value = "EDITORIAL"
        result = self.classifier.classify_article(
            "Title",
            "Summary",
            allowed_categories=("CIENCIA", "SALUD", "TECNOLOGÍA"),
            allow_editorial=False,
        )
        self.assertEqual(result, "CIENCIA")

    def test_classify_fallback_on_invalid(self):
        self.mock_llm.generate_sync.return_value = "FOOBAR"
        result = self.classifier.classify_article("Title", "Summary")
        self.assertEqual(result, "CIENCIA")

    def test_classify_fallback_on_none(self):
        self.mock_llm.generate_sync.return_value = None
        result = self.classifier.classify_article("Title", "Summary")
        self.assertEqual(result, "CIENCIA")

    def test_classify_fallback_on_error(self):
        self.mock_llm.generate_sync.side_effect = Exception("Boom")
        result = self.classifier.classify_article("Title", "Summary")
        self.assertEqual(result, "CIENCIA")

    def test_classification_prompt_rule_9_does_not_contradict_archaeology(self):
        from news_collector.config.prompts import (
            build_editorial_classification_system_prompt,
        )
        from news_collector.editorial.categories import CANONICAL_PUBLIC_CATEGORIES

        prompt = build_editorial_classification_system_prompt(
            allowed_categories=list(CANONICAL_PUBLIC_CATEGORIES),
            allow_editorial=False,
        )
        rule_9_start = prompt.index("9. Assign CIENCIA")
        rule_9_block = prompt[rule_9_start : prompt.index("Mandatory Tie-Breaker")]
        self.assertNotIn("archaeology", rule_9_block.lower())


if __name__ == "__main__":
    unittest.main()
