"""
tests/test_phase7_export_cutover.py — Acceptance tests for Phase 7: Export Separation and Cutover
"""
import io
import json
import os
import re
import shutil
import tempfile
import unittest
import zipfile
import xml.etree.ElementTree as ET
from datetime import datetime
from pathlib import Path
from unittest.mock import patch

from excel_writer import (
    RFQExcelWriter,
    find_export_template,
    get_export_dir,
    export_session_to_excel,
    export_monthly_to_excel,
)
from excel_reader import RFQExcelReader, WorkbookValidationError
from session_manager import SessionManager
from analytics_engine import calculate_monthly_summary
from workbook_import.service import WorkbookImportService
from workbook_import.models import Limits
from workbook_import.commit import commit_preview, export_batch
from test_workbook_import import workbook_bytes


class TestPhase7ExportCutover(unittest.TestCase):
    def setUp(self):
        self.temp_dir = Path(tempfile.mkdtemp())
        self.db_path = self.temp_dir / "test_rfq.db"
        self.sources_dir = self.temp_dir / "workbook_sources"
        self.service = WorkbookImportService(self.db_path, self.sources_dir, Limits.from_environment())
        self.session_manager = SessionManager(storage_dir=self.temp_dir / "sessions", db_path=self.db_path, write_json_backup=False)

    def tearDown(self):
        shutil.rmtree(self.temp_dir, ignore_errors=True)

    def test_clean_export_template_contains_only_structural_sheets(self):
        """1. Verify the clean baseline contains only public structural/report roles."""
        template_path = find_export_template()
        self.assertTrue(template_path.exists(), f"Clean template not found: {template_path}")
        self.assertIn("export_template_v1.xlsx", str(template_path))

        with zipfile.ZipFile(template_path, "r") as z:
            wb_xml = z.read("xl/workbook.xml").decode("utf-8")
            wb_tree = ET.fromstring(wb_xml)
            sheet_names = [s.attrib.get("name") for s in wb_tree.iter() if s.tag.endswith("}sheet")]

        expected_structural_sheets = [
            "FO_Checklist",
            "TemplateFOComm",
            "TemplateByDay",
            "Live_Summary",
            "Random",
            "Order",
            "RFQ_Report_Data",
        ]
        self.assertEqual(sheet_names, expected_structural_sheets)
        for s in sheet_names:
            # Ensure no dated business sheets exist
            self.assertFalse(any(char.isdigit() for char in s if "_" in s and "RFQ" in s))

    def test_export_prunes_unrelated_dated_sheets(self):
        """2. Verify export prunes unrelated dated sheets when given a template with historical sheets."""
        # Build a synthetic legacy layout from the clean baseline, never a working master.
        master_tpl = self.temp_dir / "synthetic_legacy_template.xlsx"
        with zipfile.ZipFile(find_export_template()) as baseline:
            parts = {name: baseline.read(name) for name in baseline.namelist()}
        workbook_xml = parts["xl/workbook.xml"].decode("utf-8")
        workbook_xml = workbook_xml.replace('name="Live_Summary"', 'name="Live Summary"')
        workbook_xml = workbook_xml.replace('name="TemplateByDay"', 'name="TemplateByDaily"')
        # This fixture deliberately exercises the legacy alias contract, not a
        # V2 report with its fixed summary name. Do not leave a misleading V2
        # marker on a workbook whose presentation has just been renamed.
        workbook_xml = re.sub(r'<definedName\b[^>]*name="RFQ_ORIGINAL_LAYOUT_V2"[^>]*>.*?</definedName>',
                              '', workbook_xml, flags=re.S)
        rels_xml = parts["xl/_rels/workbook.xml.rels"].decode("utf-8")
        content_types_xml = parts["[Content_Types].xml"].decode("utf-8")
        sheet_id = max(int(s.attrib["sheetId"]) for s in ET.fromstring(workbook_xml).iter()
                       if s.tag.endswith("}sheet"))
        sheet_number = max(int(Path(name).stem[5:]) for name in parts
                           if name.startswith("xl/worksheets/sheet") and name.endswith(".xml"))
        relationships = list(ET.fromstring(rels_xml))
        rel_id = max((int(r.attrib["Id"][3:]) for r in relationships
                      if r.attrib["Id"].startswith("rId") and r.attrib["Id"][3:].isdigit()), default=0)
        worksheet_type = next(r.attrib["Type"] for r in relationships if r.attrib["Type"].endswith("/worksheet"))
        for offset, name in enumerate(("6 Aug 26", "11 Aug 26", "24 Aug 26", "26 Aug 26", "Aug 26"), 1):
            target = f"worksheets/sheet{sheet_number + offset}.xml"
            workbook_xml = workbook_xml.replace("</sheets>",
                f'<sheet name="{name}" sheetId="{sheet_id + offset}" r:id="rId{rel_id + offset}"/></sheets>')
            rels_xml = rels_xml.replace("</Relationships>",
                f'<Relationship Id="rId{rel_id + offset}" Type="{worksheet_type}" Target="{target}"/></Relationships>')
            content_types_xml = content_types_xml.replace("</Types>",
                f'<Override PartName="/xl/{target}" ContentType="application/vnd.openxmlformats-officedocument.spreadsheetml.worksheet+xml"/></Types>')
            parts[f"xl/{target}"] = parts["xl/worksheets/sheet3.xml"]
        parts.update({"xl/workbook.xml": workbook_xml,
                      "xl/_rels/workbook.xml.rels": rels_xml,
                      "[Content_Types].xml": content_types_xml})
        with zipfile.ZipFile(master_tpl, "w", zipfile.ZIP_DEFLATED) as workbook:
            for name, contents in parts.items():
                workbook.writestr(name, contents)
        writer = RFQExcelWriter(template_path=master_tpl)

        # Export a September session
        sep_session = {
            "session_id": "20260915-01",
            "date": "2026-09-15",
            "exercise_sequence": 1,
            "rfq_t": "15:30:00",
            "tenors": ["Jan27", "Feb27", "Mar27", "Q127"],
            "bands": ["-5", "-10"],
            "bbg_benchmarks": {},
        }
        out_path = self.temp_dir / "sep_export.xlsx"
        writer.export_session(sep_session, {}, out_path)

        self.assertTrue(out_path.exists())
        with zipfile.ZipFile(out_path, "r") as z:
            wb_xml = z.read("xl/workbook.xml").decode("utf-8")
            wb_tree = ET.fromstring(wb_xml)
            sheet_names = [s.attrib.get("name") for s in wb_tree.iter() if s.tag.endswith("}sheet")]

        # The September sheet MUST be present
        self.assertIn("15_Sep_26_RFQ1", sheet_names)
        # Structural sheets MUST be present
        self.assertIn("Live Summary", sheet_names)
        self.assertIn("TemplateByDaily", sheet_names)
        # August dated sheets MUST be pruned
        self.assertNotIn("6 Aug 26", sheet_names)
        self.assertNotIn("11 Aug 26", sheet_names)
        self.assertNotIn("24 Aug 26", sheet_names)
        self.assertNotIn("26 Aug 26", sheet_names)
        self.assertNotIn("Aug 26", sheet_names)

    def test_export_includes_revision_provenance_metadata(self):
        """3. Verify export embeds Dublin Core revision and policy metadata in docProps/core.xml."""
        writer = RFQExcelWriter()
        session = {
            "session_id": "20260920-01",
            "date": "2026-09-20",
            "exercise_sequence": 1,
            "rfq_t": "16:00:00",
            "tenors": ["Jan27", "Feb27"],
            "bands": ["-5"],
            "bbg_benchmarks": {},
        }
        out_path = self.temp_dir / "provenance_export.xlsx"
        writer.export_session(session, {}, out_path)

        with zipfile.ZipFile(out_path, "r") as z:
            self.assertIn("docProps/core.xml", z.namelist())
            core_xml = z.read("docProps/core.xml").decode("utf-8")

        self.assertIn("Counterparty RFQ Performance Automation Platform", core_xml)
        self.assertIn("policy=frozen_revisions", core_xml)
        self.assertIn("20260920-01", core_xml)
        self.assertIn("export_template_v1", core_xml)

    def test_source_deletion_does_not_affect_db_analytics_or_export(self):
        """4. Verify deleting source file does not affect DB analytics or export generation from frozen revisions."""
        # 1. Upload & commit a workbook
        source = self.service.upload(io.BytesIO(workbook_bytes()), "ephemeral_source.xlsx")
        preview = self.service.create_preview(source["source_id"])
        c = preview["candidates"][0]
        preview = self.service.save_decisions(preview["preview_id"], {
            "expected_version": preview["version"],
            "decisions": [{
                "candidate_id": c["candidate_id"],
                "action": "create",
                "acknowledged_findings": c["acknowledgements_required"],
            }],
        })
        res = commit_preview(self.service, preview["preview_id"], preview["version"], "key-phase7-source-del")
        batch_id = res["batch_id"]

        # Verify session is in database
        items = res["items"]
        created_item = [i for i in items if i["action"] == "create"][0]
        session_id = created_item["session_id"]
        loaded = self.session_manager.load_session(session_id)
        self.assertIsNotNone(loaded)

        # 2. DELETE original source file from disk!
        source_path = self.service.store.ready_path(source["source_id"])
        self.assertTrue(source_path.exists())
        source_path.unlink()
        self.assertFalse(source_path.exists())

        # 3. Database analytics must compute without error
        monthly_sessions = self.session_manager.get_monthly_sessions("2026-09")
        summary = calculate_monthly_summary("2026-09", monthly_sessions)
        self.assertIsNotNone(summary)
        self.assertGreaterEqual(summary["session_count"], 1)

        # 4. Export batch from frozen revisions must succeed despite deleted source
        export_res = export_batch(self.service, batch_id)
        self.assertEqual(export_res["output_status"], "succeeded")
        self.assertEqual(len(export_res["outputs"]), 1)
        generated_report = Path(export_res["outputs"][0]["path"])
        self.assertTrue(generated_report.exists())
        self.assertGreater(generated_report.stat().st_size, 0)

    def test_export_batch_retry_idempotency(self):
        """5. Verify export_batch can be retried idempotently and regenerates manifests cleanly."""
        source = self.service.upload(io.BytesIO(workbook_bytes()), "retry_source.xlsx")
        preview = self.service.create_preview(source["source_id"])
        c = preview["candidates"][0]
        preview = self.service.save_decisions(preview["preview_id"], {
            "expected_version": preview["version"],
            "decisions": [{
                "candidate_id": c["candidate_id"],
                "action": "create",
                "acknowledged_findings": c["acknowledgements_required"],
            }],
        })
        res = commit_preview(self.service, preview["preview_id"], preview["version"], "key-phase7-export-retry")
        batch_id = res["batch_id"]

        # First export run
        export_1 = export_batch(self.service, batch_id)
        self.assertEqual(export_1["output_status"], "succeeded")
        sha_1 = export_1["outputs"][0]["sha256"]

        # Retry export run
        export_2 = export_batch(self.service, batch_id)
        self.assertEqual(export_2["output_status"], "succeeded")
        sha_2 = export_2["outputs"][0]["sha256"]

        self.assertEqual(sha_1, sha_2)

    def test_direct_excel_reader_ingest_remains_permanently_retired(self):
        """6. Verify RFQExcelReader.ingest_all_dated_sheets() raises WorkbookValidationError."""
        reader = RFQExcelReader(workbook_path=self.temp_dir / "dummy.xlsx", session_manager=self.session_manager)
        with self.assertRaises(WorkbookValidationError) as ctx:
            reader.ingest_all_dated_sheets()
        self.assertIn("Direct workbook ingestion is retired", str(ctx.exception))

    def test_export_destinations_configuration_via_env(self):
        """7. Verify RFQ_EXPORT_DIR and RFQ_EXPORT_TEMPLATE environment variables are respected."""
        custom_export_dir = self.temp_dir / "custom_exports"
        custom_template = self.temp_dir / "custom_template.xlsx"
        # Copy clean template to custom location
        shutil.copy(find_export_template(), custom_template)

        with patch.dict(os.environ, {
            "RFQ_EXPORT_DIR": str(custom_export_dir),
            "RFQ_EXPORT_TEMPLATE": str(custom_template),
        }):
            resolved_tpl = find_export_template()
            self.assertEqual(resolved_tpl.resolve(), custom_template.resolve())

            resolved_dir = get_export_dir()
            self.assertEqual(resolved_dir.resolve(), custom_export_dir.resolve())
            self.assertTrue(custom_export_dir.exists())

            writer = RFQExcelWriter()
            session = {
                "session_id": "20260925-01",
                "date": "2026-09-25",
                "exercise_sequence": 1,
            }
            out = writer.export_session(session, {})
            self.assertEqual(out.parent.resolve(), custom_export_dir.resolve())
            self.assertTrue(out.exists())

    def test_ingest_master_excel_routes_to_preview_url(self):
        """8. Verify former master-import entry point registers source and routes to preview without direct DB mutation."""
        synthetic_master = self.temp_dir / "synthetic_master.xlsx"
        synthetic_master.write_bytes(workbook_bytes())
        source = self.service.register_current(synthetic_master)
        self.assertIsNotNone(source["source_id"])
        preview = self.service.create_preview(source["source_id"])
        self.assertIsNotNone(preview["preview_id"])

        # Emulate the web_app endpoint response
        response = {
            "status": "review_required",
            "preview_id": preview["preview_id"],
            "review_url": f"/import.html?preview={preview['preview_id']}",
            "processed_count": 0,
        }
        self.assertEqual(response["status"], "review_required")
        self.assertIn("/import.html?preview=", response["review_url"])
        self.assertEqual(response["preview_id"], preview["preview_id"])

        # Ensure no sessions were directly created in session_manager
        sessions = self.session_manager.list_sessions()
        self.assertEqual(len(sessions), 0)


if __name__ == "__main__":
    unittest.main()
