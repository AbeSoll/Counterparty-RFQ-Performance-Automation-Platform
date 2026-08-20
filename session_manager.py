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
        """Seed initial real-world GCEM pricing sessions (06-Aug-2026, 11-Aug-2026, 18-Aug-2026)."""
        # 1. Seed 2026-08-06 (PM)
        p1 = self._get_path("20260806-PM")
        if not p1.exists():
            s1 = {
                "session_id": "20260806-PM",
                "date": "2026-08-06",
                "session_type": "PM",
                "commodity": "Brent (CO1)",
                "tenors": ["Jan27", "Feb27", "Mar27", "Q127"],
                "bands": ["-5", "-10"],
                "rfq_t": "16:40:21",
                "bbg_benchmarks": {
                    "Jan27|-5": {"premium": 2.59, "swap": 74.27},
                    "Jan27|-10": {"premium": 4.52, "swap": 74.27},
                    "Feb27|-5": {"premium": 2.54, "swap": 73.80},
                    "Feb27|-10": {"premium": 4.47, "swap": 73.80},
                    "Mar27|-5": {"premium": 2.49, "swap": 73.34},
                    "Mar27|-10": {"premium": 4.40, "swap": 73.34},
                    "Q127|-5": {"premium": 2.54, "swap": 73.80},
                    "Q127|-10": {"premium": 4.46, "swap": 73.80},
                }
            }
            cps1 = {
                "MACQ": {
                    "cp_name": "MACQ", "rfq_a": "16:58:32", "confidence": 0.95,
                    "quotes": [
                        {"tenor": "Jan27", "band": "-5", "atm_strike": 74.0, "lower_strike": 69.0, "premium": 2.56, "swap_ref": 74.27},
                        {"tenor": "Jan27", "band": "-10", "atm_strike": 74.0, "lower_strike": 64.0, "premium": 4.43, "swap_ref": 74.27},
                        {"tenor": "Feb27", "band": "-5", "atm_strike": 73.5, "lower_strike": 68.5, "premium": 2.55, "swap_ref": 73.80},
                        {"tenor": "Feb27", "band": "-10", "atm_strike": 73.5, "lower_strike": 63.5, "premium": 4.47, "swap_ref": 73.80},
                        {"tenor": "Mar27", "band": "-5", "atm_strike": 73.0, "lower_strike": 68.0, "premium": 2.49, "swap_ref": 73.34},
                        {"tenor": "Mar27", "band": "-10", "atm_strike": 73.0, "lower_strike": 63.0, "premium": 4.38, "swap_ref": 73.34},
                        {"tenor": "Q127", "band": "-5", "atm_strike": 73.5, "lower_strike": 68.5, "premium": 2.53, "swap_ref": 73.80},
                        {"tenor": "Q127", "band": "-10", "atm_strike": 73.5, "lower_strike": 63.5, "premium": 4.43, "swap_ref": 73.80},
                    ]
                },
                "ANZ": {
                    "cp_name": "ANZ", "rfq_a": "17:03:34", "confidence": 0.95,
                    "quotes": [
                        {"tenor": "Jan27", "band": "-5", "atm_strike": 74.0, "lower_strike": 69.0, "premium": 2.66, "swap_ref": 74.27},
                        {"tenor": "Jan27", "band": "-10", "atm_strike": 74.0, "lower_strike": 64.0, "premium": 4.50, "swap_ref": 74.27},
                        {"tenor": "Feb27", "band": "-5", "atm_strike": 73.5, "lower_strike": 68.5, "premium": 2.62, "swap_ref": 73.80},
                        {"tenor": "Feb27", "band": "-10", "atm_strike": 73.5, "lower_strike": 63.5, "premium": 4.42, "swap_ref": 73.80},
                        {"tenor": "Mar27", "band": "-5", "atm_strike": 73.0, "lower_strike": 68.0, "premium": 2.56, "swap_ref": 73.34},
                        {"tenor": "Mar27", "band": "-10", "atm_strike": 73.0, "lower_strike": 63.0, "premium": 4.35, "swap_ref": 73.34},
                        {"tenor": "Q127", "band": "-5", "atm_strike": 73.5, "lower_strike": 68.5, "premium": 2.61, "swap_ref": 73.80, "is_synthetic": True},
                        {"tenor": "Q127", "band": "-10", "atm_strike": 73.5, "lower_strike": 63.5, "premium": 4.42, "swap_ref": 73.80, "is_synthetic": True},
                    ]
                }
            }
            self.save_session(s1, cps1)

        # 2. Seed 2026-08-11 (AM)
        p2 = self._get_path("20260811-AM")
        if not p2.exists():
            s2 = {
                "session_id": "20260811-AM",
                "date": "2026-08-11",
                "session_type": "AM",
                "commodity": "Brent (CO1)",
                "tenors": ["Jan27", "Feb27", "Mar27", "Q127"],
                "bands": ["-5", "-10"],
                "rfq_t": "10:15:00",
                "bbg_benchmarks": {
                    "Jan27|-5": {"premium": 2.70, "swap": 80.70},
                    "Jan27|-10": {"premium": 4.60, "swap": 80.70},
                    "Feb27|-5": {"premium": 2.65, "swap": 80.20},
                    "Feb27|-10": {"premium": 4.55, "swap": 80.20},
                    "Mar27|-5": {"premium": 2.60, "swap": 79.80},
                    "Mar27|-10": {"premium": 4.50, "swap": 79.80},
                    "Q127|-5": {"premium": 2.65, "swap": 80.23},
                    "Q127|-10": {"premium": 4.55, "swap": 80.23},
                }
            }
            cps2 = {
                "TOTSA": {
                    "cp_name": "TOTSA", "rfq_a": "10:23:45", "confidence": 0.95,
                    "quotes": [
                        {"tenor": "Jan27", "band": "-5", "atm_strike": 80.8, "lower_strike": 75.8, "premium": 2.59, "swap_ref": 80.70},
                        {"tenor": "Jan27", "band": "-10", "atm_strike": 80.8, "lower_strike": 70.8, "premium": 4.45, "swap_ref": 80.70},
                        {"tenor": "Feb27", "band": "-5", "atm_strike": 80.3, "lower_strike": 75.3, "premium": 2.55, "swap_ref": 80.20},
                        {"tenor": "Feb27", "band": "-10", "atm_strike": 80.3, "lower_strike": 70.3, "premium": 4.40, "swap_ref": 80.20},
                        {"tenor": "Mar27", "band": "-5", "atm_strike": 79.9, "lower_strike": 74.9, "premium": 2.52, "swap_ref": 79.80},
                        {"tenor": "Mar27", "band": "-10", "atm_strike": 79.9, "lower_strike": 69.9, "premium": 4.38, "swap_ref": 79.80},
                        {"tenor": "Q127", "band": "-5", "atm_strike": 80.3, "lower_strike": 75.3, "premium": 2.55, "swap_ref": 80.23},
                        {"tenor": "Q127", "band": "-10", "atm_strike": 80.3, "lower_strike": 70.3, "premium": 4.41, "swap_ref": 80.23},
                    ]
                },
                "SUMI": {
                    "cp_name": "SUMI", "rfq_a": "10:24:12", "confidence": 0.95,
                    "quotes": [
                        {"tenor": "Jan27", "band": "-5", "atm_strike": 80.7, "lower_strike": 75.7, "premium": 2.62, "swap_ref": 80.70},
                        {"tenor": "Jan27", "band": "-10", "atm_strike": 80.7, "lower_strike": 70.7, "premium": 4.48, "swap_ref": 80.70},
                        {"tenor": "Feb27", "band": "-5", "atm_strike": 80.2, "lower_strike": 75.2, "premium": 2.58, "swap_ref": 80.20},
                        {"tenor": "Feb27", "band": "-10", "atm_strike": 80.2, "lower_strike": 70.2, "premium": 4.43, "swap_ref": 80.20},
                        {"tenor": "Mar27", "band": "-5", "atm_strike": 79.8, "lower_strike": 74.8, "premium": 2.54, "swap_ref": 79.80},
                        {"tenor": "Mar27", "band": "-10", "atm_strike": 79.8, "lower_strike": 69.8, "premium": 4.40, "swap_ref": 79.80},
                        {"tenor": "Q127", "band": "-5", "atm_strike": 80.2, "lower_strike": 75.2, "premium": 2.58, "swap_ref": 80.23},
                        {"tenor": "Q127", "band": "-10", "atm_strike": 80.2, "lower_strike": 70.2, "premium": 4.44, "swap_ref": 80.23},
                    ]
                }
            }
            self.save_session(s2, cps2)
