"""Architecture guardrails and tests for the Bloomberg application boundary."""
from __future__ import annotations

import ast
import tempfile
import unittest
from pathlib import Path
from threading import BoundedSemaphore

from rfq_platform.application import BenchmarkWorkflow
from rfq_platform.domain.benchmark import reviewed_benchmarks as domain_review
from bbg_review import reviewed_benchmarks as compatibility_review


ROOT = Path(__file__).resolve().parents[1]
FORBIDDEN_IN_INNER_LAYERS = {
    "web_app", "database", "session_manager", "excel_reader", "excel_writer",
    "bbg_client", "bbg_extractor", "bbg_review", "workbook_import", "sqlite3",
}


def _module_name(node: ast.ImportFrom | ast.Import) -> str:
    if isinstance(node, ast.ImportFrom):
        return (node.module or "").split(".", 1)[0]
    return node.names[0].name.split(".", 1)[0]


class TestDependencyDirection(unittest.TestCase):
    def test_domain_and_application_do_not_depend_on_adapters(self):
        violations = []
        for layer in (ROOT / "rfq_platform" / "domain", ROOT / "rfq_platform" / "application"):
            for path in layer.glob("*.py"):
                tree = ast.parse(path.read_text(encoding="utf-8"), filename=str(path))
                for node in ast.walk(tree):
                    if isinstance(node, (ast.Import, ast.ImportFrom)):
                        imported = _module_name(node)
                        if imported in FORBIDDEN_IN_INNER_LAYERS:
                            violations.append(f"{path.name}:{node.lineno} imports {imported}")
        self.assertEqual(violations, [], "; ".join(violations))

    def test_legacy_review_import_is_a_compatibility_facade(self):
        self.assertIs(compatibility_review, domain_review)


class _PreviewStore:
    ttl_seconds = 900

    def __init__(self):
        self.items = {}

    def put(self, draft):
        key = "preview-1"
        self.items[key] = draft
        return key

    def get(self, key):
        return self.items.get(key)

    def discard(self, key):
        self.items.pop(key, None)


class _Provider:
    def __init__(self, mode="paste"):
        self.mode = mode
        self.calls = []

    def check_connection(self):
        self.calls.append("status")
        return {"available": False, "connected": False, "reason": "SDK unavailable"}

    def parse_raw_bop_input(self, raw_input, **kwargs):
        self.calls.append("paste")
        return {
            "success": True,
            "complete": True,
            "source": "TABLE_PASTE",
            "benchmarks": {"Jan27|-5": {
                "tenor": "Jan27", "band": "-5", "premium": 1.25,
                "atm_strike": 75, "lower_strike": 70, "swap_ref": 75,
                "timestamp": "16:30:00", "bop_id": "BOP1", "source": "TABLE_PASTE",
                "validation_status": "ready", "validation_errors": [],
            }},
        }

    def extract_from_api(self, bop_map, **kwargs):
        self.calls.append("api")
        return {"success": True, "complete": True, "source": "BLPAPI", "benchmarks": {}}


class TestBenchmarkWorkflow(unittest.TestCase):
    def test_paste_normalizes_and_stages_without_persistence(self):
        provider = _Provider()
        store = _PreviewStore()
        workflow = BenchmarkWorkflow(lambda: provider, store, BoundedSemaphore(1))
        result = workflow.fetch(
            mode="paste", raw_input="BOP1", bop_map={},
            active_tenors=["Jan27"], active_bands=["-5"],
            expected_keys=["Jan27|-5"], rfq_date="2026-09-07",
        )
        result = workflow.bind_preview(result, {"session_id": "rfq-1", "expected_row_version": 0})
        self.assertEqual(provider.calls, ["paste"])
        self.assertEqual(result["benchmarks"]["Jan27|-5"]["valuation_at"], "2026-09-07T16:30:00+08:00")
        self.assertEqual(result["preview_id"], "preview-1")
        self.assertEqual(store.items["preview-1"]["context"]["session_id"], "rfq-1")

    def test_api_failure_is_returned_as_diagnostic_and_never_saved(self):
        provider = _Provider()
        store = _PreviewStore()
        workflow = BenchmarkWorkflow(lambda: provider, store, BoundedSemaphore(1))
        provider.extract_from_api = lambda *args, **kwargs: (_ for _ in ()).throw(RuntimeError("timeout"))
        result = workflow.fetch(
            mode="api", raw_input="", bop_map={"Jan27|-5": "BOP1"},
            active_tenors=["Jan27"], active_bands=["-5"],
            expected_keys=["Jan27|-5"], rfq_date="2026-09-07",
        )
        self.assertFalse(result["success"])
        self.assertEqual(store.items, {})


if __name__ == "__main__":
    unittest.main()
