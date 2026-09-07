"""Regressions from the independent review of workbook import phases 4–7."""
import io
import json
import re
import shutil
import tempfile
import time
import unittest
import zipfile
from pathlib import Path
from unittest.mock import patch
from xml.etree import ElementTree as ET

from database import SQLiteSessionRepository
from excel_writer import RFQExcelWriter, find_template_workbook, export_monthly_to_excel
from test_workbook_import import known_cells, workbook_bytes
from workbook_import.commit import commit_preview, export_batch, get_batch
from workbook_import.extractor import extract_workbook
from workbook_import.models import ImportFailure
from workbook_import.rollback import execute_rollback, get_batch_detail, list_batches, preview_rollback
from workbook_import.service import WorkbookImportService
from workbook_import.storage import file_hash


def shifted(cells, offset):
    return {re.sub(r"\d+$", lambda m: str(int(m[0]) + offset), ref): value
            for ref, value in cells.items()}


def worksheet_parts(path):
    """Map worksheet names to their raw XML for preservation checks."""
    with zipfile.ZipFile(path) as archive:
        rels = {r.get("Id"): r.get("Target") for r in ET.fromstring(archive.read("xl/_rels/workbook.xml.rels"))}
        sheets = [n for n in ET.fromstring(archive.read("xl/workbook.xml")).iter() if n.tag.rsplit("}", 1)[-1] == "sheet"]
        result = {}
        for sheet in sheets:
            rid = next(v for k, v in sheet.attrib.items() if k.rsplit("}", 1)[-1] == "id")
            target = rels[rid]
            result[sheet.get("name")] = archive.read(target.lstrip("/") if target.startswith("/") else "xl/" + target)
        return result


