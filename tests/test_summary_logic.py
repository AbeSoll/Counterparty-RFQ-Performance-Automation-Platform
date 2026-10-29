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

    def test_cumulative_ui_exposes_scope_and_formula_context(self):
        html = (ROOT / "web" / "index.html").read_text(encoding="utf-8")
        script = (ROOT / "web" / "app.js").read_text(encoding="utf-8")
        self.assertIn('id="cumulativeScope"', html)
        self.assertIn('value="ytd"', html)
        self.assertIn('value="custom"', html)
        self.assertIn("Sum(CP - BBG) / eligible quotes", html)
        self.assertIn("market_delta_observation_count", script)
        self.assertIn("Market insight scores", html)
        self.assertIn('id="monthlyRankingStatus"', html)
        self.assertIn("CPs With Quotes", html)
        self.assertIn("Array.isArray(data.rankings) ? data.rankings.length : 0", script)
        self.assertNotIn("(summary.rankings || []).length", script)

    def test_bbg_linked_fields_and_tier_styles_are_loaded(self):
        html = (ROOT / "web" / "index.html").read_text(encoding="utf-8")
        script = (ROOT / "web" / "app.js").read_text(encoding="utf-8")
        styles = (ROOT / "web" / "styles.css").read_text(encoding="utf-8")
        self.assertLess(html.index("bbg_fields.js"), html.index("app.js"))
        self.assertIn('styles.css', html)
        self.assertIn("syncLinkedBbgFields", script)
        self.assertIn("[atmInput, lwrInput, swapInput]", script)
        self.assertIn('inputmode="decimal"', script)
        self.assertIn("rowAtmInput !== sourceInput", script)
        self.assertIn(".badge-tier-1", styles)
        self.assertIn(".badge-tier-2", styles)
        self.assertIn(".badge-tier-3", styles)

    def test_historical_category_filters_use_current_response(self):
        script = (ROOT / "web" / "treasury_dashboard.js").read_text(encoding="utf-8")
        self.assertIn("matched.filter(r => r.isda_category === 'ISDA')", script)
        self.assertIn("matched.filter(r => r.isda_category === 'Non-ISDA')", script)
        self.assertLess(script.index("lastData=data;"), script.index("historical(data);", script.index("lastData=data;")))

    def test_frontend_assets_revalidate_while_pages_and_api_are_not_stored(self):
        import http.client
        import threading
        from http.server import ThreadingHTTPServer

        server = ThreadingHTTPServer(('127.0.0.1', 0), MODULE.DashboardHandler)
        thread = threading.Thread(target=server.serve_forever, daemon=True)
        thread.start()
        connection = http.client.HTTPConnection('127.0.0.1', server.server_port, timeout=5)
        try:
            connection.request('GET', '/theme.js')
            response = connection.getresponse()
            original = response.read()
            etag = response.getheader('ETag')
            self.assertEqual(response.status, 200)
            self.assertTrue(etag)
            self.assertIn('no-cache', response.getheader('Cache-Control'))
            connection.request('GET', '/theme.js', headers={'If-None-Match': etag})
            response = connection.getresponse()
            self.assertEqual(response.status, 304)
            self.assertEqual(response.read(), b'')
            connection.request('GET', '/theme.js', headers={'If-None-Match': '"older-release"', 'If-Modified-Since': 'Wed, 01 Jan 2100 00:00:00 GMT'})
            response = connection.getresponse()
            self.assertEqual(response.status, 200)
            self.assertEqual(response.read(), original)
            for path in ('/', '/manual-import', '/api/version'):
                connection.request('GET', path)
                response = connection.getresponse()
                response.read()
                self.assertEqual(response.status, 200)
                self.assertIn('no-store', response.getheader('Cache-Control'))
        finally:
            connection.close()
            server.shutdown()
            server.server_close()
            thread.join(3)


if __name__ == "__main__":
    unittest.main()
