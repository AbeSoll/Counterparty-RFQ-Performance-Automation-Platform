"""Phase 2 acceptance: isolated extraction, bounded uploads, evidence and recovery."""
import hashlib
import io
import json
import os
import sqlite3
import tempfile
import unittest
import zipfile
from copy import deepcopy
from contextlib import closing
from pathlib import Path
from unittest.mock import patch
from xml.sax.saxutils import escape

from business_rules import CANONICAL_CPS
from workbook_import.extractor import HEADERS, decimal_text, extract_workbook, validate_package
from workbook_import.models import ImportFailure, Limits
from workbook_import.service import WorkbookImportService
from workbook_import.storage import SourceStore, file_hash


def test_excel_decimal_noise_is_canonicalised_without_losing_supplied_precision():
    assert decimal_text('2.5499999999999998') == '2.55'
    assert decimal_text('74.180000000000007') == '74.18'
    assert decimal_text('2.45001') == '2.45001'


def known_cells():
    cells = dict(HEADERS)
    cells.update(C17="2026-09-06", E17="Apr-28", H17="75/69", I17="2.60001",
                 J17="75", K17="09:59:00", N17="2.45001", O17="74.9", P17="Indic", Q17="10:00:00", R17="10:02:00")
    cells.update({f"L{17+i}": cp for i, cp in enumerate(CANONICAL_CPS)})
    return cells


def workbook_bytes(cells=None, *, sheet_name="6_Sep_26_RFQ1", strict=False, extras=None, date1904=False):
    cells = known_cells() if cells is None else cells
    ns = "http://purl.oclc.org/ooxml/spreadsheetml/main" if strict else "http://schemas.openxmlformats.org/spreadsheetml/2006/main"
    rows = {}
    for ref, value in cells.items():
        row = int(''.join(filter(str.isdigit, ref)))
        if isinstance(value, dict):
            formula = f"<f>{escape(value['formula'])}</f>" if "formula" in value else ""
            saved = f"<v>{escape(str(value['value']))}</v>" if value.get("value") is not None else ""
            cell = f'<c r="{ref}" t="{value.get("type","n")}">{formula}{saved}</c>'
        else:
            cell = f'<c r="{ref}" t="inlineStr"><is><t>{escape(str(value))}</t></is></c>'
        rows.setdefault(row, []).append(cell)
    sheet = f'<worksheet xmlns="{ns}"><sheetData>' + ''.join(f'<row r="{row}">{"".join(values)}</row>' for row, values in sorted(rows.items())) + '</sheetData></worksheet>'
    parts = {
        "[Content_Types].xml": '<Types xmlns="http://schemas.openxmlformats.org/package/2006/content-types"><Override PartName="/xl/workbook.xml" ContentType="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet.main+xml"/></Types>',
        "xl/workbook.xml": f'<workbook xmlns="{ns}" xmlns:r="http://schemas.openxmlformats.org/officeDocument/2006/relationships"><workbookPr date1904="{int(date1904)}"/><sheets><sheet name="{escape(sheet_name)}" sheetId="1" r:id="rId1"/></sheets></workbook>',
        "xl/_rels/workbook.xml.rels": '<Relationships><Relationship Id="rId1" Target="worksheets/sheet1.xml"/></Relationships>',
        "xl/worksheets/sheet1.xml": sheet,
    }
    parts.update(extras or {})
    out = io.BytesIO()
    with zipfile.ZipFile(out, "w", zipfile.ZIP_DEFLATED) as archive:
        for name, data in parts.items(): archive.writestr(name, data)
    return out.getvalue()


