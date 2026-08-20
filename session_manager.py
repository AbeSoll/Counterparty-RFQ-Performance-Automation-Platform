"""SQLite-backed RFQ session manager with non-destructive JSON migration."""

from __future__ import annotations

import json
import re
from datetime import datetime
from pathlib import Path
from typing import Any, Dict, Iterable, List, Optional

from analytics_engine import calculate_monthly_summary
from business_rules import CANONICAL_CPS, canonical_cp_name
from database import SQLiteSessionRepository


PROJECT_ROOT = Path(__file__).resolve().parent
SESSIONS_DIR = PROJECT_ROOT / "data" / "sessions"
DEFAULT_DB_PATH = PROJECT_ROOT / "data" / "rfq_platform.db"


class SessionManager:
    """Persist sessions transactionally while retaining JSON compatibility backups."""

    def __init__(
        self,
        storage_dir: Optional[Path] = None,
        db_path: Optional[Path] = None,
        *,
        write_json_backup: bool = True,
    ):
        self.storage_dir = Path(storage_dir or SESSIONS_DIR)
        self.storage_dir.mkdir(parents=True, exist_ok=True)
        if db_path is None:
            db_path = DEFAULT_DB_PATH if storage_dir is None else self.storage_dir / "rfq_platform.db"
        self.repository = SQLiteSessionRepository(Path(db_path))
        self.write_json_backup = write_json_backup
        self._migrate_json_sessions()

    @property
    def db_path(self) -> Path:
        return self.repository.db_path

    def _get_path(self, session_id: str) -> Path:
        safe_id = re.sub(r"[^a-zA-Z0-9_\-]", "_", session_id)
        return self.storage_dir / f"{safe_id}.json"

    @staticmethod
    def _canonicalize_approved_cps(approved_cps: dict) -> dict:
        clean: Dict[str, dict] = {}
        for raw_name, value in (approved_cps or {}).items():
            if not isinstance(value, dict):
                continue
            cp_name = canonical_cp_name(raw_name or value.get("cp_name"))
            copied = dict(value)
            copied["cp_name"] = cp_name
            clean[cp_name] = copied
        return clean

    @staticmethod
    def build_session_id(date_str: str, session_type: str = "AM", sequence: int = 1) -> str:
        date_part = re.sub(r"[^0-9]", "", str(date_str))[:8]
        slot = str(session_type or "AM").strip().upper()
        if slot not in {"AM", "PM"}:
            slot = re.sub(r"[^A-Z0-9]", "", slot) or "AM"
        suffix = f"-{sequence}" if sequence > 1 else ""
        return f"{date_part}-{slot}{suffix}"

    def next_session_id(self, date_str: str, session_type: str = "AM") -> str:
        existing = {item["session_id"] for item in self.list_sessions()}
        sequence = 1
        while True:
            candidate = self.build_session_id(date_str, session_type, sequence)
            if candidate not in existing:
                return candidate
            sequence += 1

    def save_session(self, session_dict: dict, approved_cps: dict) -> Path:
        session = dict(session_dict or {})
        session_type = str(session.get("session_type") or "AM").upper()
        session["session_type"] = session_type
        session_id = str(session.get("session_id") or "").strip()
        if not session_id:
            session_id = self.next_session_id(
                session.get("date") or datetime.now().strftime("%Y-%m-%d"), session_type
            )
        session["session_id"] = session_id
        clean_cps = self._canonicalize_approved_cps(approved_cps)
        db_path = self.repository.save(session, clean_cps)

        if self.write_json_backup:
            path = self._get_path(session_id)
            payload = {
                "session": session,
                "approved_cps": clean_cps,
                "saved_at": datetime.now().isoformat(),
                "persistence": {"source_of_truth": "sqlite", "database": str(db_path)},
            }
            with path.open("w", encoding="utf-8") as handle:
                json.dump(payload, handle, indent=2, ensure_ascii=False, default=str)
            return path
        return db_path

    def load_session(self, session_id: str) -> Optional[dict]:
        data = self.repository.load(str(session_id))
        if data and isinstance(data.get("approved_cps"), dict):
            data["approved_cps"] = self._canonicalize_approved_cps(data["approved_cps"])
        return data

    def list_sessions(self) -> List[dict]:
        return self.repository.list()

    def delete_session(self, session_id: str) -> bool:
        return self.repository.delete(str(session_id))

    def get_monthly_sessions(self, month_str: str) -> Dict[str, dict]:
        return self.repository.list_month(month_str)

    def get_monthly_cumulative_metrics(
        self,
        month_str: str,
        *,
        selected_session_ids: Optional[Iterable[str]] = None,
        include_synthetic: bool = False,
    ) -> Dict[str, Any]:
        sessions = self.get_monthly_sessions(month_str)
        selected = list(selected_session_ids or [])
        insight_ids = selected or list(sessions)
        insights = self.repository.load_month_insight_scores(insight_ids)
        result = calculate_monthly_summary(
            month_str,
            sessions,
            selected_session_ids=selected or None,
            include_synthetic=include_synthetic,
            insight_scores=insights,
        )
        # Always expose the full same-month session catalogue so the UI can
        # keep unchecked dates visible while calculating only the selection.
        result["available_sessions"] = [
            {
                "session_id": session_id,
                "date": payload.get("session", {}).get("date", ""),
                "session_type": payload.get("session", {}).get("session_type") or "AM",
                "approved_count": len(payload.get("approved_cps", {}) or {}),
            }
            for session_id, payload in sorted(
                sessions.items(),
                key=lambda item: (
                    str(item[1].get("session", {}).get("date", "")),
                    str(item[0]),
                ),
            )
        ]
        return result

    def save_insight_scores(
        self, session_id: str, ratings: Dict[str, Any], *, rated_by: str = ""
    ) -> None:
        if not self.load_session(session_id):
            raise ValueError(f"Session {session_id} not found")
        canonical: Dict[str, Any] = {}
        for raw_cp, value in ratings.items():
            cp = canonical_cp_name(raw_cp)
            if cp not in CANONICAL_CPS:
                raise ValueError(f"Unsupported counterparty: {raw_cp}")
            raw_score = value.get("score") if isinstance(value, dict) else value
            try:
                score = float(raw_score)
            except (TypeError, ValueError) as exc:
                raise ValueError(f"FO Insight score for {cp} must be numeric") from exc
            if not 0 <= score <= 5:
                raise ValueError(f"FO Insight score for {cp} must be between 0 and 5")
            if isinstance(value, dict):
                value = dict(value)
                value["score"] = score
            else:
                value = score
            canonical[cp] = value
        self.repository.save_insight_scores(session_id, canonical, rated_by=rated_by)

    def get_month_insight_scores(self, session_ids: Iterable[str]) -> Dict[str, float]:
        return self.repository.load_month_insight_scores(session_ids)

    def _migrate_json_sessions(self) -> None:
        """Import only sessions absent from SQLite; original JSON files remain untouched."""
        for file_path in sorted(self.storage_dir.glob("*.json")):
            try:
                payload = json.loads(file_path.read_text(encoding="utf-8"))
                session = dict(payload.get("session", {}))
                session_id = str(session.get("session_id") or file_path.stem)
                session_type = str(session.get("session_type") or "AM").upper()
                # Canonicalise legacy date-only IDs during migration without
                # renaming or deleting their JSON backup files.
                if re.fullmatch(r"\d{8}", session_id):
                    session_id = f"{session_id}-{session_type}"
                session["session_id"] = session_id
                session["session_type"] = session_type
                if self.repository.contains(session_id, include_deleted=True):
                    continue
                approved = self._canonicalize_approved_cps(payload.get("approved_cps", {}))
                self.repository.save(session, approved, event_type="json_migrated")
            except (OSError, ValueError, TypeError, json.JSONDecodeError):
                continue
