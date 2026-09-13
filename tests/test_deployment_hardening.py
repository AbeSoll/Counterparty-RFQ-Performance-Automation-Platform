import os
import unittest
from pathlib import Path
from unittest.mock import patch

from cp_parser.models import SessionConfig
from web_app import API_CONTRACT_VERSION, DEPLOYMENT_VERSION, deployment_version_payload


ROOT = Path(__file__).resolve().parents[1]


class TestDeploymentHardening(unittest.TestCase):
    def test_version_endpoint_payload_matches_frontend_deployment(self):
        with patch.dict(os.environ, {"RFQ_ENABLE_WORKBOOK_IMPORT": "0"}):
            payload = deployment_version_payload()
        frontend = (ROOT / "web" / "app.js").read_text(encoding="utf-8")
        server = (ROOT / "web_app.py").read_text(encoding="utf-8")

        self.assertEqual(payload["backend_version"], DEPLOYMENT_VERSION)
        self.assertEqual(payload["api_contract_version"], API_CONTRACT_VERSION)
        self.assertEqual(payload["features"], {"workbook_import": False})
        self.assertIn(f"const FRONTEND_VERSION = '{DEPLOYMENT_VERSION}';", frontend)
        self.assertIn('if path == "/api/version":', server)
        self.assertIn("checkBackendVersion", frontend)
        self.assertIn('id="deploymentWarning"', (ROOT / "web" / "index.html").read_text(encoding="utf-8"))

    def test_legacy_benchmark_session_serializes_pairs_for_the_ui(self):
        legacy = {
            "session_id": "20260811-01",
            "date": "2026-08-11",
            "tenors": ["Jan27", "Feb27"],
            "bands": ["-5", "-10"],
            "bbg_benchmarks": {
                "Jan27|-5": {"premium": 2.627},
                "Jan27|-10": {"premium": 4.689},
                "Feb27|-5": {"premium": 2.571},
                "Feb27|-10": {"premium": 4.601},
            },
        }

        api_session = SessionConfig.from_dict(legacy).to_dict()

        self.assertEqual(len(api_session["bbg_benchmarks"]), 4)
        self.assertEqual(len(api_session["tenor_band_pairs"]), 4)
        self.assertEqual(
            api_session["tenor_band_pairs"],
            [
                {"tenor": "Jan27", "band": "-5"},
                {"tenor": "Jan27", "band": "-10"},
                {"tenor": "Feb27", "band": "-5"},
                {"tenor": "Feb27", "band": "-10"},
            ],
        )


if __name__ == "__main__":
    unittest.main()
