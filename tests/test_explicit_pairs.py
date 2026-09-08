import unittest
from pathlib import Path

from analytics_engine import calculate_session_summary
from bbg_extractor import BloombergBOPExtractor
from cp_parser.factory import _audit_quotes, auto_synthesize_strip_quotes
from cp_parser.models import ParseContext, SessionConfig, TenorQuote
from web_app import ApprovalValidationError, validate_approval_quotes, validate_tenor_band_pairs


ROOT = Path(__file__).resolve().parents[1]
PAIRS = [
    {"tenor": "Jan27", "band": "-5"},
    {"tenor": "Jan27", "band": "-10"},
    {"tenor": "Feb27", "band": "-6"},
    {"tenor": "Feb27", "band": "-8"},
    {"tenor": "Mar27", "band": "-8"},
    {"tenor": "Mar27", "band": "-10"},
    {"tenor": "Q127", "band": "-5"},
    {"tenor": "Q127", "band": "-8"},
]


def quote(tenor, band, premium=2.5):
    width = abs(float(band))
    return {
        "tenor": tenor,
        "band": band,
        "atm_strike": 80.0,
        "lower_strike": 80.0 - width,
        "premium": premium,
        "swap_ref": 80.0,
    }


class TestExplicitTenorBandPairs(unittest.TestCase):
    def test_session_uses_only_explicit_pairs(self):
        session = SessionConfig(
            session_id="20260902-01",
            date="2026-09-02",
            tenors=["Jan27", "Feb27", "Mar27", "Q127"],
            bands=["-5", "-6", "-8", "-10"],
            tenor_band_pairs=PAIRS,
        )

        self.assertEqual(session.expected_quote_count, 8)
        self.assertEqual(session.tenor_band_pairs, PAIRS)
        self.assertNotIn({"tenor": "Feb27", "band": "-5"}, session.tenor_band_pairs)

    def test_legacy_session_retains_cartesian_compatibility(self):
        session = SessionConfig.from_dict({
            "session_id": "20260811",
            "date": "2026-08-11",
            "tenors": ["Jan27", "Feb27"],
            "bands": ["-5", "-10"],
        })
        self.assertEqual(session.expected_quote_count, 4)

    def test_validation_rejects_unselected_cross_combination(self):
        expected = [f"{pair['tenor']}|{pair['band']}" for pair in PAIRS]
        with self.assertRaisesRegex(ApprovalValidationError, "not selected"):
            validate_approval_quotes(
                [quote("Feb27", "-5")],
                ["Jan27", "Feb27", "Mar27", "Q127"],
                ["-5", "-6", "-8", "-10"],
                expected,
            )

        cleaned, missing = validate_approval_quotes(
            [quote(pair["tenor"], pair["band"]) for pair in PAIRS],
            ["Jan27", "Feb27", "Mar27", "Q127"],
            ["-5", "-6", "-8", "-10"],
            expected,
        )
        self.assertEqual(len(cleaned), 8)
        self.assertEqual(missing, [])

    def test_parser_audit_filters_non_selected_pair(self):
        context = ParseContext(
            active_tenors=["Jan27", "Feb27"],
            active_bands=["-5", "-10"],
            expected_keys=["Jan27|-5", "Feb27|-10"],
        )
        rows = [
            TenorQuote("Jan27", "-5", 80, 75, 2.5, 80),
            TenorQuote("Jan27", "-10", 80, 70, 4.5, 80),
        ]
        audited = _audit_quotes(rows, context)
        self.assertEqual([f"{row.tenor}|{row.band}" for row in audited["quotes"]], ["Jan27|-5"])
        self.assertEqual(audited["invalid_count"], 0)
        self.assertEqual(audited["out_of_scope_count"], 1)

    def test_analytics_counts_only_selected_pairs(self):
        session = {
            "tenors": ["Jan27", "Feb27"],
            "bands": ["-5", "-10"],
            "tenor_band_pairs": [
                {"tenor": "Jan27", "band": "-5"},
                {"tenor": "Feb27", "band": "-10"},
            ],
            "bbg_benchmarks": {},
        }
        approved = {"CITI": {"cp_name": "CITI", "quotes": [
            quote("Jan27", "-5", 2.1),
            quote("Feb27", "-10", 4.1),
            quote("Jan27", "-10", 4.0),
        ]}}
        result = calculate_session_summary(session, approved)
        self.assertEqual([row["key"] for row in result["structures"]], ["Jan27|-5", "Feb27|-10"])
        self.assertEqual(result["cp_summaries"][0]["quote_count"], 2)
        self.assertEqual(result["cp_summaries"][0]["coverage_pct"], 100.0)

    def test_quarter_synthesis_requires_same_band_monthly_pairs(self):
        rows = [
            TenorQuote("Jan27", "-5", 80, 75, 2.0, 80),
            TenorQuote("Feb27", "-5", 81, 76, 2.1, 81),
            TenorQuote("Mar27", "-8", 82, 74, 2.2, 82),
        ]
        result = auto_synthesize_strip_quotes(
            rows, ["Jan27", "Feb27", "Mar27", "Q127"], ["-5", "-8"],
            {"-5": 5, "-8": 8}, ["Jan27|-5", "Feb27|-5", "Mar27|-8", "Q127|-5"],
        )
        self.assertNotIn("Q127|-5", {f"{row.tenor}|{row.band}" for row in result})

    def test_bbg_assignment_uses_explicit_pair_order(self):
        result = BloombergBOPExtractor().parse_raw_bop_input(
            "BOP1 BOP2", active_tenors=["Jan27", "Feb27"],
            active_bands=["-5", "-10"], expected_keys=["Jan27|-5", "Feb27|-10"],
        )
        self.assertEqual(set(result["benchmarks"]), {"Jan27|-5", "Feb27|-10"})

    def test_pair_contract_and_frontend_have_no_pair_cartesian_render(self):
        self.assertEqual(validate_tenor_band_pairs(PAIRS), PAIRS)
        script = (ROOT / "web" / "app.js").read_text(encoding="utf-8")
        self.assertIn("tenor_band_pairs: getSessionPairs()", script)
        self.assertIn("const pairs = getSessionPairs()", script)
        self.assertNotIn("const totalRows = tenors.length * bands.length", script)


if __name__ == "__main__":
    unittest.main()
