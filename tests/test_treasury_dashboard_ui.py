import unittest
from pathlib import Path


ROOT = Path(__file__).resolve().parents[1]


class TreasuryDashboardUiTests(unittest.TestCase):
    def test_direct_premium_mode_and_stable_cp_indicators_are_present(self):
        script = (ROOT / 'web' / 'treasury_dashboard.js').read_text(encoding='utf-8')
        styles = (ROOT / 'web' / 'styles.css').read_text(encoding='utf-8')

        self.assertIn('data-metric="premium"', script)
        self.assertIn('Mean Direct Quoted Premium (USD/bbl)', script)
        self.assertIn('CP_COLOR_ORDER', script)
        self.assertIn('const barColors = plotted.map(r => cpColor(r.cp));', script)
        self.assertIn('const barColors = sortedMatched.map(r => cpColor(r.cp));', script)
        self.assertNotIn("matched.map(r => r.delta < 0 ? '#10b981'", script)
        self.assertIn('.pbi-cp-indicator', styles)

    def test_import_preview_formats_market_values_but_preserves_raw_evidence(self):
        script = (ROOT / 'web' / 'import.js').read_text(encoding='utf-8')

        self.assertIn('function formatMarketValue(value, digits = 3)', script)
        self.assertIn('Original XML value (audit only)', script)
        self.assertIn('Normalized import value', script)


if __name__ == '__main__':
    unittest.main()
