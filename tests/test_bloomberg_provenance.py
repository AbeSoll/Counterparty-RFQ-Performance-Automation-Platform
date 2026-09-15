"""Bloomberg evidence survives immutable saves, comparison and report selection."""
from copy import deepcopy
from contextlib import closing
import json
from pathlib import Path
import sqlite3
import tempfile
import unittest

from revision_store import imported_payload
from session_manager import SessionManager
from workbook_import.fingerprint import canonicalize, content_hash, field_diff
from workbook_import.review import legacy_snapshot


def api_benchmark():
    return {
        "tenor": "Jan27", "band": "-5", "premium": 2.75,
        "atm_strike": 80.0, "lower_strike": 75.0, "swap_ref": 79.5,
        "timestamp": "23:30:00", "valuation_at": "2026-09-06T23:30:00-04:00",
        "retrieved_at": "2026-09-07T03:31:00+00:00", "bop_id": "BOP_TEST Comdty",
        "source": "BLPAPI", "validation_status": "ready", "validation_errors": [],
        "provenance": {
            "field_map": {"premium": "TEST_PREMIUM", "atm_strike": "TEST_STRIKE"},
            "raw_values": {"TEST_PREMIUM": "2.75000", "TEST_STRIKE": 80.0},
            "valuation_at": "2026-09-06T23:30:00-04:00",
            "valuation_timezone": "America/New_York", "mapping_verified": True,
            "retrieved_at": "2026-09-07T03:31:00+00:00",
        },
    }


