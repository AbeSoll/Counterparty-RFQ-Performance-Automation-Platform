"""
excel_reader.py — Master Excel Workbook Ingestion & Two-Way Sync Engine
========================================================================
Reads existing dated sheets (e.g. '6_Aug_26', '11_Aug_26') directly from
'FY2027 PCHP CP P&R Analysis.xlsx', extracts all Bloomberg benchmark readings
and all 15 Counterparty quotes, and creates/updates session JSON files.
"""
from __future__ import annotations

import logging
import re
import zipfile
import xml.etree.ElementTree as ET
from datetime import datetime
from pathlib import Path
from typing import Any, Dict, List, Optional

from session_manager import SessionManager


logger = logging.getLogger(__name__)

OOXML_REQUIRED_PARTS = {
    "[Content_Types].xml",
    "xl/workbook.xml",
    "xl/_rels/workbook.xml.rels",
}
OLE_COMPOUND_SIGNATURE = bytes.fromhex("D0 CF 11 E0 A1 B1 1A E1")
PROTECTED_WORKBOOK_ERROR = (
    "The master workbook is protected by a Microsoft Sensitivity Label / "
    "Rights Management policy and cannot be processed by the automation "
    "platform. Please use an unprotected .xlsx workbook."
)
INVALID_WORKBOOK_ERROR = (
    "The master workbook is not a valid OOXML .xlsx workbook and cannot be "
    "processed by the automation platform. Please use a valid, unprotected "
    ".xlsx workbook."
)


class WorkbookValidationError(ValueError):
    """Raised when the configured master workbook cannot be safely ingested."""


def find_template_workbook() -> Path:
    target = Path(__file__).resolve().parent / "templates" / "FY2027 PCHP CP P&R Analysis.xlsx"
    return target


def format_excel_time(val: Any) -> str:
    """Format time string, float day-fraction, or datetime to clean HH:MM:SS."""
    if val is None:
        return "16:40:21"
    s = str(val).strip()
    if not s or s == "NA":
        return "16:40:21"

    # Numeric Excel day fraction (e.g. 0.6946875)
    try:
        f = float(s)
        if 0 < f < 1.0:
            total_sec = round(f * 86400)
            hrs = total_sec // 3600
            mins = (total_sec % 3600) // 60
            secs = total_sec % 60
            return f"{hrs:02d}:{mins:02d}:{secs:02d}"
    except ValueError:
        pass

    if "T" in s:
        s = s.split("T")[1]

    if ":" in s:
        parts = s.split(":")
        try:
            h = int(float(parts[0]))
            m = int(float(parts[1]))
            sec = round(float(parts[2])) if len(parts) > 2 else 0
            if sec >= 60:
                m += sec // 60
                sec = sec % 60
            if m >= 60:
                h += m // 60
                m = m % 60
            return f"{h:02d}:{m:02d}:{sec:02d}"
        except Exception:
            return s.split(".")[0]

    return s


