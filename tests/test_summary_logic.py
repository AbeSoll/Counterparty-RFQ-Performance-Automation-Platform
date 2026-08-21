import importlib.util
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
SPEC = importlib.util.spec_from_file_location("web_app_mod", ROOT / "web_app.py")
MODULE = importlib.util.module_from_spec(SPEC)
SPEC.loader.exec_module(MODULE)


class TestSummaryLogic(unittest.TestCase):
    def test_get_isda_category_returns_expected_groups(self):
        self.assertEqual(MODULE.get_isda_category("SCBB"), "ISDA")
        self.assertEqual(MODULE.get_isda_category("SUMI"), "Non-ISDA")
        self.assertEqual(MODULE.get_isda_category("TOTSA"), "ISDA")
        self.assertEqual(MODULE.get_isda_category("NATIXIS"), "Non-ISDA")

    def test_generate_executive_narrative_is_safe_and_non_empty(self):
        text = MODULE.generate_executive_narrative(
            {"session_id": "20260818-01", "exercise_sequence": 1},
            {},
            [],
            {},
        )
        self.assertIsInstance(text, str)
        self.assertTrue(text.strip())


if __name__ == "__main__":
    unittest.main()
