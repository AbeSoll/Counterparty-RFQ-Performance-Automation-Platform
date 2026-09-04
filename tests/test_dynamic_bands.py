"""
tests/test_dynamic_bands.py
===========================
Unit & integration tests verifying dynamic multi-band protection width configurations
(5 to 10: -5, -6, -7, -8, -9, -10, or custom N bands), strike deductions, parser mapping,
and synthetic quarterly quote generation.
"""
from __future__ import annotations

import unittest
from cp_parser.models import TenorQuote, ParseContext
from cp_parser.normalizers import detect_band
from cp_parser.factory import (
    _configured_band,
    _is_semantically_valid_quote,
    auto_synthesize_strip_quotes,
)
from web_app import validate_approval_quotes, _active_band_widths
from session_manager import SessionManager


class TestDynamicMultiBands(unittest.TestCase):
    def test_detect_band_configured_and_fallback(self):
        # Configured widths prioritize custom active bands
        configured = {"-6": 6.0, "-8": 8.0}
        self.assertEqual(detect_band(74.0, 68.0, configured), "-6")
        self.assertEqual(detect_band(74.0, 66.0, configured), "-8")
        self.assertEqual(detect_band(74.715, 68.70, configured), "-6")
        self.assertEqual(detect_band(74.715, 66.70, configured), "-8")

        # Fallback for standard 5 to 10 bands without configured dict
        self.assertEqual(detect_band(80.0, 75.0), "-5")
        self.assertEqual(detect_band(80.0, 74.0), "-6")
        self.assertEqual(detect_band(80.0, 73.0), "-7")
        self.assertEqual(detect_band(80.0, 72.0), "-8")
        self.assertEqual(detect_band(80.0, 71.0), "-9")
        self.assertEqual(detect_band(80.0, 70.0), "-10")

    def test_configured_band_resolution(self):
        active_bands = ["-6", "-8"]
        band_widths = {"-6": 6.0, "-8": 8.0}

        q6 = TenorQuote(
            tenor="Jan27",
            band="-6",
            atm_strike=74.715,
            lower_strike=68.715,
            premium=2.15,
            swap_ref=74.715,
        )
        self.assertEqual(_configured_band(q6, active_bands, band_widths), "-6")

        # Resolves when quote.band is unlabeled or generic
        q8_generic = TenorQuote(
            tenor="Jan27",
            band="other",
            atm_strike=74.715,
            lower_strike=66.715,
            premium=2.85,
            swap_ref=74.715,
        )
        self.assertEqual(_configured_band(q8_generic, active_bands, band_widths), "-8")
        self.assertTrue(
            _is_semantically_valid_quote(
                q8_generic,
                active_tenors=["Jan27"],
                active_bands=active_bands,
                band_widths=band_widths,
            )
        )

    def test_auto_synthesize_strip_quotes_multi_bands(self):
        active_tenors = ["Jan27", "Feb27", "Mar27", "Q127"]
        active_bands = ["-6", "-8"]
        band_widths = {"-6": 6.0, "-8": 8.0}

        # Quotes for Jan, Feb, Mar across both -6 and -8
        quotes = [
            TenorQuote("Jan27", "-6", 74.0, 68.0, 2.00, 74.0),
            TenorQuote("Feb27", "-6", 75.0, 69.0, 2.10, 75.0),
            TenorQuote("Mar27", "-6", 76.0, 70.0, 2.20, 76.0),
            TenorQuote("Jan27", "-8", 74.0, 66.0, 2.80, 74.0),
            TenorQuote("Feb27", "-8", 75.0, 67.0, 2.90, 75.0),
            TenorQuote("Mar27", "-8", 76.0, 68.0, 3.00, 76.0),
        ]

        synthesized = auto_synthesize_strip_quotes(
            quotes,
            active_tenors=active_tenors,
            active_bands=active_bands,
            band_widths=band_widths,
        )

        synth_by_key = {f"{q.tenor}|{q.band}": q for q in synthesized}
        self.assertIn("Q127|-6", synth_by_key)
        self.assertIn("Q127|-8", synth_by_key)

        q1_6 = synth_by_key["Q127|-6"]
        self.assertEqual(q1_6.atm_strike, 75.0)
        self.assertEqual(q1_6.lower_strike, 69.0)  # 75 - 6 = 69.0
        self.assertEqual(q1_6.premium, 2.10)
        self.assertTrue(q1_6.is_synthetic)

        q1_8 = synth_by_key["Q127|-8"]
        self.assertEqual(q1_8.atm_strike, 75.0)
        self.assertEqual(q1_8.lower_strike, 67.0)  # 75 - 8 = 67.0
        self.assertEqual(q1_8.premium, 2.90)
        self.assertTrue(q1_8.is_synthetic)

    def test_auto_synthesize_preserves_unrounded_premium_average(self):
        quotes = [
            TenorQuote("Jan27", "-6", 74.0, 68.0, 4.3520, 74.0),
            TenorQuote("Feb27", "-6", 75.0, 69.0, 4.3240, 75.0),
            TenorQuote("Mar27", "-6", 76.0, 70.0, 4.3780, 76.0),
        ]

        synthesized = auto_synthesize_strip_quotes(
            quotes,
            active_tenors=["Jan27", "Feb27", "Mar27", "Q127"],
            active_bands=["-6"],
            band_widths={"-6": 6.0},
        )

        quarter = next(q for q in synthesized if q.tenor == "Q127")
        self.assertAlmostEqual(quarter.premium, 4.351333333333333, places=14)
        self.assertNotEqual(quarter.premium, 4.351)

    def test_validate_approval_quotes_dynamic_bands(self):
        active_tenors = ["Jan27", "Feb27"]
        active_bands = ["-6", "-8"]

        quotes = [
            {
                "tenor": "Jan27",
                "band": "-6",
                "atm_strike": 74.5,
                "lower_strike": 68.5,
                "premium": 2.1,
                "swap_ref": 74.5,
            },
            {
                "tenor": "Jan27",
                "band": "-8",
                "atm_strike": 74.5,
                "lower_strike": 66.5,
                "premium": 2.9,
                "swap_ref": 74.5,
            },
            {
                "tenor": "Feb27",
                "band": "-6",
                "atm_strike": 75.0,
                "lower_strike": 69.0,
                "premium": 2.2,
                "swap_ref": 75.0,
            },
            {
                "tenor": "Feb27",
                "band": "-8",
                "atm_strike": 75.0,
                "lower_strike": 67.0,
                "premium": 3.0,
                "swap_ref": 75.0,
            },
        ]

        cleaned, missing = validate_approval_quotes(quotes, active_tenors, active_bands)
        self.assertEqual(len(cleaned), 4)
        self.assertEqual(len(missing), 0)

    def test_parse_rfq_arrival_time(self):
        from web_app import parse_rfq_arrival_time
        dt = parse_rfq_arrival_time("17:04:59", "2026-08-24")
        self.assertEqual(dt.strftime("%H:%M:%S"), "17:04:59")
        self.assertEqual(dt.strftime("%Y-%m-%d"), "2026-08-24")

        # Handles 2-digit hour / minute
        dt2 = parse_rfq_arrival_time("16:30", "2026-08-24")
        self.assertEqual(dt2.strftime("%H:%M:%S"), "16:30:00")


if __name__ == "__main__":
    unittest.main()
