import unittest
from pathlib import Path


ROOT = Path(__file__).resolve().parents[1]


class TestR2UI(unittest.TestCase):
    def test_only_new_endpoint_allocates_and_ui_labels_include_sequence(self):
        script = (ROOT / "web" / "app.js").read_text(encoding="utf-8")
        html = (ROOT / "web" / "index.html").read_text(encoding="utf-8")

        self.assertIn("state.isCreatingSession ? '/api/sessions/new' : '/api/session'", script)
        self.assertIn("return `${dateLabel} RFQ${sequence}`", script)
        self.assertIn("exercise_sequence = session_manager.next_exercise_sequence(date_str)", (ROOT / "web_app.py").read_text(encoding="utf-8"))
        self.assertIn('id="monthlyMetricSort"', html)
        self.assertIn('class="session-label">RFQ session</label>', html)


if __name__ == "__main__":
    unittest.main()
