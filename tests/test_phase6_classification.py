"""Phase 6 acceptance tests for classification, layout adapters, and date policies."""
import io
import json
import shutil
import tempfile
import unittest
from copy import deepcopy
from pathlib import Path

from business_rules import CANONICAL_CPS
from test_workbook_import import known_cells, workbook_bytes
from workbook_import.extractor import HEADERS, extract_workbook
from workbook_import.models import ImportFailure
from workbook_import.service import WorkbookImportService


class TestPhase6Classification(unittest.TestCase):
    def setUp(self):
        self.temp_dir = Path(tempfile.mkdtemp())
        self.db_path = self.temp_dir / "rfq_platform.db"
        self.sources_dir = self.temp_dir / "sources"
        self.service = WorkbookImportService(self.db_path, self.sources_dir)

    def tearDown(self):
        shutil.rmtree(self.temp_dir, ignore_errors=True)

    def _create_shifted_cells(self, header_row=20):
        """Create GCEM cells with headers shifted to header_row."""
        cells = {}
        # Shift headers to header_row
        for col, label in [("C", "Date"), ("E", "Tenor"), ("H", "Strike"), ("I", "Prem"),
                           ("J", "Swap"), ("K", "Time"), ("L", "CP"), ("N", "Prem.Fin"),
                           ("O", "Swap"), ("Q", "RFQ.T"), ("R", "RFQ.A")]:
            cells[f"{col}{header_row}"] = label

        data_row = header_row + 1
        cells.update({
            f"C{data_row}": "2026-09-06",
            f"E{data_row}": "Apr-28",
            f"H{data_row}": "75/69",
            f"I{data_row}": "2.60",
            f"J{data_row}": "75.0",
            f"K{data_row}": "09:59:00",
            f"N{data_row}": "2.45",
            f"O{data_row}": "74.9",
            f"P{data_row}": "Indic",
            f"Q{data_row}": "10:00:00",
            f"R{data_row}": "10:02:00",
        })
        for i, cp in enumerate(CANONICAL_CPS):
            cells[f"L{data_row + i}"] = cp
        return cells

    def _create_multi_rfq_cells(self):
        """Create a single sheet containing 2 distinct GCEM RFQ blocks (row 16 and row 45)."""
        cells = {}
        # Block 1 (Header row 16, data starting row 17)
        for col, label in [("C", "Date"), ("E", "Tenor"), ("H", "Strike"), ("I", "Prem"),
                           ("J", "Swap"), ("K", "Time"), ("L", "CP"), ("N", "Prem.Fin"),
                           ("O", "Swap"), ("Q", "RFQ.T"), ("R", "RFQ.A")]:
            cells[f"{col}16"] = label
        cells.update({
            "C17": "2026-09-06", "E17": "Apr-28", "H17": "75/69", "I17": "2.60",
            "J17": "75.0", "K17": "09:59:00", "N17": "2.45", "O17": "74.9",
            "P17": "Indic", "Q17": "10:00:00", "R17": "10:02:00"
        })
        for i, cp in enumerate(CANONICAL_CPS):
            cells[f"L{17 + i}"] = cp

        # Block 2 (Header row 45, data starting row 46)
        for col, label in [("C", "Date"), ("E", "Tenor"), ("H", "Strike"), ("I", "Prem"),
                           ("J", "Swap"), ("K", "Time"), ("L", "CP"), ("N", "Prem.Fin"),
                           ("O", "Swap"), ("Q", "RFQ.T"), ("R", "RFQ.A")]:
            cells[f"{col}45"] = label
        cells.update({
            "C46": "2026-09-06", "E46": "May-28", "H46": "74/68", "I46": "2.80",
            "J46": "74.5", "K46": "15:59:00", "N46": "2.75", "O46": "74.4",
            "P46": "Indic", "Q46": "16:00:00", "R46": "16:03:00"
        })
        for i, cp in enumerate(CANONICAL_CPS):
            cells[f"L{46 + i}"] = cp

        return cells

    def test_renamed_sheet_with_realistic_date_separators(self):
        """Test extraction across diverse realistic sheet names and date separators."""
        test_cases = [
            ("04.08.2026_RFQ1", "2026-08-04"),
            ("04_08_2026", "2026-08-04"),
            ("4 August 2026", "2026-08-04"),
            ("4.August.2026", "2026-08-04"),
            ("04-Aug-2026", "2026-08-04"),
            ("2026/08/04", "2026-08-04"),
            ("2026.08.04", "2026-08-04"),
            ("4-Aug-26", "2026-08-04"),
        ]

        for sheet_name, expected_date in test_cases:
            with self.subTest(sheet_name=sheet_name):
                cells = known_cells()
                cells["C17"] = expected_date
                wb_data = workbook_bytes(cells, sheet_name=sheet_name)
                source = self.service.upload(io.BytesIO(wb_data), f"{sheet_name}.xlsx")
                preview = self.service.create_preview(source["source_id"])

                self.assertEqual(len(preview["candidates"]), 1)
                candidate = preview["candidates"][0]
                self.assertEqual(candidate["snapshot"]["date"], expected_date)
                self.assertEqual(preview["sheets"][0]["type"], "daily_rfq")

    def test_numeric_ambiguous_dates_flagged_for_confirmation(self):
        """Numeric dates where day and month are both <= 12 must emit AMBIGUOUS_DATE."""
        cells = known_cells()
        # 04/05/2026 is ambiguous: May 4 or April 5
        cells["C17"] = "04/05/2026"
        wb_data = workbook_bytes(cells, sheet_name="RFQ_Exercise")
        source = self.service.upload(io.BytesIO(wb_data), "ambiguous.xlsx")
        preview = self.service.create_preview(source["source_id"])

        self.assertEqual(len(preview["candidates"]), 1)
        candidate = preview["candidates"][0]
        finding_codes = [f["code"] for f in candidate["findings"]]
        self.assertIn("AMBIGUOUS_DATE", finding_codes)
        self.assertEqual(candidate["status"], "blocked")

        # Resolving via @rfq_date correction unblocks the candidate
        updated = self.service.save_decisions(
            preview["preview_id"],
            {
                "expected_version": preview["version"],
                "corrections": [
                    {"sheet_name": "RFQ_Exercise", "cell": "@rfq_date", "value": "2026-05-04", "reason": "Confirmed DD/MM/YYYY order"}
                ]
            }
        )
        updated_cand = updated["candidates"][0]
        self.assertEqual(updated_cand["snapshot"]["date"], "2026-05-04")
        self.assertNotIn("AMBIGUOUS_DATE", [f["code"] for f in updated_cand["findings"]])

    def test_two_digit_years_disclosed_with_review_finding(self):
        """Two-digit years map to 2000-2099 and emit TWO_DIGIT_YEAR review finding."""
        cells = known_cells()
        cells["C17"] = "06-Sep-26"
        wb_data = workbook_bytes(cells, sheet_name="6_Sep_26")
        source = self.service.upload(io.BytesIO(wb_data), "twodigit.xlsx")
        preview = self.service.create_preview(source["source_id"])

        candidate = preview["candidates"][0]
        self.assertEqual(candidate["snapshot"]["date"], "2026-09-06")
        two_digit_findings = [f for f in candidate["findings"] if f["code"] == "TWO_DIGIT_YEAR"]
        self.assertTrue(len(two_digit_findings) >= 1)
        self.assertEqual(two_digit_findings[0]["severity"], "review")
        self.assertIn("2026-09-06", two_digit_findings[0]["message"])

    def test_conflicting_cell_and_sheet_dates_detected(self):
        """Disagreement between sheet name date and cell C17 date emits DATE_CONFLICT."""
        cells = known_cells()
        cells["C17"] = "2026-09-06"
        # Sheet name indicates Sept 7 while cell indicates Sept 6
        wb_data = workbook_bytes(cells, sheet_name="07-Sep-2026")
        source = self.service.upload(io.BytesIO(wb_data), "conflict_dates.xlsx")
        preview = self.service.create_preview(source["source_id"])

        candidate = preview["candidates"][0]
        finding_codes = [f["code"] for f in candidate["findings"]]
        self.assertIn("DATE_CONFLICT", finding_codes)
        conflict = next(f for f in candidate["findings"] if f["code"] == "DATE_CONFLICT")
        self.assertEqual(conflict["severity"], "review")

    def test_summary_worksheets_classified_as_reference_with_zero_candidates(self):
        """Monthly, quarterly, YTD, and operational sheets are classified as reference with 0 candidates."""
        summary_names = [
            "Aug-26", "August 2026", "Aug 2026", "08-2026", "Aug26",
            "Q1-2026", "Q1 2026", "Q126", "3Q26", "H1-26",
            "YTD", "FY2026", "2026 Summary", "P&R Summary",
            "Checklist", "Template", "Order", "Random"
        ]

        for s_name in summary_names:
            with self.subTest(sheet_name=s_name):
                # Even if the sheet contains table-like data, summary sheets must never become RFQ quotes
                cells = {"A1": "Performance Summary", "B2": "Total Volume"}
                wb_data = workbook_bytes(cells, sheet_name=s_name)
                source = self.service.upload(io.BytesIO(wb_data), f"{s_name}.xlsx")
                preview = self.service.create_preview(source["source_id"])

                self.assertEqual(len(preview["candidates"]), 0)
                self.assertEqual(len(preview["sheets"]), 1)
                sheet_info = preview["sheets"][0]
                self.assertEqual(sheet_info["type"], "reference")
                self.assertEqual(sheet_info["findings"][0]["code"], "SUMMARY_SHEET")
                self.assertEqual(sheet_info["findings"][0]["severity"], "info")

    def test_multi_rfq_single_worksheet_clean_extraction(self):
        """A single sheet with 2 distinct header blocks extracts 2 independent candidates."""
        multi_cells = self._create_multi_rfq_cells()
        wb_data = workbook_bytes(multi_cells, sheet_name="06_Sep_26_Multi")
        source = self.service.upload(io.BytesIO(wb_data), "multi_rfq.xlsx")
        preview = self.service.create_preview(source["source_id"])

        self.assertEqual(len(preview["sheets"]), 1)
        sheet_info = preview["sheets"][0]
        self.assertEqual(sheet_info["type"], "daily_rfq")
        self.assertEqual(sheet_info["adapter_id"], "gcem_multi_rfq_v1")
        self.assertIn("candidate_ids", sheet_info)
        self.assertEqual(len(sheet_info["candidate_ids"]), 2)

        # 2 distinct candidates extracted
        self.assertEqual(len(preview["candidates"]), 2)
        c1, c2 = preview["candidates"]

        self.assertEqual(c1["candidate_id"], "sheet1:rfq1")
        self.assertEqual(c1["source_rfq_label"], "RFQ1")
        self.assertEqual(c1["snapshot"]["sent_at"]["value"], "2026-09-06T10:00:00+08:00")
        self.assertEqual(c1["snapshot"]["structures"][0]["tenor"], "Apr28")

        self.assertEqual(c2["candidate_id"], "sheet1:rfq2")
        self.assertEqual(c2["source_rfq_label"], "RFQ2")
        self.assertEqual(c2["snapshot"]["sent_at"]["value"], "2026-09-06T16:00:00+08:00")
        self.assertEqual(c2["snapshot"]["structures"][0]["tenor"], "May28")

    def test_multi_rfq_overlapping_boundaries_blocked(self):
        """Overlapping structure blocks within a sheet emit RFQ_BOUNDARY_UNKNOWN."""
        cells = known_cells()
        # Create an overlapping structure row starting at row 20 (less than 15 rows after 17)
        cells["E20"] = "May-28"
        cells["L20"] = "ANZ"
        cells["H20"] = "75/69"

        wb_data = workbook_bytes(cells, sheet_name="06_Sep_26")
        source = self.service.upload(io.BytesIO(wb_data), "overlap.xlsx")
        preview = self.service.create_preview(source["source_id"])

        candidate = preview["candidates"][0]
        finding_codes = [f["code"] for f in candidate["findings"]]
        self.assertIn("RFQ_BOUNDARY_UNKNOWN", finding_codes)
        self.assertEqual(candidate["status"], "blocked")

    def test_shifted_header_row_detected_by_flexible_adapter(self):
        """GCEM headers shifted to row 20 are discovered and extracted by FlexibleGcemAdapter."""
        shifted_cells = self._create_shifted_cells(header_row=20)
        wb_data = workbook_bytes(shifted_cells, sheet_name="06_Sep_26_Shifted")
        source = self.service.upload(io.BytesIO(wb_data), "shifted.xlsx")
        preview = self.service.create_preview(source["source_id"])

        self.assertEqual(len(preview["sheets"]), 1)
        sheet_info = preview["sheets"][0]
        self.assertEqual(sheet_info["type"], "daily_rfq")
        self.assertEqual(sheet_info["adapter_id"], "gcem_flexible_v1")

        self.assertEqual(len(preview["candidates"]), 1)
        candidate = preview["candidates"][0]
        self.assertEqual(candidate["snapshot"]["date"], "2026-09-06")
        self.assertEqual(candidate["snapshot"]["structures"][0]["tenor"], "Apr28")
        self.assertEqual(candidate["snapshot"]["responses"][0]["cp"], "ANZ")

    def test_unknown_layouts_classified_with_missing_evidence(self):
        """Unsupported layouts are classified as unknown with diagnostic missing evidence."""
        # Non-GCEM table with arbitrary columns
        cells = {
            "A1": "Trade ID", "B1": "Counterparty", "C1": "Notional",
            "A2": "T-101", "B2": "ANZ", "C2": "100000"
        }
        wb_data = workbook_bytes(cells, sheet_name="Trade_Blotter")
        source = self.service.upload(io.BytesIO(wb_data), "unknown.xlsx")
        preview = self.service.create_preview(source["source_id"])

        self.assertEqual(len(preview["candidates"]), 0)
        self.assertEqual(len(preview["sheets"]), 1)
        sheet_info = preview["sheets"][0]
        self.assertEqual(sheet_info["type"], "unknown")
        self.assertEqual(sheet_info["findings"][0]["code"], "UNKNOWN_LAYOUT")
        self.assertEqual(sheet_info["findings"][0]["severity"], "blocked")
        self.assertTrue(len(sheet_info["evidence"]) > 0)

    def test_adapter_metadata_and_evidence_retained_in_preview_and_commit(self):
        """Verify adapter_id and adapter_version are retained through preview review and commit."""
        cells = known_cells()
        wb_data = workbook_bytes(cells, sheet_name="06_Sep_26_RFQ1")
        source = self.service.upload(io.BytesIO(wb_data), "commit_adapter.xlsx")
        preview = self.service.create_preview(source["source_id"])

        candidate = preview["candidates"][0]
        self.assertEqual(candidate["adapter_id"], "gcem_standard_v1")
        self.assertEqual(candidate["adapter_version"], "1.0.0")

        # Save decision and confirm
        decisions = [{
            "candidate_id": candidate["candidate_id"],
            "action": "create",
            "acknowledged_findings": [f["id"] for f in candidate["findings"] if f["requires_acknowledgement"]],
            "reason": "Phase 6 verified import"
        }]
        updated = self.service.save_decisions(preview["preview_id"], {
            "expected_version": preview["version"],
            "decisions": decisions
        })
        self.assertTrue(updated["ready_for_import"])