class RFQExcelReader:
    """
    Ingests dated worksheets from the master Excel workbook into the platform.
    """

    def __init__(
        self,
        workbook_path: Optional[Path] = None,
        session_manager: Optional[SessionManager] = None,
    ):
        self.workbook_path = Path(workbook_path or find_template_workbook())
        self.session_manager = session_manager or SessionManager()

    def _validate_ooxml_workbook(self) -> None:
        """Reject protected, corrupt, and non-OOXML files before ingestion."""
        workbook_path = self.workbook_path.resolve()
        with workbook_path.open("rb") as workbook_file:
            signature_bytes = workbook_file.read(8)
        signature = " ".join(f"{byte:02X}" for byte in signature_bytes) or "<empty>"

        if zipfile.is_zipfile(workbook_path):
            with zipfile.ZipFile(workbook_path, "r") as workbook_zip:
                missing_parts = OOXML_REQUIRED_PARTS.difference(workbook_zip.namelist())
            if not missing_parts:
                logger.info(
                    "Workbook pre-validation succeeded: path=%s signature=%s detected_type=%s",
                    workbook_path,
                    signature,
                    "OOXML ZIP package",
                )
                return
            detected_type = "ZIP archive without required OOXML workbook parts"
        elif signature_bytes.startswith(OLE_COMPOUND_SIGNATURE):
            # MIP/IRM-protected OOXML files use an OLE container whose directory
            # contains these UTF-16 stream names instead of exposing a ZIP package.
            compound_data = workbook_path.read_bytes()
            mip_markers = (
                "EncryptedPackage".encode("utf-16le"),
                "DRMEncryptedDataSpace".encode("utf-16le"),
                "LabelInfo".encode("utf-16le"),
            )
            if all(marker in compound_data for marker in mip_markers):
                detected_type = "Microsoft MIP/IRM-protected Office document"
                message = PROTECTED_WORKBOOK_ERROR
            elif "EncryptedPackage".encode("utf-16le") in compound_data:
                detected_type = "Encrypted Microsoft Office document"
                message = PROTECTED_WORKBOOK_ERROR
            else:
                detected_type = "Legacy Microsoft OLE workbook"
                message = INVALID_WORKBOOK_ERROR
            logger.error(
                "Workbook pre-validation failed: path=%s signature=%s detected_type=%s",
                workbook_path,
                signature,
                detected_type,
            )
            raise WorkbookValidationError(message)
        elif signature_bytes.startswith(b"PK"):
            detected_type = "Corrupt or incomplete ZIP package"
        elif not signature_bytes:
            detected_type = "Empty file"
        else:
            detected_type = "Unsupported non-OOXML file"

        logger.error(
            "Workbook pre-validation failed: path=%s signature=%s detected_type=%s",
            workbook_path,
            signature,
            detected_type,
        )
        raise WorkbookValidationError(INVALID_WORKBOOK_ERROR)

    def _read_shared_strings(self, z: zipfile.ZipFile) -> List[str]:
        if "xl/sharedStrings.xml" not in z.namelist():
            return []
        ss_content = z.read("xl/sharedStrings.xml").decode("utf-8")
        root = ET.fromstring(ss_content)
        strings = []
        for si in root:
            t_parts = [e.text for e in si.iter() if e.tag.endswith("t") and e.text]
            strings.append("".join(t_parts))
        return strings

    def ingest_all_dated_sheets(self) -> List[dict]:
        """
        Scan the master workbook for dated sheets (e.g., '6_Aug_26', '11_Aug_26')
        and save them to data/sessions/ storage.
        """
        raise WorkbookValidationError('Direct workbook ingestion is retired. Upload, review and commit through the staged import workflow.')
        if not self.workbook_path.exists():
            return []

        self._validate_ooxml_workbook()
        results = []
        with zipfile.ZipFile(self.workbook_path, "r") as z:
            shared_strings = self._read_shared_strings(z)
            wb_xml = z.read("xl/workbook.xml").decode("utf-8")
            wb_rels_xml = z.read("xl/_rels/workbook.xml.rels").decode("utf-8")

            rel_map = {}
            for m in re.finditer(r'<Relationship Id="([^"]+)"[^>]*Target="([^"]+)"', wb_rels_xml):
                rel_map[m.group(1)] = m.group(2)

            seen_session_keys = set()
            for m in re.finditer(r'<sheet [^>]*name="([^"]+)"[^>]*r:id="([^"]+)"', wb_xml):
                sheet_name = m.group(1)
                rid = m.group(2)
                target = rel_map.get(rid, "")

                # Dated sheet, optionally carrying a numeric exercise suffix.
                # Legacy AM/PM suffixes remain readable for migration only.
                if re.match(
                    r"^\d{1,2}_[A-Za-z]{3}_\d{2}(?:_RFQ\d+|_(?:AM|PM)|_\d+)?$",
                    sheet_name,
                ):
                    target_file = f"xl/{target}"
                    if target_file in z.namelist():
                        parsed = self._parse_sheet(z, target_file, sheet_name, shared_strings)
                        if parsed:
                            sess_dict = parsed["session"]
                            approved = parsed["approved_cps"]
                            date_str = sess_dict["date"]
                            session_key = (date_str, sess_dict["exercise_sequence"])
                            if session_key in seen_session_keys:
                                raise ValueError(
                                    "Master workbook contains duplicate RFQ sequence "
                                    f"{date_str} RFQ{sess_dict['exercise_sequence']}"
                                )
                            seen_session_keys.add(session_key)
                            source_workbook = self.workbook_path.name
                            resolution = self.session_manager.resolve_excel_import(
                                sess_dict["date"],
                                sess_dict["exercise_sequence"],
                                source_workbook,
                                sheet_name,
                            )
                            sess_dict["session_id"] = resolution["session_id"]
                            sess_dict["source_workbook"] = source_workbook
                            sess_dict["source_sheet_name"] = sheet_name
                            if resolution["was_deleted"]:
                                action = "restored"
                            elif resolution["exists"]:
                                action = "updated"
                            else:
                                action = "created"

                            self.session_manager.save_session(
                                sess_dict,
                                approved,
                                event_type=f"excel_{action}",
                            )
                            results.append({
                                "sheet_name": sheet_name,
                                "session_id": sess_dict["session_id"],
                                "date": sess_dict["date"],
                                "exercise_sequence": sess_dict["exercise_sequence"],
                                "action": action,
                                "cp_count": len(approved),
                                "benchmark_count": len(sess_dict.get("bbg_benchmarks", {})),
                            })

        return results

    def _parse_sheet(
        self,
        z: zipfile.ZipFile,
        target_file: str,
        sheet_name: str,
        shared_strings: List[str],
    ) -> Optional[dict]:
        """
        Parses a single dated sheet XML and extracts session config & approved CPs.
        """
        root = ET.fromstring(z.read(target_file).decode("utf-8"))

        # Build grid dictionary: grid[row][col] = value_str
        grid: Dict[int, Dict[str, str]] = {}
        for row in root.iter():
            if not row.tag.endswith("row"):
                continue
            r_str = row.get("r")
            if not r_str:
                continue
            r = int(r_str)
            grid[r] = {}
            for c in row:
                if not c.tag.endswith("c"):
                    continue
                ref = c.get("r", "")
                col = "".join(filter(str.isalpha, ref))
                t = c.get("t", "")
                v = [ch.text for ch in c if ch.tag.endswith("v")]
                val = ""
                if v:
                    if t == "s":
                        try:
                            idx = int(v[0])
                            val = shared_strings[idx] if idx < len(shared_strings) else ""
                        except ValueError:
                            val = v[0]
                    else:
                        val = v[0]
                grid[r][col] = val

        # Parse session date from sheet name e.g. '6_Aug_26' -> '2026-08-06'
        m = re.match(
            r"^(\d{1,2})_([A-Za-z]{3})_(\d{2})(?:_RFQ(\d+)|_(AM|PM)|_(\d+))?$",
            sheet_name,
        )
        if m:
            day, mon, yr = int(m.group(1)), m.group(2), int(m.group(3))
            try:
                dt = datetime.strptime(f"{day:02d}-{mon}-20{yr:02d}", "%d-%b-%Y")
                date_str = dt.strftime("%Y-%m-%d")
            except Exception:
                date_str = grid.get(17, {}).get("C", f"20{yr:02d}-08-{day:02d}")
        else:
            date_str = grid.get(17, {}).get("C", "2026-08-06")

        # Legacy unsuffixed/AM/PM sheets map to RFQ1. Approved RFQn and legacy
        # numeric suffixes retain their explicit sequence.
        exercise_sequence = int((m.group(4) or m.group(6) or 1) if m else 1)
        session_id = f"{date_str.replace('-', '')}-{exercise_sequence:02d}"

        # Extract RFQ.T from row 17 Column Q
        raw_rfq_t = grid.get(17, {}).get("Q", "")
        detected_rfq_t = format_excel_time(raw_rfq_t) if raw_rfq_t else "16:40:21"

        blocks = [
            {"band": "-5",  "tenor": "Jan27", "header_row": 17},
            {"band": "-5",  "tenor": "Feb27", "header_row": 32},
            {"band": "-5",  "tenor": "Mar27", "header_row": 47},
            {"band": "-5",  "tenor": "Q127",  "header_row": 62},
            {"band": "-10", "tenor": "Jan27", "header_row": 77},
            {"band": "-10", "tenor": "Feb27", "header_row": 92},
            {"band": "-10", "tenor": "Mar27", "header_row": 107},
            {"band": "-10", "tenor": "Q127",  "header_row": 122},
        ]

        cp_offsets = {
            0: "ANZ", 1: "BNP", 2: "CITI", 3: "CIMB/I", 4: "JPM",
            5: "MACQ", 6: "MLIL", 7: "MSCG", 8: "SCBB/S", 9: "TOTSA",
            10: "NATIXIS", 11: "ENGIE", 12: "SUMI", 13: "MERC", 14: "ICBC",
        }

        bbg_benchmarks = {}
        cp_quotes: Dict[str, dict] = {
            cp: {
                "cp_name": cp,
                "confidence": 1.0,
                "rfq_a": "17:00:00",
                "quotes": [],
                "approved_at": datetime.now().isoformat(),
            }
            for cp in cp_offsets.values()
        }

        for blk in blocks:
            h = blk["header_row"]
            tenor = blk["tenor"]
            band = blk["band"]
            b_key = f"{tenor}|{band}"
            # Extract BBG readings
            strike_raw = grid.get(h, {}).get("H", "")
            prem = grid.get(h, {}).get("I", "")
            swap = grid.get(h, {}).get("J", "")
            raw_ts = grid.get(h, {}).get("K", "16:34:59")
            ts = format_excel_time(raw_ts)

            atm_s = "0"
            lwr_s = "0"
            if "/" in strike_raw:
                parts = strike_raw.split("/")
                atm_s = parts[0].strip()
                lwr_s = parts[1].replace("ATM", "").strip()

            bbg_benchmarks[b_key] = {
                "tenor": tenor,
                "band": band,
                "atm_strike": atm_s,
                "lower_strike": lwr_s,
                "premium": prem,
                "swap_ref": swap,
                "timestamp": ts,
            }

            # Extract CP rows
            for offset, cp in cp_offsets.items():
                r = h + offset
                row_data = grid.get(r, {})
                cp_prem = row_data.get("N", "")
                cp_swap = row_data.get("O", "")
                cp_rfq_a = row_data.get("R", "")

                if cp_prem:
                    try:
                        p_val = float(cp_prem)
                        s_val = float(cp_swap) if cp_swap else 0.0
                    except ValueError:
                        p_val = 0.0
                        s_val = 0.0

                    if p_val > 0:
                        cp_quotes[cp]["quotes"].append({
                            "tenor": tenor,
                            "band": band,
                            "atm_strike": float(atm_s) if atm_s else 0.0,
                            "lower_strike": float(lwr_s) if lwr_s else 0.0,
                            "premium": p_val,
                            "swap_ref": s_val,
                            "quote_type": "Indic",
                            "is_synthetic": False,
                        })

                if cp_rfq_a and cp_rfq_a != "NA":
                    clean_a = format_excel_time(cp_rfq_a)
                    cp_quotes[cp]["rfq_a"] = clean_a

        # Keep approved CPs with at least 1 quote
        approved_cps = {
            cp: data
            for cp, data in cp_quotes.items()
            if len(data["quotes"]) > 0
        }

        session_dict = {
            "session_id": session_id,
            "date": date_str,
            "exercise_sequence": exercise_sequence,
            "commodity": "Brent (CO1)",
            "rfq_t": detected_rfq_t,
            "tenors": ["Jan27", "Feb27", "Mar27", "Q127"],
            "bands": ["-5", "-10"],
            "tenor_band_pairs": [
                {"tenor": block["tenor"], "band": block["band"]}
                for block in blocks
            ],
            "expected_quote_count": 8,
            "bbg_benchmarks": bbg_benchmarks,
        }

        return {
            "session": session_dict,
            "approved_cps": approved_cps,
        }


def ingest_master_workbook(workbook_path: Optional[Path] = None) -> List[dict]:
    """Convenience helper to ingest all dated sheets into session storage."""
    reader = RFQExcelReader(workbook_path)
    return reader.ingest_all_dated_sheets()
