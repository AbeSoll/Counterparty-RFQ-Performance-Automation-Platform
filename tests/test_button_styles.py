import unittest
from pathlib import Path


ROOT = Path(__file__).resolve().parents[1]
WEB = ROOT / "web"


class TestButtonStyles(unittest.TestCase):
    def test_shared_action_button_variants_exist(self):
        styles = (WEB / "styles.css").read_text(encoding="utf-8")

        for selector in (".btn-primary", ".btn-secondary", ".btn-danger"):
            self.assertIn(selector, styles)
        self.assertIn("min-height: 36px", styles)
        self.assertIn("gap: 6px", styles)

    def test_rfq_configuration_uses_semantic_button_variants(self):
        html = (WEB / "index.html").read_text(encoding="utf-8")

        expected = {
            "addTenorBtn": "btn-primary",
            "addBandBtn": "btn-primary",
            "saveSessionConfigBtn": "btn-primary",
            "resetSessionBtn": "btn-secondary",
            "deleteSessionBtn": "btn-danger",
        }
        for button_id, variant in expected.items():
            marker = f'id="{button_id}" class="btn {variant}'
            self.assertIn(marker, html)

    def test_current_workflow_excludes_historical_import_actions(self):
        html = (WEB / "index.html").read_text(encoding="utf-8")

        self.assertNotIn('href="/import.html"', html)
        self.assertNotIn('id="btnIngestExcel"', html)
        self.assertNotIn('id="btnIngestExcelQuick"', html)


if __name__ == "__main__":
    unittest.main()
