import re
import unittest
from pathlib import Path


ROOT = Path(__file__).resolve().parents[1]
WEB = ROOT / "web"


class TestDangerButtonStyles(unittest.TestCase):
    def test_delete_button_keeps_its_visible_label(self):
        html = (WEB / "index.html").read_text(encoding="utf-8")

        self.assertRegex(
            html,
            r'id="deleteSessionBtn"[^>]*class="btn btn-danger"[^>]*>.*?Delete\s+RFQ',
        )

    def test_danger_buttons_use_authoritative_white_text(self):
        html = (WEB / "index.html").read_text(encoding="utf-8")
        styles = (WEB / "styles.css").read_text(encoding="utf-8")

        self.assertRegex(html, r'id="confirmModalActionBtn" class="btn btn-danger(?: is-\d+)?"')
        danger_block = re.search(r"\.btn-danger\s*\{(?P<body>.*?)\n\}", styles, re.DOTALL)
        self.assertIsNotNone(danger_block)
        self.assertIn("color: #ffffff !important", danger_block.group("body"))


if __name__ == "__main__":
    unittest.main()