class TestImportReviewRegressions(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.root = Path(self.temp.name)
        self.service = WorkbookImportService(self.root / "business.db", self.root / "sources")
        self.repo = SQLiteSessionRepository(self.service.store.db_path)

    def preview(self, cells=None):
        source = self.service.upload(io.BytesIO(workbook_bytes(cells, sheet_name="RFQ_Exercise")), "review.xlsx")
        return self.service.create_preview(source["source_id"])

    def commit(self, premium="2.45001", cells=None):
        cells = known_cells() if cells is None else dict(cells)
        cells["N17"] = premium
        p = self.preview(cells)
        c = p["candidates"][0]
        d = {"candidate_id": c["candidate_id"], "action": "create", "reason": "Reviewed source correction",
             "acknowledged_findings": c["acknowledgements_required"], "acknowledge_removals": True}
        if c["target_options"]:
            target = c["target_options"][0]
            d.update(action="revision", target_session_id=target["session_id"],
                     expected_target_token=target["target_token"], expected_revision_id=target["active_revision_id"],
                     expected_row_version=target["row_version"])
        p = self.service.save_decisions(p["preview_id"], {"expected_version": p["version"], "decisions": [d]})
        self.assertTrue(p["can_commit"], p["candidates"][0]["review_errors"])
        return commit_preview(self.service, p["preview_id"], p["version"], "review-" + p["preview_id"])

    def rollback(self, batch):
        p = preview_rollback(self.service, batch["batch_id"])
        return execute_rollback(self.service, batch["batch_id"], p["rollback_token"], "Reviewed reversal", "rollback-" + batch["batch_id"])

    def assert_blocked_rollback_preserves_session(self, batch, expected_text):
        sid = batch["items"][0]["session_id"]
        with self.service.store.connection() as db:
            before = dict(db.execute("SELECT * FROM rfq_sessions WHERE session_id=?", (sid,)).fetchone())
        p = preview_rollback(self.service, batch["batch_id"])
        self.assertFalse(p["can_rollback"])
        self.assertIn(expected_text, " ".join(p["blocking_reasons"]))
        with self.assertRaises(ImportFailure) as failure:
            execute_rollback(self.service, batch["batch_id"], p["rollback_token"], "Reviewed reversal", "blocked-" + batch["batch_id"])
        self.assertEqual(failure.exception.code, "ROLLBACK_BLOCKED")
        self.assertEqual(failure.exception.status, 409)
        with self.service.store.connection() as db:
            self.assertEqual(before, dict(db.execute("SELECT * FROM rfq_sessions WHERE session_id=?", (sid,)).fetchone()))

    def test_rollback_rejects_changed_row_version_after_pointer_returns(self):
        self.commit()
        second = self.commit("2.50")
        third = self.commit("2.55")
        self.rollback(third)
        live = self.repo.load(second["items"][0]["session_id"])
        self.assertEqual(live["active_revision_id"], second["items"][0]["new_revision_id"])
        self.assertGreater(live["row_version"], second["items"][0]["after_row_version"])
        self.assert_blocked_rollback_preserves_session(second, "row version changed")

    def test_deleted_import_returns_blocked_rollback_without_crashing(self):
        batch = self.commit()
        self.repo.delete(batch["items"][0]["session_id"])
        self.assert_blocked_rollback_preserves_session(batch, "deleted or deactivated")

    def test_multi_rfq_evidence_and_errors_are_independent_in_both_directions(self):
        for error_cell in ("N17", "N57"):
            with self.subTest(error_cell=error_cell):
                cells = {**known_cells(), **shifted(known_cells(), 40)}
                cells[error_cell] = {"formula": "[external.xlsx]S!A1", "value": None}
                path = self.root / "multi.xlsx"
                path.write_bytes(workbook_bytes(cells, sheet_name="RFQ_Exercise"))
                first, second = extract_workbook(path)["candidates"]
                for candidate, own, other in ((first, "N17", "N57"), (second, "N57", "N17")):
                    self.assertEqual(candidate["status"], "blocked" if error_cell == own else "review")
                    self.assertEqual({f["candidate_id"] for f in candidate["findings"]}, {candidate["candidate_id"]})
                    self.assertIn(own, candidate["provenance"])
                    self.assertNotIn(other, candidate["provenance"])
                    refs = {s["range"] for sources in candidate["field_sources"].values() for s in sources}
                    self.assertIn(own, refs)
                    self.assertNotIn(other, refs)
                self.assertTrue(set(f["id"] for f in first["findings"]).isdisjoint(f["id"] for f in second["findings"]))

    def test_skip_blocked_rfq_commits_only_valid_neighbour(self):
        cells = {**known_cells(), **shifted(known_cells(), 40)}
        cells["N17"] = {"type": "e", "value": "#VALUE!"}
        p = self.preview(cells)
        first, second = p["candidates"]
        decisions = [{"candidate_id": first["candidate_id"], "action": "skip"},
                     {"candidate_id": second["candidate_id"], "action": "create", "acknowledged_findings": second["acknowledgements_required"]}]
        p = self.service.save_decisions(p["preview_id"], {"expected_version": p["version"], "decisions": decisions})
        self.assertTrue(p["can_commit"])
        result = commit_preview(self.service, p["preview_id"], p["version"], "skip-broken-neighbour")
        self.assertEqual([i["action"] for i in result["items"]], ["skip", "create"])
        self.assertEqual(len(self.repo.list()), 1)
        with self.service.store.connection() as db:
            saved = json.loads(db.execute("SELECT snapshot_json FROM rfq_revisions").fetchone()[0])
        self.assertIn("N57", saved["source_evidence"]["provenance"])
        self.assertNotIn("N17", saved["source_evidence"]["provenance"])

    def test_multi_rfq_context_is_bounded_and_shared_headers_still_apply(self):
        cells = {**known_cells(), **shifted(known_cells(), 40), "B40": "Currency", "C40": "EUR"}
        first, second = self.preview(cells)["candidates"]
        self.assertIn("UNIT_CONFLICT", [f["code"] for f in first["findings"]])
        self.assertNotIn("UNIT_CONFLICT", [f["code"] for f in second["findings"]])
        cells.update(B2="Currency", C2="EUR")
        for candidate in self.preview(cells)["candidates"]:
            self.assertIn("C2", candidate["provenance"])
            self.assertIn("UNIT_CONFLICT", [f["code"] for f in candidate["findings"]])

    def test_overlapping_header_blocks_cannot_silently_truncate_counterparties(self):
        cells = {**known_cells(), **shifted(known_cells(), 10)}
        first, second = self.preview(cells)["candidates"]
        self.assertEqual(first["status"], "blocked")
        self.assertIn("RFQ_BOUNDARY_UNKNOWN", [f["code"] for f in first["findings"]])
        self.assertEqual(second["status"], "review")

    def test_shifted_correction_retains_original_evidence_and_resets_decisions(self):
        cells = shifted(known_cells(), -4)
        cells["N13"] = {"type": "e", "value": "#VALUE!"}
        p = self.preview(cells)
        c = p["candidates"][0]
        p = self.service.save_decisions(p["preview_id"], {"expected_version": p["version"], "decisions": [{"candidate_id": c["candidate_id"], "action": "skip"}]})
        change = {"sheet_name": "RFQ_Exercise", "cell": "N13", "value": "2.30001", "reason": "Verified source premium"}
        p = self.service.save_decisions(p["preview_id"], {"expected_version": p["version"], "corrections": [change]})
        c = self.service.get_preview(p["preview_id"])["candidates"][0]
        self.assertEqual(c["status"], "review")
        self.assertEqual(c["snapshot"]["responses"][0]["quotes"][0]["premium"], "2.30001")
        self.assertEqual(c["provenance"]["N13"]["raw_value"], "#VALUE!")
        self.assertEqual(c["provenance"]["N13"]["correction"], change)
        self.assertIsNone(c["decision"])
        self.assertFalse(p["can_commit"])
        for cell in ("N12", "N1", "N999", "N1048577", "A13"):
            with self.subTest(cell=cell), self.assertRaises(ImportFailure) as failure:
                self.service.save_decisions(p["preview_id"], {"expected_version": p["version"], "corrections": [{**change, "cell": cell}]})
            self.assertEqual(failure.exception.code, "INVALID_CORRECTION")

    def test_corrections_accept_exposed_cells_from_each_rfq_on_same_sheet(self):
        p = self.preview({**known_cells(), **shifted(known_cells(), 40)})
        changes = [{"sheet_name": "RFQ_Exercise", "cell": cell, "value": value, "reason": "Checked source"}
                   for cell, value in (("N17", "2.31"), ("N57", "2.49"))]
        p = self.service.save_decisions(p["preview_id"], {"expected_version": p["version"], "corrections": changes})
        for candidate, change, other in zip(p["candidates"], changes, ("N57", "N17")):
            self.assertEqual(candidate["provenance"][change["cell"]]["corrected_value"], change["value"])
            self.assertNotIn(other, candidate["provenance"])

    def test_default_master_sync_preserves_other_months_and_prior_syncs(self):
        self.commit()
        sessions = self.repo.list_month("2026-09")
        payload = next(iter(sessions.values()))
        for monthly in (False, True):
            with self.subTest(monthly=monthly):
                master = self.root / f"master-{monthly}.xlsx"
                shutil.copyfile(find_template_workbook(), master)
                before = worksheet_parts(master)
                historical = {name: data for name, data in before.items() if "Aug" in name}
                self.assertTrue(historical)
                writer = RFQExcelWriter()
                result = (writer.sync_month_to_master("2026-09", sessions, master) if monthly
                          else writer.sync_to_master(payload["session"], payload["approved_cps"], master))
                self.assertTrue(result["success"], result)
                after = worksheet_parts(master)
                self.assertTrue(set(before).issubset(after))
                self.assertIn("6_Sep_26_RFQ1", after)
                for name, data in historical.items():
                    self.assertEqual(after[name], data, name)
                # A subsequent sync starts from the just-updated master too.
                october = {**payload["session"], "date": "2026-10-07", "session_id": "20261007-01"}
                result = writer.sync_to_master(october, payload["approved_cps"], master)
                self.assertTrue(result["success"], result)
                last = worksheet_parts(master)
                self.assertEqual(last["6_Sep_26_RFQ1"], after["6_Sep_26_RFQ1"])
                self.assertIn("7_Oct_26_RFQ1", last)

    def test_failed_sync_keeps_master_bytes_unchanged(self):
        master = self.root / "master.xlsx"
        shutil.copyfile(find_template_workbook(), master)
        before = file_hash(master)
        with patch.object(RFQExcelWriter, "_export_sessions_to_package", side_effect=PermissionError("locked")):
            writer = RFQExcelWriter()
            for result in (writer.sync_to_master({}, {}, master), writer.sync_month_to_master("2026-09", {}, master)):
                self.assertFalse(result["success"])
                self.assertTrue(result["locked"])
                self.assertEqual(file_hash(master), before)
        self.assertFalse(master.with_suffix(".tmp_sync.xlsx").exists())

    def test_delayed_export_retry_reuses_verified_artifact_and_manifest(self):
        batch = self.commit()
        first = export_batch(self.service, batch["batch_id"])
        self.assertEqual(first["output_status"], "succeeded")
        time.sleep(2.2)  # Exposes changing workbook/ZIP timestamps in the original implementation.
        with patch("excel_writer.export_monthly_to_excel", side_effect=AssertionError("Retry must reuse verified file")):
            second = export_batch(self.service, batch["batch_id"])
        self.assertEqual(second["output_status"], "succeeded")
        self.assertEqual(first["outputs"], second["outputs"])
        with self.service.store.connection() as db:
            manifests = db.execute("SELECT * FROM report_manifests").fetchall()
        self.assertEqual(len(manifests), 1)
        self.assertEqual(file_hash(manifests[0]["output_path"]), manifests[0]["output_hash"])

    def test_modified_export_gets_new_path_without_overwriting_prior_artifact(self):
        batch = self.commit()
        first = export_batch(self.service, batch["batch_id"])["outputs"][0]
        original_path = Path(first["path"])
        original_path.write_bytes(b"Externally modified workbook")
        second = export_batch(self.service, batch["batch_id"])
        self.assertEqual(second["output_status"], "succeeded")
        replacement = second["outputs"][0]
        self.assertNotEqual(first["path"], replacement["path"])
        self.assertEqual(original_path.read_bytes(), b"Externally modified workbook")
        self.assertEqual(file_hash(replacement["path"]), replacement["sha256"])
        with self.service.store.connection() as db:
            old = db.execute("SELECT output_path,output_hash FROM report_manifests WHERE report_id=?", (first["report_id"],)).fetchone()
        self.assertEqual(tuple(old), (first["path"], first["sha256"]))

    def test_missing_export_regenerates_frozen_revision_at_new_path(self):
        batch = self.commit()
        first = export_batch(self.service, batch["batch_id"])["outputs"][0]
        Path(first["path"]).unlink()
        self.commit("9.99")  # Live revision now differs from the report's selection.
        with patch("excel_writer.export_monthly_to_excel", wraps=export_monthly_to_excel) as writer:
            retry = export_batch(self.service, batch["batch_id"])
        self.assertEqual(retry["output_status"], "succeeded")
        self.assertNotEqual(first["path"], retry["outputs"][0]["path"])
        payload = next(iter(writer.call_args.args[1].values()))
        self.assertEqual(str(payload["approved_cps"]["ANZ"]["quotes"][0]["premium"]), "2.45001")
        with self.service.store.connection() as db:
            chosen = json.loads(db.execute("SELECT revision_selection_json FROM report_manifests WHERE report_id=?", (retry["outputs"][0]["report_id"],)).fetchone()[0])
        self.assertEqual(chosen, {batch["items"][0]["session_id"]: batch["items"][0]["new_revision_id"]})

    def test_partial_export_retry_preserves_success_and_records_failure(self):
        cells = {**known_cells(), **shifted(known_cells(), 40)}
        cells["C57"] = "2026-10-07"
        p = self.preview(cells)
        decisions = [{"candidate_id": c["candidate_id"], "action": "create", "acknowledged_findings": c["acknowledgements_required"]} for c in p["candidates"]]
        p = self.service.save_decisions(p["preview_id"], {"expected_version": p["version"], "decisions": decisions})
        batch = commit_preview(self.service, p["preview_id"], p["version"], "two-month-export")
        def fail_second(month, *args, **kwargs):
            if month == "2026-10":
                raise PermissionError("Second output is locked")
            return export_monthly_to_excel(month, *args, **kwargs)
        with patch("excel_writer.export_monthly_to_excel", side_effect=fail_second):
            first = export_batch(self.service, batch["batch_id"])
        self.assertEqual(first["output_status"], "failed")
        self.assertEqual(len(first["outputs"]), 1)
        with self.service.store.connection() as db:
            self.assertEqual(db.execute("SELECT count(*) FROM report_manifests WHERE output_status='failed'").fetchone()[0], 1)
            revisions_before = db.execute("SELECT count(*) FROM rfq_revisions").fetchone()[0]
        with patch("excel_writer.export_monthly_to_excel", wraps=export_monthly_to_excel) as writer:
            retry = export_batch(self.service, batch["batch_id"])
        self.assertEqual(retry["output_status"], "succeeded")
        self.assertNotIn("output_error", retry)
        self.assertEqual(first["outputs"][0], retry["outputs"][0])
        self.assertEqual(writer.call_count, 1)
        self.assertEqual(writer.call_args.args[0], "2026-10")
        with self.service.store.connection() as db:
            self.assertEqual(db.execute("SELECT count(*) FROM rfq_revisions").fetchone()[0], revisions_before)
            for manifest in db.execute("SELECT * FROM report_manifests WHERE output_status='succeeded'"):
                self.assertEqual(file_hash(manifest["output_path"]), manifest["output_hash"])

    def test_retry_after_rollback_keeps_rollback_metadata_and_stale_report(self):
        batch = self.commit()
        first = export_batch(self.service, batch["batch_id"])
        self.assertEqual(get_batch_detail(self.service, batch["batch_id"])["outputs"], first["outputs"])
        self.rollback(batch)
        rolled_back = get_batch(self.service, batch["batch_id"])
        retry = export_batch(self.service, batch["batch_id"])
        self.assertEqual(first["outputs"], retry["outputs"])
        self.assertEqual(retry["rollback"], rolled_back["rollback"])
        self.assertEqual(retry["state"], "rolled_back")
        self.assertEqual(preview_rollback(self.service, batch["batch_id"])["rollback_info"], retry["rollback"])
        history = list_batches(self.service)["batches"][0]
        self.assertEqual(history["state"], "rolled_back")
        self.assertEqual(history["rollback_info"], retry["rollback"])
        self.assertTrue(history["committed_at"])
        with self.service.store.connection() as db:
            self.assertEqual(db.execute("SELECT output_status FROM report_manifests").fetchone()[0], "stale_due_to_rollback")

    def test_rollback_during_export_preserves_metadata_and_marks_new_report_stale(self):
        batch = self.commit()
        def rollback_then_write(*args, **kwargs):
            self.rollback(batch)
            return export_monthly_to_excel(*args, **kwargs)
        with patch("excel_writer.export_monthly_to_excel", side_effect=rollback_then_write):
            result = export_batch(self.service, batch["batch_id"])
        self.assertEqual(result["output_status"], "succeeded")
        self.assertEqual(result["state"], "rolled_back")
        self.assertIn("rollback", result)
        with self.service.store.connection() as db:
            self.assertEqual(db.execute("SELECT output_status FROM report_manifests").fetchone()[0], "stale_due_to_rollback")
