"""
session_manager.py — Multi-Day Session Persistence & History Manager
===================================================================
Manages saving, loading, listing, and rolling up pricing sessions
from data/sessions/{session_id}.json.
Zero pip dependencies (uses stdlib json + pathlib).
"""
from __future__ import annotations

import json
import re
from datetime import datetime
from pathlib import Path
from typing import Any, Dict, List, Optional

SESSIONS_DIR = Path(__file__).resolve().parent / "data" / "sessions"


class SessionManager:
    """Handles persistence and retrieval of daily RFQ pricing sessions."""

    def __init__(self, storage_dir: Optional[Path] = None):
        self.storage_dir = storage_dir or SESSIONS_DIR
        self.storage_dir.mkdir(parents=True, exist_ok=True)
        self._ensure_seed_sessions()

    def _get_path(self, session_id: str) -> Path:
        safe_id = re.sub(r'[^a-zA-Z0-9_\-]', '_', session_id)
        return self.storage_dir / f"{safe_id}.json"

    @staticmethod
    def _canonicalize_approved_cps(approved_cps: dict) -> dict:
        canonical_map = {
            "ANZ": "ANZ",
            "BNP": "BNP",
            "CITI": "CITI",
            "CITIBANK": "CITI",
            "CIMB": "CIMB/I",
            "CIMB/I": "CIMB/I",
            "CIMBI": "CIMB/I",
            "JPM": "JPM",
            "JP MORGAN": "JPM",
            "JPMORGAN": "JPM",
            "MACQ": "MACQ",
            "MACQUARIE": "MACQ",
            "MLIL": "MLIL",
            "BOFA": "MLIL",
            "BAML": "MLIL",
            "MERRILL": "MLIL",
            "MSCG": "MSCG",
            "MS": "MSCG",
            "MORGAN STANLEY": "MSCG",
            "SCB": "SCBB/S",
            "SCBB": "SCBB/S",
            "SCBB/S": "SCBB/S",
            "SCBBS": "SCBB/S",
            "SCB/S": "SCBB/S",
            "STANDARD CHARTERED": "SCBB/S",
            "TOTSA": "TOTSA",
            "TOTAL": "TOTSA",
            "TOTALENERGIES": "TOTSA",
            "NATIXIS": "NATIXIS",
            "ENGIE": "ENGIE",
            "SUMI": "SUMI",
            "SUMITOMO": "SUMI",
            "MERC": "MERC",
            "MERCURIA": "MERC",
            "ICBC": "ICBC",
        }
        clean_dict = {}
        for raw_k, v in (approved_cps or {}).items():
            if not isinstance(v, dict):
                continue
            k_clean = str(raw_k).strip().upper()
            canonical_name = canonical_map.get(k_clean, k_clean)
            v_copy = dict(v)
            v_copy["cp_name"] = canonical_name
            clean_dict[canonical_name] = v_copy
        return clean_dict

    def save_session(self, session_dict: dict, approved_cps: dict) -> Path:
        """Persist a session's config and approved counterparty quotes."""
        session_id = session_dict.get("session_id") or datetime.now().strftime("%Y%m%d-AM")
        file_path = self._get_path(session_id)

        clean_cps = self._canonicalize_approved_cps(approved_cps)
        data = {
            "session": session_dict,
            "approved_cps": clean_cps,
            "saved_at": datetime.now().isoformat(),
        }

        with open(file_path, "w", encoding="utf-8") as f:
            json.dump(data, f, indent=2, default=str)

        return file_path

    def load_session(self, session_id: str) -> Optional[dict]:
        """Load a session's data by session_id."""
        file_path = self._get_path(session_id)
        if not file_path.exists():
            return None

        try:
            with open(file_path, "r", encoding="utf-8") as f:
                data = json.load(f)
            if "approved_cps" in data and isinstance(data["approved_cps"], dict):
                data["approved_cps"] = self._canonicalize_approved_cps(data["approved_cps"])
            return data
        except Exception:
            return None

    def list_sessions(self) -> List[dict]:
        """Return a sorted list of all available sessions with summary statistics."""
        sessions = []
        for file_path in self.storage_dir.glob("*.json"):
            try:
                with open(file_path, "r", encoding="utf-8") as f:
                    data = json.load(f)
                sess = data.get("session", {})
                cps = data.get("approved_cps", {})

                sessions.append({
                    "session_id": sess.get("session_id", file_path.stem),
                    "date": sess.get("date", ""),
                    "session_type": sess.get("session_type", "AM"),
                    "commodity": sess.get("commodity", "Brent (CO1)"),
                    "rfq_t": sess.get("rfq_t", ""),
                    "tenor_count": len(sess.get("tenors", [])),
                    "approved_count": len(cps),
                    "saved_at": data.get("saved_at", ""),
                })
            except Exception:
                continue

        # Sort descending by date and session_id
        sessions.sort(key=lambda x: (x.get("date", ""), x.get("session_id", "")), reverse=True)
        return sessions

    def delete_session(self, session_id: str) -> bool:
        """Delete a saved session."""
        file_path = self._get_path(session_id)
        if file_path.exists():
            file_path.unlink()
            return True
        return False

    def get_monthly_sessions(self, month_str: str) -> Dict[str, dict]:
        """
        Get all sessions belonging to a specific month (e.g. '2026-08' or 'Aug_26').
        Returns {session_id: full_session_data}
        """
        # Normalize month string (e.g., '2026-08' or 'Aug_26' or '202608')
        clean_month = month_str.replace("_", "").replace("-", "")
        if len(clean_month) == 6 and clean_month.isdigit():
            # YYYYMM format
            target_prefix = f"{clean_month[:4]}-{clean_month[4:]}"
        else:
            target_prefix = month_str

        monthly = {}
        for s in self.list_sessions():
            s_date = s.get("date", "")
            if s_date.startswith(target_prefix) or clean_month in s.get("session_id", ""):
                full = self.load_session(s["session_id"])
                if full:
                    monthly[s["session_id"]] = full

        return monthly

    def _ensure_seed_sessions(self):
        """If storage directory is empty, ingest real dated sessions from the master Excel workbook."""
        existing = list(self.storage_dir.glob("*.json"))
        if not existing:
            try:
                from excel_reader import RFQExcelReader
                reader = RFQExcelReader()
                reader.ingest_all_dated_sheets()
            except Exception as e:
                pass
