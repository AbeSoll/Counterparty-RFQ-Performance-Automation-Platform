"""SQLite-backed RFQ session manager with non-destructive JSON migration."""

from __future__ import annotations

import json
import math
import os
import re
from calendar import monthrange
from datetime import datetime
from pathlib import Path
from typing import Any, Dict, Iterable, List, Optional

from analytics_engine import calculate_monthly_summary
from rfq_platform.domain.rules import CANONICAL_CPS, canonical_cp_name
from database import SQLiteSessionRepository
from rfq_platform.domain.counterparties import session_directory
from rfq_platform.application.structure_composer import require_legacy_scope
from rfq_platform.domain.time import session_activity_dates
from runtime_paths import runtime_default


PROJECT_ROOT = Path(__file__).resolve().parent
SESSIONS_DIR = runtime_default('sessions', PROJECT_ROOT / "data" / "sessions")
DEFAULT_DB_PATH = runtime_default('rfq_platform.db', PROJECT_ROOT / "data" / "rfq_platform.db")


def _environment_path(name: str) -> Optional[Path]:
    value = os.environ.get(name, "").strip()
    if not value:
        return None
    return Path(os.path.expandvars(os.path.expanduser(value))).resolve()


class SessionManager:
    """Persist sessions transactionally while retaining JSON compatibility backups."""

    def __init__(
        self,
        storage_dir: Optional[Path] = None,
        db_path: Optional[Path] = None,
        *,
        write_json_backup: bool = True,
        enable_flexible_structures: bool = True,
    ):
        if db_path is None:
            configured_db = _environment_path("RFQ_DB_PATH") if storage_dir is None else None
            if configured_db is not None:
                db_path = configured_db
            elif storage_dir is None:
                db_path = DEFAULT_DB_PATH
            else:
                db_path = Path(storage_dir) / "rfq_platform.db"
        if storage_dir is None:
            configured_sessions = _environment_path("RFQ_SESSION_BACKUP_DIR")
            if configured_sessions is not None:
                storage_dir = configured_sessions
            elif _environment_path("RFQ_DB_PATH") is not None:
                storage_dir = Path(db_path).resolve().parent / "sessions"
            else:
                storage_dir = SESSIONS_DIR
        self.storage_dir = Path(storage_dir)
        self.storage_dir.mkdir(parents=True, exist_ok=True)
        self.repository = SQLiteSessionRepository(Path(db_path), enable_flexible_structures=enable_flexible_structures)
        self.write_json_backup = write_json_backup
        # Schema 7 starts exclusively from SQLite. JSON recovery must be reviewed explicitly.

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
    def build_session_id(date_str: str, sequence: int = 1) -> str:
        date_part = re.sub(r"[^0-9]", "", str(date_str))[:8]
        return f"{date_part}-{max(1, int(sequence)):02d}"

    def next_exercise_sequence(self, date_str: str) -> int:
        return self.repository.next_exercise_sequence(str(date_str))

    def next_session_id(self, date_str: str) -> str:
        return self.build_session_id(date_str, self.next_exercise_sequence(date_str))

    @staticmethod
    def _without_dealer_fields(session_dict: dict) -> dict:
        """Drop obsolete Dealer fields while accepting legacy JSON payloads."""
        session = dict(session_dict or {})
        if session.get("structure_schema_version") == 2:
            return session
        session.pop("dealer_by_structure", None)
        session.pop("session_type", None)
        session.pop("legacy_session_type", None)
        session["bbg_benchmarks"] = {
            str(key): {k: v for k, v in benchmark.items() if k != "dealer"}
            if isinstance(benchmark, dict) else benchmark
            for key, benchmark in (session.get("bbg_benchmarks", {}) or {}).items()
        }
        return session

    def save_session(
        self,
        session_dict: dict,
        approved_cps: dict,
        *,
        event_type: str = "session_saved",
        inherit_insights: bool = False,
        expected: Optional[dict] = None,
    ) -> Path:
        session = self._without_dealer_fields(session_dict)
        date_str = str(session.get("date") or datetime.now().strftime("%Y-%m-%d"))
        session["date"] = date_str
        session_id = str(session.get("session_id") or "").strip()
        if not session_id:
            session["exercise_sequence"] = self.next_exercise_sequence(date_str)
            session_id = self.build_session_id(date_str, session["exercise_sequence"])
        else:
            try:
                session["exercise_sequence"] = max(1, int(session.get("exercise_sequence") or 1))
            except (TypeError, ValueError):
                session["exercise_sequence"] = 1
        session["session_id"] = session_id
        clean_cps = self._canonicalize_approved_cps(approved_cps)
        db_path = self.repository.save(
            session,
            clean_cps,
            event_type=event_type,
            inherit_insights=inherit_insights,
            expected=expected,
        )

        if self.write_json_backup:
            path = self._get_path(session_id)
            saved_record = self.repository.load(session_id) or {}
            payload = {
                "session": saved_record.get('session', session),
                "approved_cps": clean_cps,
                "saved_at": datetime.now().isoformat(),
                "persistence": {"source_of_truth": "sqlite", "database": str(db_path)},
            }
            if session.get('structure_schema_version') == 2:
                payload.update(snapshot_version=2, approved_cps=saved_record.get('approved_cps', {}))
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

    def get_session_by_date(self, date_str: str) -> Optional[dict]:
        session_id = self.repository.find_active_session_id_by_date(str(date_str))
        return self.load_session(session_id) if session_id else None

    def resolve_excel_import(
        self,
        date_str: str,
        exercise_sequence: int,
        source_workbook: str,
        source_sheet_name: str,
    ) -> dict:
        """Resolve one Excel RFQ sheet without conflating same-date sessions."""
        return self.repository.resolve_import_target(
            date_str,
            exercise_sequence,
            source_workbook,
            source_sheet_name,
        )

    def delete_session(self, session_id: str, *, expected=None) -> bool:
        return self.repository.delete(str(session_id), expected=expected)

    def get_monthly_sessions(self, month_str: str, *, strict: bool = True) -> Dict[str, dict]:
        sessions = self.repository.list_month(month_str)
        return require_legacy_scope(sessions) if strict else sessions

    def get_monthly_cumulative_metrics(
        self,
        month_str: str,
        *,
        selected_session_ids: Optional[Iterable[str]] = None,
        include_synthetic: bool = True,
    ) -> Dict[str, Any]:
        return self.get_cumulative_metrics(
            scope="monthly",
            month_str=month_str,
            selected_session_ids=selected_session_ids,
            include_synthetic=include_synthetic,
        )

    def get_cumulative_metrics(
        self,
        *,
        scope: str = "monthly",
        month_str: str,
        date_from: Optional[str] = None,
        date_to: Optional[str] = None,
        selected_session_ids: Optional[Iterable[str]] = None,
        include_synthetic: bool = True,
        excluded_cps: Iterable[str] = (),
        structure_key: str = "",
        analysis_mode: Optional[str] = None,
        reconcile_source: str = "",
    ) -> Dict[str, Any]:
        scope = str(scope or "monthly").strip().lower()
        if scope not in {"monthly", "mtd", "ytd", "custom"}:
            raise ValueError("scope must be monthly, mtd, ytd, or custom")

        anchor_month = str(month_str or "").strip().replace("_", "-")
        if not re.fullmatch(r"\d{4}-\d{2}", anchor_month):
            raise ValueError("month must use YYYY-MM format")
        try:
            anchor = datetime.strptime(anchor_month, "%Y-%m")
        except ValueError as exc:
            raise ValueError("month must be a valid YYYY-MM value") from exc

        last_day = monthrange(anchor.year, anchor.month)[1]
        if scope == "monthly":
            range_from = f"{anchor_month}-01"
            range_to = f"{anchor_month}-{last_day:02d}"
            period_label = anchor.strftime("%b %Y")
        elif scope in {"mtd", "ytd"}:
            # Existing callers without a cutoff retain their through-month YTD
            # contract. The UI supplies an explicit MYT business-date cutoff.
            if scope == 'mtd' and not str(date_to or '').strip():
                raise ValueError('MTD scope requires an explicit date_to cutoff')
            range_to = str(date_to or f"{anchor_month}-{last_day:02d}").strip()
            try:
                cutoff = datetime.strptime(range_to, "%Y-%m-%d")
            except ValueError as exc:
                raise ValueError("date_to must be a valid YYYY-MM-DD cutoff") from exc
            if cutoff.strftime('%Y-%m') != anchor_month or cutoff.strftime('%Y-%m-%d') != range_to:
                raise ValueError("date_to must be within the selected month")
            range_from = f"{anchor_month}-01" if scope == 'mtd' else f"{anchor.year}-01-01"
            period_label = f"{scope.upper()} through {cutoff.strftime('%d %b %Y')}"
        else:
            range_from = str(date_from or "").strip()
            range_to = str(date_to or "").strip()
            try:
                parsed_from = datetime.strptime(range_from, "%Y-%m-%d")
                parsed_to = datetime.strptime(range_to, "%Y-%m-%d")
            except ValueError as exc:
                raise ValueError("custom scope requires valid date_from and date_to values") from exc
            if parsed_from > parsed_to:
                raise ValueError("date_from must be on or before date_to")
            period_label = (
                f"{parsed_from.strftime('%d %b %Y')} - "
                f"{parsed_to.strftime('%d %b %Y')}"
            )

        all_in_range = self.repository.list_range(range_from, range_to)
        selected = list(selected_session_ids or [])
        if selected_session_ids is not None and (not selected or len(selected) != len(set(selected))):
            raise ValueError('Select at least one RFQ, without duplicates')
        if analysis_mode not in (None, "standard", "flexible"):
            raise ValueError('analysis_mode must be standard or flexible')

        # Full catalogue of in-range sessions so all dates remain visible in both modes
        full_available_sessions = [
            {
                "session_id": sid,
                "date": payload.get("session", {}).get("date", ""),
                "exercise_sequence": payload.get("session", {}).get("exercise_sequence") or 1,
                "approved_count": len(payload.get("approved_cps", {}) or {}),
                "is_flexible": payload.get("session", {}).get("structure_schema_version") == 2,
                "rfq_t": payload.get("session", {}).get("rfq_t", ""),
                **session_activity_dates(payload.get("session", {}), payload.get("approved_cps", {})),
            }
            for sid, payload in sorted(
                all_in_range.items(),
                key=lambda item: (
                    str(item[1].get("session", {}).get("date", "")),
                    str(item[0]),
                ),
            )
        ]

        # Determine effective analysis mode
        if analysis_mode:
            mode = analysis_mode
        elif selected:
            selected_flex = [all_in_range.get(sid, {}).get("session", {}).get("structure_schema_version") == 2 for sid in selected if sid in all_in_range]
            if selected_flex and all(selected_flex):
                mode = "flexible"
            elif selected_flex and not any(selected_flex):
                mode = "standard"
            elif any(selected_flex) and not all(selected_flex):
                raise ValueError('Select standard or flexible analysis_mode; mixed RFQ modes cannot be combined')
            else:
                mode = "flexible" if structure_key else ("flexible" if all(p.get("session", {}).get("structure_schema_version") == 2 for p in all_in_range.values()) and all_in_range else "standard")
        elif structure_key:
            mode = "flexible"
        elif all(p.get("session", {}).get("structure_schema_version") == 2 for p in all_in_range.values()) and all_in_range:
            mode = "flexible"
        else:
            mode = "standard"

        sessions = {
            sid: p for sid, p in all_in_range.items()
            if (p.get('session', {}).get('structure_schema_version') == 2) == (mode == 'flexible')
        }
        if set(selected) - sessions.keys():
            raise ValueError('Selected RFQs are outside this date range or structure mode')
        active_scope = {k: v for k, v in sessions.items() if not selected or k in selected}

        if mode == 'flexible':
            from rfq_platform.application.flexible_history import calculate_flexible_cumulative
            from rfq_platform.application.manual_reconciliation import manual_datasets, reconcile_records
            struct_key = str(structure_key or '').strip()
            if reconcile_source:
                if struct_key:
                    raise ValueError('Excel basis uses recorded workbook structures; clear the structure filter')
                result = reconcile_records(active_scope, reconcile_source, excluded_cps=excluded_cps)
                result.update(scope=scope, month=anchor_month, period_label=period_label,
                              date_from=range_from, date_to=range_to, selected_session_ids=list(active_scope))
            else:
                result = calculate_flexible_cumulative(
                    active_scope,
                    structure_key=struct_key,
                    excluded_cps=excluded_cps,
                    scope=scope,
                    month=anchor_month,
                    period_label=period_label,
                    date_from=range_from,
                    date_to=range_to,
                )
                result['manual_datasets'] = manual_datasets(active_scope)
            result["available_sessions"] = full_available_sessions
            insight_ids = result['selected_session_ids']
            selection = {sid: p.get('active_revision_id') for sid, p in sessions.items() if sid in insight_ids}
            result['revision_selection'] = selection
            result['report_id'] = self.repository.record_report(
                    selection,
                    {
                        'scope': scope,
                        'date_from': range_from,
                        'date_to': range_to,
                        'include_synthetic': include_synthetic,
                        'excluded_cps': sorted(excluded_cps),
                        'structure_key': struct_key,
                        'analysis_mode': 'flexible',
                        'reconcile_source': reconcile_source,
                    },
                    result
                )
            return result
        if reconcile_source:
            raise ValueError('Excel basis requires Flexible RFQ analysis')
        if structure_key:
            raise ValueError('structure_key requires flexible analysis_mode')
        require_legacy_scope(active_scope)
        insight_ids = selected or list(sessions)
        totals = {}
        for sid in dict.fromkeys(insight_ids):
            for cp, rating in sessions.get(sid, {}).get('insight_ratings', {}).items():
                totals.setdefault(cp, []).append(float(rating['score']))
        insights = {cp:sum(scores)/len(scores) for cp,scores in totals.items()}
        result = calculate_monthly_summary(
            anchor_month,
            sessions,
            selected_session_ids=selected or None,
            include_synthetic=include_synthetic,
            insight_scores=insights,
            scope=scope,
            period_label=period_label,
            date_from=range_from,
            date_to=range_to,
            excluded_cps=excluded_cps,
        )
        result["available_sessions"] = full_available_sessions
        selection = {sid:p['active_revision_id'] for sid,p in sessions.items() if sid in insight_ids}
        result['revision_selection'] = selection
        result['report_id'] = self.repository.record_report(selection, {'scope':scope,'date_from':range_from,'date_to':range_to,'include_synthetic':include_synthetic,'excluded_cps':sorted(excluded_cps),'analysis_mode':'standard'}, result)
        return result

    def save_insight_scores(
        self, session_id: str, ratings: Dict[str, Any], *, rated_by: str = "", expected=None
    ) -> None:
        if not self.load_session(session_id):
            raise ValueError(f"Session {session_id} not found")
        existing = self.repository.load_insight_scores(session_id)
        canonical: Dict[str, Any] = {}
        for raw_cp, value in ratings.items():
            cp = canonical_cp_name(raw_cp)
            if cp not in session_directory(self.load_session(session_id)['session']):
                raise ValueError(f"Unsupported counterparty: {raw_cp}")
            raw_score = value.get("score") if isinstance(value, dict) else value
            try:
                score = float(raw_score)
            except (TypeError, ValueError) as exc:
                raise ValueError(f"FO Insight score for {cp} must be numeric") from exc
            if not math.isfinite(score):
                raise ValueError(f"Market Insight score for {cp} must be a finite number")
            if isinstance(value, dict):
                value = dict(value)
                value["score"] = score
                rationale = str(value.get("rationale") or "").strip()
            else:
                value = score
                rationale = ""
            if (
                existing.get(cp, {}).get("source_type") == "inherited"
                and not rationale
            ):
                raise ValueError(
                    f"Rationale is required when overriding inherited FO Insight score for {cp}"
                )
            canonical[cp] = value
        self.repository.save_insight_scores(session_id, canonical, rated_by=rated_by, expected=expected)

    def load_insight_scores(self, session_id: str) -> Dict[str, dict]:
        if not self.load_session(session_id):
            raise ValueError(f"Session {session_id} not found")
        return self.repository.load_insight_scores(session_id)

    def load_insight_scores_for_sessions(
        self, session_ids: Iterable[str]
    ) -> List[dict]:
        return self.repository.load_insight_scores_for_sessions(session_ids)

    def reset_insight_scores_to_inherited(
        self, session_id: str, cp_codes: Iterable[str], *, expected=None
    ) -> None:
        if not self.load_session(session_id):
            raise ValueError(f"Session {session_id} not found")
        canonical: List[str] = []
        for raw_cp in cp_codes:
            cp = canonical_cp_name(raw_cp)
            if cp not in session_directory(self.load_session(session_id)['session']):
                raise ValueError(f"Unsupported counterparty: {raw_cp}")
            if cp not in canonical:
                canonical.append(cp)
        self.repository.reset_insight_scores_to_inherited(session_id, canonical, expected=expected)

    def get_month_insight_scores(self, session_ids: Iterable[str]) -> Dict[str, float]:
        return self.repository.load_month_insight_scores(session_ids)

    def _migrate_json_sessions(self) -> None:
        """Import only sessions absent from SQLite; original JSON files remain untouched."""
        for file_path in sorted(self.storage_dir.glob("*.json")):
            try:
                payload = json.loads(file_path.read_text(encoding="utf-8"))
                session = dict(payload.get("session", {}))
                session_id = str(session.get("session_id") or file_path.stem)
                session = self._without_dealer_fields(session)
                date_str = str(session.get("date") or "")
                # Date-only JSON files were the compatibility source for legacy
                # AM records. If that date is already in SQLite, do not create a
                # second exercise under a different technical key.
                if re.fullmatch(r"\d{8}", session_id):
                    existing_same_date = [
                        item for item in self.list_sessions() if item.get("date") == date_str
                    ]
                    if existing_same_date:
                        continue
                    session_id = self.build_session_id(date_str, 1)
                try:
                    exercise_sequence = max(1, int(session.get("exercise_sequence") or 1))
                except (TypeError, ValueError):
                    exercise_sequence = 1
                session["session_id"] = session_id
                session["exercise_sequence"] = exercise_sequence
                if self.repository.contains(session_id, include_deleted=True):
                    continue
                approved = self._canonicalize_approved_cps(payload.get("approved_cps", {}))
                self.repository.save(session, approved, event_type="json_migrated")
            except (OSError, ValueError, TypeError, json.JSONDecodeError):
                continue