class TestWorkbookStaging(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.root = Path(self.temp.name)
        self.db = self.root / "business.db"
        # Canary uses the same DB file but is never passed to a business repository.
        with closing(sqlite3.connect(self.db)) as db:
            db.execute("CREATE TABLE rfq_sessions(session_id TEXT PRIMARY KEY, payload TEXT)")
            db.execute("INSERT INTO rfq_sessions VALUES('existing','do not alter')")
            db.commit()
        self.service = WorkbookImportService(self.db, self.root / "sources")

    def tearDown(self):
        self.temp.cleanup()

    def upload(self, data=None, filename="test.xlsx"):
        return self.service.upload(io.BytesIO(data or workbook_bytes()), filename)

    def extract(self, cells=None, **kwargs):
        path = self.root / "input.xlsx"
        path.write_bytes(workbook_bytes(cells, **kwargs))
        before = path.read_bytes()
        result = extract_workbook(path)
        self.assertEqual(path.read_bytes(), before)
        return result

    def test_same_bytes_different_name_reuses_evidence_and_audits_attempt(self):
        data = workbook_bytes()
        first = self.upload(data)
        second = self.upload(data, "renamed.xlsx")
        self.assertEqual(first["source_id"], second["source_id"])
        self.assertTrue(second["duplicate"])
        with self.service.store.connection() as db:
            self.assertEqual(db.execute("SELECT COUNT(*) FROM workbook_sources").fetchone()[0], 1)
            payload = json.loads(db.execute("SELECT payload_json FROM audit_events WHERE event_type='workbook_upload_duplicate'").fetchone()[0])
        self.assertEqual(payload["filename"], "renamed.xlsx")
        self.assertEqual(self.service.store.ready_path(first["source_id"]).read_bytes(), data)

    def test_preview_persists_without_touching_business_or_allocating_session(self):
        source = self.upload()
        with patch("session_manager.SessionManager", side_effect=AssertionError("must not construct")):
            preview = self.service.create_preview(source["source_id"])
        self.assertEqual(self.service.get_preview(preview["preview_id"]), preview)
        self.assertFalse(preview["can_commit"])
        candidate = preview["candidates"][0]
        self.assertNotIn("session_id", candidate)
        self.assertEqual(candidate["snapshot"]["structures"][0]["tenor"], "Apr28")
        self.assertEqual(candidate["snapshot"]["structures"][0]["band"], "-6")
        self.assertEqual(candidate["snapshot"]["responses"][0]["quotes"][0]["premium"], "2.45001")
        self.assertIsNone(candidate["snapshot"]["responses"][0]["quotes"][0]["atm_strike"])
        self.assertEqual(candidate["provenance"]["N17"]["raw_value"], "2.45001")
        with closing(sqlite3.connect(self.db)) as db:
            self.assertEqual(db.execute("SELECT * FROM rfq_sessions").fetchall(), [("existing", "do not alter")])

    def test_extract_has_no_filesystem_write_or_database_dependency(self):
        path = self.root / "readonly.xlsx"
        path.write_bytes(workbook_bytes())
        before = sorted(str(p.relative_to(self.root)) for p in self.root.rglob("*"))
        with patch("sqlite3.connect", side_effect=AssertionError("no database access")):
            extract_workbook(path)
        self.assertEqual(before, sorted(str(p.relative_to(self.root)) for p in self.root.rglob("*")))

    def test_missing_times_stay_null_and_midnight_zero_is_valid(self):
        cells = known_cells()
        cells.pop("R17"); cells.pop("Q17"); cells["K17"] = {"value": 0}
        candidate = self.extract(cells)["candidates"][0]
        self.assertIsNone(candidate["snapshot"]["sent_at"]["value"])
        self.assertIsNone(candidate["snapshot"]["responses"][0]["arrival_at"]["value"])
        self.assertEqual(candidate["snapshot"]["benchmarks"][0]["valuation_at"], "2026-09-06T00:00:00+08:00")

    def test_rollover_requires_review_and_dated_negative_is_blocked(self):
        cells = known_cells(); cells.update(Q17="23:59:00", R17="00:01:00")
        candidate = self.extract(cells)["candidates"][0]
        self.assertEqual(candidate["snapshot"]["responses"][0]["arrival_at"]["status"], "proposed_rollover")
        self.assertIn("MIDNIGHT_ROLLOVER", [f["code"] for f in candidate["findings"]])
        cells["R17"] = "2026-09-06T00:01:00+08:00"
        self.assertIn("INVALID_TIME_INTERVAL", [f["code"] for f in self.extract(cells)["candidates"][0]["findings"]])

    def test_formula_caches_and_external_formula_are_never_evaluated(self):
        for value, code in (({"formula": "1+1", "value": "2"}, "FORMULA_CACHE_UNVERIFIED"),
                            ({"formula": "1+1"}, "FORMULA_CACHE_MISSING"),
                            ({"formula": "'[other.xlsx]Sheet1'!A1", "value": "2"}, "EXTERNAL_FORMULA"),
                            ({"formula": "1/0", "value": "#DIV/0!", "type": "e"}, "FORMULA_ERROR")):
            with self.subTest(code=code):
                cells = known_cells(); cells["N17"] = value
                candidate = self.extract(cells)["candidates"][0]
                self.assertIn(code, [f["code"] for f in candidate["findings"]])
                self.assertEqual(candidate["provenance"]["N17"]["formula"], value["formula"])

    def test_container_and_resource_failures_leave_business_untouched(self):
        for data in (b"not excel", bytes.fromhex("D0CF11E0A1B11AE1"),
                     workbook_bytes(extras={"../bad.xml": "<x/>"}),
                     workbook_bytes(extras={"evil.xml": '<!DOCTYPE x [<!ENTITY a "expanded">]><x>&a;</x>'}),
                     workbook_bytes(extras={"xl/vbaProject.bin": b"macro"})):
            with self.subTest(signature=data[:8]):
                with self.assertRaises(ImportFailure): self.upload(data)
        for limits in (Limits(upload_bytes=50), Limits(expanded_bytes=50), Limits(members=2), Limits(cells=2), Limits(worksheets=0)):
            other = WorkbookImportService(self.db, self.root / "sources", limits)
            with self.assertRaises(ImportFailure) as failure: other.upload(io.BytesIO(workbook_bytes()), "a.xlsx")
            self.assertEqual(failure.exception.code, "LIMIT_EXCEEDED")
        with closing(sqlite3.connect(self.db)) as db:
            self.assertEqual(db.execute("SELECT payload FROM rfq_sessions").fetchone()[0], "do not alter")

    def test_unknown_and_summary_sheets_do_not_become_quotes(self):
        self.assertEqual(self.extract({"A1": "hello"})["candidates"], [])
        self.assertEqual(self.extract(sheet_name="Live_Summary")["candidates"], [])
        result = self.extract(strict=True)
        self.assertEqual(len(result["candidates"]), 1)

    def test_date_conflict_and_cp_labels_are_not_silently_accepted(self):
        cells = known_cells(); cells["C17"] = "2026-09-07"; cells["L17"] = "CITI"
        candidate = self.extract(cells)["candidates"][0]
        codes = [f["code"] for f in candidate["findings"]]
        self.assertIn("DATE_CONFLICT", codes); self.assertIn("CP_CONFLICT", codes)
        self.assertEqual(candidate["status"], "blocked")

    def test_explicit_unit_conflict_blocks_candidate(self):
        cells = known_cells(); cells.update(A5="Currency", B5="EUR")
        candidate = self.extract(cells)["candidates"][0]
        self.assertIn("UNIT_CONFLICT", [f["code"] for f in candidate["findings"]])
        self.assertEqual(candidate["status"], "blocked")

    def test_additive_schema_does_not_change_business_schema_version(self):
        with self.service.store.connection() as db:
            db.execute("CREATE TABLE schema_metadata(key TEXT PRIMARY KEY, value TEXT)")
            db.execute("INSERT INTO schema_metadata VALUES('schema_version','6')")
        SourceStore(self.db, self.root / "sources")
        with self.service.store.connection() as db:
            self.assertEqual(db.execute("SELECT value FROM schema_metadata").fetchone()[0], "6")
            db.execute("UPDATE workbook_import_metadata SET value='99'")
        with self.assertRaises(ImportFailure): SourceStore(self.db, self.root / "sources")

    def test_orphan_temporary_file_is_quarantined_not_promoted(self):
        orphan = self.root / "sources" / ("c" * 32 + ".part")
        orphan.write_bytes(b"partial")
        self.service.store.recover()
        self.assertFalse(orphan.exists())
        self.assertEqual(len(list((self.root / "sources" / "quarantine").glob("*.part"))), 1)
        self.assertEqual(self.service.store.list_sources(), [])

    def test_current_workbook_registration_is_explicit_and_idempotent(self):
        path = self.root / "current.xlsx"; path.write_bytes(workbook_bytes())
        before = file_hash(path)
        first = self.service.register_current(path)
        second = self.service.register_current(path)
        self.assertEqual(first["source_id"], second["source_id"])
        self.assertEqual(before, file_hash(path))

    def test_changed_evidence_blocks_extraction(self):
        source = self.upload()
        self.service.store.ready_path(source["source_id"]).write_bytes(b"tampered")
        with self.assertRaises(ImportFailure) as failure: self.service.create_preview(source["source_id"])
        self.assertEqual(failure.exception.code, "SOURCE_INTEGRITY")
        self.assertEqual(self.service.store.source(source["source_id"])["state"], "failed")

    def test_recovery_before_and_after_rename_requires_verified_checksum(self):
        for after_rename in (False, True):
            source_id = ("a" if after_rename else "b") * 32
            data = workbook_bytes(sheet_name="6_Sep_26_RFQ2" if after_rename else "6_Sep_26_RFQ1")
            path = self.root / "sources" / (source_id + (".xlsx" if after_rename else ".part"))
            path.write_bytes(data)
            with self.service.store.connection() as db:
                db.execute("INSERT INTO workbook_sources(source_id,sha256,size_bytes,storage_key,original_filename,actor_kind,created_at,state) VALUES(?,?,?,?,?,'local_operator','2026-09-06','receiving')",
                           (source_id, hashlib.sha256(data).hexdigest(), len(data), source_id + ".xlsx", "a.xlsx"))
            self.service.store.recover()
            self.assertEqual(self.service.store.source(source_id)["state"], "ready")

    def test_expired_preview_returns_410_and_is_persisted(self):
        source = self.upload(); preview = self.service.create_preview(source["source_id"])
        with self.service.store.connection() as db:
            db.execute("UPDATE import_previews SET expires_at='2000-01-01T00:00:00+00:00' WHERE preview_id=?", (preview["preview_id"],))
        with self.assertRaises(ImportFailure) as failure: self.service.get_preview(preview["preview_id"])
        self.assertEqual(failure.exception.status, 410)
        with self.service.store.connection() as db:
            self.assertEqual(db.execute("SELECT state FROM import_previews").fetchone()[0], "expired")


class TestWorkbookHTTP(unittest.TestCase):
    def setUp(self):
        import web_app
        import threading
        from http.server import ThreadingHTTPServer
        self.web = web_app
        self.feature_patch = patch.dict(
            os.environ,
            {"RFQ_ENABLE_WORKBOOK_IMPORT": "1"},
        )
        self.feature_patch.start()
        self.temp = tempfile.TemporaryDirectory()
        self.original = web_app.workbook_import_service
        web_app.workbook_import_service = WorkbookImportService(Path(self.temp.name)/"test.db", Path(self.temp.name)/"sources")
        self.before_session = deepcopy(web_app.current_session.to_dict())
        self.before_cps = deepcopy(web_app.approved_cps)
        self.server = ThreadingHTTPServer(("127.0.0.1", 0), web_app.DashboardHandler)
        self.thread = threading.Thread(target=self.server.serve_forever, kwargs={"poll_interval": .01}, daemon=True)
        self.thread.start()

    def tearDown(self):
        self.server.shutdown(); self.server.server_close(); self.thread.join(5)
        self.web.workbook_import_service = self.original
        self.temp.cleanup()
        self.feature_patch.stop()

    def request(self, method, path, body=None, headers=None):
        import http.client
        connection = http.client.HTTPConnection("127.0.0.1", self.server.server_port, timeout=10)
        try:
            connection.request(method, path, body, headers or {})
            response = connection.getresponse()
            return response.status, json.loads(response.read())
        finally: connection.close()

    def raw_request(self, method, path):
        import http.client
        connection = http.client.HTTPConnection("127.0.0.1", self.server.server_port, timeout=10)
        try:
            connection.request(method, path)
            response = connection.getresponse()
            response.read()
            return response.status, response.getheader("Location")
        finally: connection.close()

    def test_upload_preview_read_duplicate_and_active_state_unchanged(self):
        data = workbook_bytes()
        body = b'--boundary\r\nContent-Disposition: form-data; name="file"; filename="a.xlsx"\r\nContent-Type: application/vnd.openxmlformats-officedocument.spreadsheetml.sheet\r\n\r\n' + data + b'\r\n--boundary--\r\n'
        headers = {"Content-Type": "multipart/form-data; boundary=boundary"}
        status, source = self.request("POST", "/api/workbook-sources", body, headers)
        self.assertEqual(status, 201)
        status, duplicate = self.request("POST", "/api/workbook-sources", body, headers)
        self.assertEqual(status, 200); self.assertEqual(source["source_id"], duplicate["source_id"])
        status, preview = self.request("POST", "/api/import-previews", json.dumps({"source_id": source["source_id"]}), {"Content-Type": "application/json"})
        self.assertEqual(status, 201)
        self.assertEqual(self.request("GET", "/api/import-previews/"+preview["preview_id"])[1], preview)
        decision_path = "/api/import-previews/" + preview["preview_id"] + "/decisions"
        decision_body = json.dumps({"expected_version": 1, "decisions": [{"candidate_id": preview["candidates"][0]["candidate_id"], "action": "skip"}]})
        status, review = self.request("POST", decision_path, decision_body, {"Content-Type": "application/json"})
        self.assertEqual(status, 200)
        self.assertTrue(review["ready_for_import"])
        self.assertFalse(review["can_commit"])
        self.assertEqual(self.request("POST", decision_path, decision_body, {"Content-Type": "application/json"})[0], 409)
        self.assertEqual(self.web.current_session.to_dict(), self.before_session)
        self.assertEqual(self.web.approved_cps, self.before_cps)

    def test_malformed_multipart_json_and_cross_origin_are_rejected(self):
        self.assertEqual(self.request("POST", "/api/workbook-sources", b"--bad", {"Content-Type":"multipart/form-data; boundary=bad"})[0], 400)
        self.assertEqual(self.request("POST", "/api/import-previews", "[]", {"Content-Type":"application/json"})[0], 400)
        self.assertEqual(self.request("POST", "/api/workbook-sources/register-current", "{}", {"Content-Type":"application/json", "Origin":"https://other.example"})[0], 403)
        self.assertEqual(self.request("POST", "/api/workbook-sources/register-current", '{"path":"C:/other.xlsx"}', {"Content-Type":"application/json"})[0], 400)

    def test_workbook_import_api_is_blocked_when_feature_is_disabled(self):
        with patch.dict(os.environ, {"RFQ_ENABLE_WORKBOOK_IMPORT": "0"}):
            status, payload = self.request("GET", "/api/workbook-sources")
            self.assertEqual(status, 403)
            self.assertEqual(payload["code"], "workbook_import_disabled")

            status, location = self.raw_request("GET", "/import.html")
            self.assertEqual(status, 303)
            self.assertEqual(location, "/?tab=parser")

            status, payload = self.request("POST", "/api/ingest-master-excel", "{}", {
                "Content-Type": "application/json",
            })
            self.assertEqual(status, 403)
            self.assertEqual(payload["code"], "workbook_import_disabled")


if __name__ == "__main__":
    unittest.main()