class TestBloombergProvenance(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.manager = SessionManager(storage_dir=Path(self.temp.name))
        self.session = {
            "session_id": "20260907-01", "date": "2026-09-07", "exercise_sequence": 1,
            "tenors": ["Jan27"], "bands": ["-5"], "rfq_t": "11:00:00",
            "bbg_benchmarks": {"Jan27|-5": api_benchmark()},
        }

    def save(self):
        self.manager.save_session(self.session, {})
        return self.manager.load_session(self.session["session_id"])

    def test_source_evidence_survives_reload_and_normalized_revision_storage(self):
        loaded = self.save()
        expected = self.session["bbg_benchmarks"]["Jan27|-5"]
        self.assertEqual(loaded["session"]["bbg_benchmarks"]["Jan27|-5"], expected)
        business = loaded["business"]["benchmarks"][0]
        for key in ("source", "provenance", "validation_status", "validation_errors", "retrieved_at"):
            self.assertEqual(business[key], expected[key])
        # Business time is normalized, while source time and the raw clock remain available.
        self.assertEqual(business["valuation_at"], "2026-09-07T11:30:00+08:00")
        with closing(sqlite3.connect(self.manager.db_path)) as db:
            row = db.execute("SELECT premium,valuation_at,provenance_json FROM revision_benchmarks WHERE revision_id=?",
                             (loaded["active_revision_id"],)).fetchone()
            fingerprint = db.execute("SELECT content_hash FROM rfq_revisions WHERE revision_id=?",
                                     (loaded["active_revision_id"],)).fetchone()[0]
        self.assertEqual(row[:2], ("2.75", "2026-09-07T11:30:00+08:00"))
        self.assertEqual(json.loads(row[2])["provenance"], expected["provenance"])
        self.assertEqual(fingerprint, content_hash(loaded["business"]))
        backup = json.loads(self.manager._get_path(self.session["session_id"]).read_text(encoding="utf-8"))
        self.assertEqual(backup["session"]["bbg_benchmarks"]["Jan27|-5"], expected)

    def test_evidence_only_change_creates_revision_and_keeps_report_selection_frozen(self):
        initial = self.save()
        first_revision = initial["active_revision_id"]
        selection = {self.session["session_id"]: first_revision}
        report_id = self.manager.repository.record_report(selection, {"scope": "daily"}, {})
        self.session["bbg_benchmarks"]["Jan27|-5"]["provenance"]["retrieved_at"] = "2026-09-07T03:32:00+00:00"
        latest = self.save()
        self.assertNotEqual(latest["active_revision_id"], first_revision)
        self.assertNotEqual(content_hash(initial["business"]), content_hash(latest["business"]))
        with closing(sqlite3.connect(self.manager.db_path)) as db:
            selected = json.loads(db.execute("SELECT revision_selection_json FROM report_manifests WHERE report_id=?",
                                            (report_id,)).fetchone()[0])
        self.assertEqual(selected, selection)
        frozen = self.manager.repository.get_revision(self.session["session_id"], selected[self.session["session_id"]])
        self.assertEqual(frozen["session"], initial["session"])
        self.assertEqual(frozen["business"], initial["business"])

    def test_manual_edit_retains_original_api_evidence_in_both_revisions(self):
        initial = self.save()
        original = deepcopy(self.session["bbg_benchmarks"]["Jan27|-5"])
        edited = self.session["bbg_benchmarks"]["Jan27|-5"]
        edited.update(premium=2.8, source="MANUAL_EDIT", validation_status="manual")
        edited["provenance"] = {
            "original_source": original["source"], "original_provenance": original["provenance"],
            "edited_fields": ["premium"], "original_values": {"premium": original["premium"]},
        }
        latest = self.save()
        self.assertEqual(latest["business"]["benchmarks"][0]["provenance"], edited["provenance"])
        self.assertEqual(latest["session"]["bbg_benchmarks"]["Jan27|-5"]["source"], "MANUAL_EDIT")
        old = self.manager.repository.get_revision(self.session["session_id"], initial["active_revision_id"])
        self.assertEqual(old["session"]["bbg_benchmarks"]["Jan27|-5"], original)
        differences = field_diff(initial["business"], latest["business"])
        self.assertTrue(any(row["path"] == "/benchmarks/Jan27|-5/premium" for row in differences))

    def test_report_manifest_uses_result_calculation_version(self):
        initial = self.save()
        selection = {self.session['session_id']: initial['active_revision_id']}
        repository = self.manager.repository
        result = {'calculation_version': 'test-v1', 'value': 2.75}
        first = repository.record_report(selection, {'scope': 'daily'}, result)
        with closing(sqlite3.connect(self.manager.db_path)) as db:
            self.assertEqual(db.execute('SELECT calculation_version FROM report_manifests WHERE report_id=?', (first,)).fetchone()[0], 'test-v1')

    def test_validation_messages_and_raw_field_mappings_are_not_numeric_values(self):
        snapshot = legacy_snapshot(self.session, {}, [])
        incoming = deepcopy(snapshot)
        incoming["benchmarks"][0]["validation_errors"] = ["Missing premium", {"field": "swap_ref", "reasons": ["Not entitled"]}]
        normalized = canonicalize(incoming)
        self.assertEqual(normalized["benchmarks"][0]["provenance"], snapshot["benchmarks"][0]["provenance"])
        differences = field_diff(snapshot, incoming)
        self.assertTrue(any(row["incoming"] == "Missing premium" for row in differences))
        self.assertTrue(any(row["incoming"] == "Not entitled" for row in differences))
        self.assertNotEqual(content_hash(snapshot), content_hash(incoming))

    def test_legacy_benchmark_shape_and_import_compatibility_are_preserved(self):
        legacy = deepcopy(self.session)
        legacy["bbg_benchmarks"]["Jan27|-5"] = {
            "premium": "2.75", "atm_strike": "80", "lower_strike": "75", "swap_ref": "79.5",
            "timestamp": "11:30:00", "bop_id": None,
        }
        snapshot = legacy_snapshot(legacy, {}, [])
        self.assertEqual(snapshot["benchmarks"], [{
            "tenor": "Jan27", "band": "-5", "premium": "2.75", "atm_strike": "80",
            "lower_strike": "75", "swap_ref": "79.5", "valuation_at": "2026-09-07T11:30:00+08:00", "bop_id": None,
        }])
        with_metadata = legacy_snapshot(self.session, {}, [])
        payload = imported_payload(with_metadata, "20260907-02", 2, "source-id", "7_Sep_26_RFQ2")
        self.assertEqual(payload["session"]["bbg_benchmarks"]["Jan27|-5"]["provenance"], api_benchmark()["provenance"])
        self.assertEqual(payload["business"], with_metadata)
        self.assertEqual(content_hash(legacy_snapshot(payload["session"], {}, [])), content_hash(with_metadata))


if __name__ == "__main__":
    unittest.main()
