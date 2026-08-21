"""SQLite persistence for RFQ sessions, quotes, benchmarks, and audit events."""

from __future__ import annotations

import json
import sqlite3
from contextlib import contextmanager
from datetime import datetime
from pathlib import Path
from typing import Any, Dict, Iterable, Optional

from business_rules import CANONICAL_CPS, CP_CLASSIFICATION


SCHEMA_VERSION = 4


class SQLiteSessionRepository:
    def __init__(self, db_path: Path):
        self.db_path = Path(db_path)
        self.db_path.parent.mkdir(parents=True, exist_ok=True)
        self._initialise()

    def _connect(self) -> sqlite3.Connection:
        connection = sqlite3.connect(self.db_path, timeout=10)
        connection.row_factory = sqlite3.Row
        connection.execute("PRAGMA foreign_keys = ON")
        connection.execute("PRAGMA busy_timeout = 10000")
        return connection

    @contextmanager
    def _connection(self):
        connection = self._connect()
        try:
            with connection:
                yield connection
        finally:
            connection.close()

    def _initialise(self) -> None:
        with self._connection() as connection:
            connection.execute("PRAGMA journal_mode = WAL")
            connection.executescript(
                """
                CREATE TABLE IF NOT EXISTS schema_metadata (
                    key TEXT PRIMARY KEY,
                    value TEXT NOT NULL
                );
                CREATE TABLE IF NOT EXISTS counterparties (
                    code TEXT PRIMARY KEY,
                    classification TEXT NOT NULL,
                    active INTEGER NOT NULL DEFAULT 1
                );
                CREATE TABLE IF NOT EXISTS rfq_sessions (
                    session_id TEXT PRIMARY KEY,
                    exercise_date TEXT NOT NULL,
                    session_type TEXT NOT NULL DEFAULT '',
                    exercise_sequence INTEGER NOT NULL DEFAULT 1,
                    source_workbook TEXT,
                    source_sheet_name TEXT,
                    commodity TEXT NOT NULL,
                    rfq_t TEXT,
                    session_json TEXT NOT NULL,
                    saved_at TEXT NOT NULL,
                    deleted_at TEXT
                );
                CREATE TABLE IF NOT EXISTS bbg_benchmarks (
                    session_id TEXT NOT NULL,
                    structure_key TEXT NOT NULL,
                    tenor TEXT NOT NULL,
                    band TEXT NOT NULL,
                    premium TEXT,
                    atm_strike TEXT,
                    lower_strike TEXT,
                    swap_ref TEXT,
                    valuation_at TEXT,
                    source TEXT,
                    bop_id TEXT,
                    benchmark_json TEXT NOT NULL,
                    PRIMARY KEY (session_id, structure_key),
                    FOREIGN KEY (session_id) REFERENCES rfq_sessions(session_id) ON DELETE CASCADE
                );
                CREATE TABLE IF NOT EXISTS cp_responses (
                    session_id TEXT NOT NULL,
                    cp_code TEXT NOT NULL,
                    rfq_a TEXT,
                    confidence TEXT,
                    raw_text TEXT,
                    approved_at TEXT,
                    approved_by TEXT,
                    response_json TEXT NOT NULL,
                    PRIMARY KEY (session_id, cp_code),
                    FOREIGN KEY (session_id) REFERENCES rfq_sessions(session_id) ON DELETE CASCADE,
                    FOREIGN KEY (cp_code) REFERENCES counterparties(code)
                );
                CREATE TABLE IF NOT EXISTS cp_quotes (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    session_id TEXT NOT NULL,
                    cp_code TEXT NOT NULL,
                    tenor TEXT NOT NULL,
                    band TEXT NOT NULL,
                    premium TEXT,
                    premium_initial TEXT,
                    premium_final TEXT,
                    atm_strike TEXT,
                    lower_strike TEXT,
                    swap_ref TEXT,
                    quote_type TEXT,
                    is_synthetic INTEGER NOT NULL DEFAULT 0,
                    quote_json TEXT NOT NULL,
                    UNIQUE (session_id, cp_code, tenor, band),
                    FOREIGN KEY (session_id, cp_code)
                        REFERENCES cp_responses(session_id, cp_code) ON DELETE CASCADE
                );
                CREATE TABLE IF NOT EXISTS fo_insight_ratings (
                    session_id TEXT NOT NULL,
                    cp_code TEXT NOT NULL,
                    score TEXT NOT NULL,
                    rationale TEXT,
                    rated_by TEXT,
                    rated_at TEXT NOT NULL,
                    PRIMARY KEY (session_id, cp_code),
                    FOREIGN KEY (session_id) REFERENCES rfq_sessions(session_id) ON DELETE CASCADE,
                    FOREIGN KEY (cp_code) REFERENCES counterparties(code)
                );
                CREATE TABLE IF NOT EXISTS audit_events (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    event_type TEXT NOT NULL,
                    entity_type TEXT NOT NULL,
                    entity_id TEXT NOT NULL,
                    payload_json TEXT NOT NULL,
                    created_at TEXT NOT NULL
                );
                CREATE INDEX IF NOT EXISTS idx_rfq_sessions_date
                    ON rfq_sessions(exercise_date, exercise_sequence);
                CREATE INDEX IF NOT EXISTS idx_cp_quotes_structure
                    ON cp_quotes(session_id, tenor, band);
                CREATE INDEX IF NOT EXISTS idx_audit_entity
                    ON audit_events(entity_type, entity_id, created_at);
                """
            )
            session_columns = {
                row["name"] for row in connection.execute("PRAGMA table_info(rfq_sessions)")
            }
            added_exercise_sequence = "exercise_sequence" not in session_columns
            if added_exercise_sequence:
                connection.execute(
                    "ALTER TABLE rfq_sessions ADD COLUMN exercise_sequence INTEGER NOT NULL DEFAULT 1"
                )
            if "source_workbook" not in session_columns:
                connection.execute("ALTER TABLE rfq_sessions ADD COLUMN source_workbook TEXT")
            if "source_sheet_name" not in session_columns:
                connection.execute("ALTER TABLE rfq_sessions ADD COLUMN source_sheet_name TEXT")
            benchmark_columns = {
                row["name"] for row in connection.execute("PRAGMA table_info(bbg_benchmarks)")
            }

            connection.execute("DROP INDEX IF EXISTS idx_rfq_sessions_date")
            connection.execute(
                "CREATE INDEX idx_rfq_sessions_date "
                "ON rfq_sessions(exercise_date, exercise_sequence)"
            )
            connection.execute(
                "CREATE UNIQUE INDEX IF NOT EXISTS idx_rfq_sessions_import_source "
                "ON rfq_sessions(source_workbook, source_sheet_name) "
                "WHERE source_workbook IS NOT NULL AND source_workbook <> '' "
                "AND source_sheet_name IS NOT NULL AND source_sheet_name <> ''"
            )

            # Give legacy records a stable order before applying the current
            # one-RFQ-per-date rule.
            if added_exercise_sequence:
                sequence_by_date: Dict[str, int] = {}
                legacy_rows = connection.execute(
                    "SELECT session_id, exercise_date FROM rfq_sessions "
                    "ORDER BY exercise_date, session_id"
                ).fetchall()
                for row in legacy_rows:
                    date_key = str(row["exercise_date"])
                    sequence_by_date[date_key] = sequence_by_date.get(date_key, 0) + 1
                    connection.execute(
                        "UPDATE rfq_sessions SET exercise_sequence=? WHERE session_id=?",
                        (sequence_by_date[date_key], row["session_id"]),
                    )

            # Schema v3 removes Dealer from the application model. Existing
            # databases may retain an inert legacy column, but no Dealer value
            # or JSON field is allowed to flow back into the active system.
            for row in connection.execute(
                "SELECT session_id, session_json FROM rfq_sessions"
            ).fetchall():
                try:
                    raw_session = json.loads(row["session_json"])
                except (TypeError, ValueError, json.JSONDecodeError):
                    continue
                clean_session = self._sanitize_session(raw_session)
                if clean_session != raw_session:
                    connection.execute(
                        "UPDATE rfq_sessions SET session_json=? WHERE session_id=?",
                        (self._json(clean_session), row["session_id"]),
                    )
            if "dealer_code" in benchmark_columns:
                connection.execute("UPDATE bbg_benchmarks SET dealer_code=NULL")

            # A dated workbook contains one RFQ worksheet per day. Archive any
            # historical active duplicates non-destructively, preferring the
            # canonical imported row with the most complete data.
            duplicate_dates = connection.execute(
                "SELECT exercise_date FROM rfq_sessions WHERE deleted_at IS NULL "
                "GROUP BY exercise_date HAVING COUNT(*) > 1"
            ).fetchall()
            for duplicate in duplicate_dates:
                date_str = str(duplicate["exercise_date"])
                canonical_id = f"{date_str.replace('-', '')[:8]}-01"
                candidates = connection.execute(
                    "SELECT s.session_id, s.source_sheet_name, s.saved_at, "
                    "COUNT(r.cp_code) approved_count "
                    "FROM rfq_sessions s LEFT JOIN cp_responses r ON r.session_id=s.session_id "
                    "WHERE s.exercise_date=? AND s.deleted_at IS NULL "
                    "GROUP BY s.session_id",
                    (date_str,),
                ).fetchall()
                winner = max(
                    candidates,
                    key=lambda row: (
                        row["session_id"] == canonical_id,
                        bool(row["source_sheet_name"]),
                        int(row["approved_count"] or 0),
                        str(row["saved_at"] or ""),
                    ),
                )
                archived_at = datetime.now().isoformat()
                for candidate in candidates:
                    if candidate["session_id"] == winner["session_id"]:
                        continue
                    connection.execute(
                        "UPDATE rfq_sessions SET deleted_at=? WHERE session_id=?",
                        (archived_at, candidate["session_id"]),
                    )
                    connection.execute(
                        "INSERT INTO audit_events(event_type,entity_type,entity_id,payload_json,created_at) "
                        "VALUES('duplicate_date_archived','rfq_session',?,?,?)",
                        (
                            candidate["session_id"],
                            self._json({"kept_session_id": winner["session_id"], "date": date_str}),
                            archived_at,
                        ),
                    )
            connection.execute("UPDATE rfq_sessions SET exercise_sequence=1")
            connection.execute(
                "CREATE UNIQUE INDEX IF NOT EXISTS idx_rfq_sessions_one_active_date "
                "ON rfq_sessions(exercise_date) WHERE deleted_at IS NULL"
            )
            connection.execute(
                "INSERT OR REPLACE INTO schema_metadata(key, value) VALUES('schema_version', ?)",
                (str(SCHEMA_VERSION),),
            )
            connection.executemany(
                """
                INSERT INTO counterparties(code, classification, active)
                VALUES(?, ?, 1)
                ON CONFLICT(code) DO UPDATE SET classification=excluded.classification
                """,
                [(cp, CP_CLASSIFICATION[cp]) for cp in CANONICAL_CPS],
            )

    @staticmethod
    def _json(value: Any) -> str:
        return json.dumps(value, ensure_ascii=False, separators=(",", ":"), default=str)

    @staticmethod
    def _text(value: Any) -> Optional[str]:
        if value is None:
            return None
        text = str(value).strip()
        return text or None

    @staticmethod
    def _sanitize_session(session: dict) -> dict:
        clean = dict(session or {})
        clean.pop("dealer_by_structure", None)
        clean.pop("session_type", None)
        clean.pop("legacy_session_type", None)
        clean["exercise_sequence"] = 1
        clean["bbg_benchmarks"] = {
            str(key): {k: v for k, v in benchmark.items() if k != "dealer"}
            if isinstance(benchmark, dict) else benchmark
            for key, benchmark in (clean.get("bbg_benchmarks", {}) or {}).items()
        }
        return clean

    def contains(self, session_id: str, *, include_deleted: bool = True) -> bool:
        query = "SELECT 1 FROM rfq_sessions WHERE session_id = ?"
        if not include_deleted:
            query += " AND deleted_at IS NULL"
        with self._connection() as connection:
            return connection.execute(query, (session_id,)).fetchone() is not None

    def find_active_session_id_by_date(self, date_str: str) -> Optional[str]:
        with self._connection() as connection:
            row = connection.execute(
                "SELECT session_id FROM rfq_sessions "
                "WHERE exercise_date=? AND deleted_at IS NULL LIMIT 1",
                (str(date_str),),
            ).fetchone()
        return str(row["session_id"]) if row else None

    def resolve_import_target(
        self,
        date_str: str,
        exercise_sequence: int,
        source_workbook: str,
        source_sheet_name: str,
    ) -> dict:
        """Resolve an Excel sheet to one row, including soft-deleted history."""
        canonical_id = f"{str(date_str).replace('-', '')[:8]}-01"
        workbook = str(source_workbook or "").strip()
        sheet = str(source_sheet_name or "").strip()
        with self._connection() as connection:
            row = connection.execute(
                "SELECT session_id, deleted_at FROM rfq_sessions "
                "WHERE exercise_date=? AND deleted_at IS NULL LIMIT 1",
                (date_str,),
            ).fetchone()
            if row is None and workbook and sheet:
                row = connection.execute(
                    "SELECT session_id, deleted_at FROM rfq_sessions "
                    "WHERE source_workbook=? AND source_sheet_name=? LIMIT 1",
                    (workbook, sheet),
                ).fetchone()
            if row is None:
                row = connection.execute(
                    "SELECT session_id, deleted_at FROM rfq_sessions WHERE session_id=?",
                    (canonical_id,),
                ).fetchone()
            if row is None:
                row = connection.execute(
                    "SELECT session_id, deleted_at FROM rfq_sessions "
                    "WHERE exercise_date=? "
                    "ORDER BY (deleted_at IS NULL) DESC, saved_at DESC, session_id LIMIT 1",
                    (date_str,),
                ).fetchone()
        if row is None:
            return {"session_id": canonical_id, "exists": False, "was_deleted": False}
        return {
            "session_id": row["session_id"],
            "exists": True,
            "was_deleted": bool(row["deleted_at"]),
        }

    def save(self, session: dict, approved_cps: dict, *, event_type: str = "session_saved") -> Path:
        session = self._sanitize_session(session)
        session_id = str(session["session_id"])
        date_str = str(session.get("date", ""))
        session["exercise_sequence"] = 1
        saved_at = datetime.now().isoformat()
        with self._connection() as connection:
            date_conflict = connection.execute(
                "SELECT session_id FROM rfq_sessions "
                "WHERE exercise_date=? AND deleted_at IS NULL AND session_id<>? LIMIT 1",
                (date_str, session_id),
            ).fetchone()
            if date_conflict:
                raise ValueError(
                    f"RFQ date {date_str} already exists as {date_conflict['session_id']}"
                )
            connection.execute(
                """
                INSERT INTO rfq_sessions(
                    session_id, exercise_date, session_type, exercise_sequence,
                    source_workbook, source_sheet_name, commodity, rfq_t,
                    session_json, saved_at, deleted_at
                ) VALUES(?, ?, '', ?, ?, ?, ?, ?, ?, ?, NULL)
                ON CONFLICT(session_id) DO UPDATE SET
                    exercise_date=excluded.exercise_date,
                    session_type='',
                    exercise_sequence=excluded.exercise_sequence,
                    source_workbook=excluded.source_workbook,
                    source_sheet_name=excluded.source_sheet_name,
                    commodity=excluded.commodity,
                    rfq_t=excluded.rfq_t,
                    session_json=excluded.session_json,
                    saved_at=excluded.saved_at,
                    deleted_at=NULL
                """,
                (
                    session_id,
                    date_str,
                    1,
                    self._text(session.get("source_workbook")),
                    self._text(session.get("source_sheet_name")),
                    str(session.get("commodity") or "Brent (CO1)"),
                    str(session.get("rfq_t") or ""),
                    self._json(session),
                    saved_at,
                ),
            )
            connection.execute("DELETE FROM bbg_benchmarks WHERE session_id = ?", (session_id,))
            connection.execute("DELETE FROM cp_responses WHERE session_id = ?", (session_id,))
            for structure_key, benchmark in (session.get("bbg_benchmarks", {}) or {}).items():
                if not isinstance(benchmark, dict):
                    continue
                tenor, _, band = str(structure_key).partition("|")
                connection.execute(
                    """
                    INSERT INTO bbg_benchmarks(
                        session_id, structure_key, tenor, band, premium, atm_strike,
                        lower_strike, swap_ref, valuation_at, source, bop_id,
                        benchmark_json
                    ) VALUES(?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                    """,
                    (
                        session_id, structure_key, benchmark.get("tenor") or tenor,
                        benchmark.get("band") or band, self._text(benchmark.get("premium")),
                        self._text(benchmark.get("atm_strike")),
                        self._text(benchmark.get("lower_strike")),
                        self._text(benchmark.get("swap_ref")),
                        self._text(benchmark.get("timestamp") or benchmark.get("valuation_at")),
                        self._text(benchmark.get("source")), self._text(benchmark.get("bop_id")),
                        self._json(benchmark),
                    ),
                )
            for cp_code, response in approved_cps.items():
                if not isinstance(response, dict):
                    continue
                connection.execute(
                    """
                    INSERT INTO cp_responses(
                        session_id, cp_code, rfq_a, confidence, raw_text,
                        approved_at, approved_by, response_json
                    ) VALUES(?, ?, ?, ?, ?, ?, ?, ?)
                    """,
                    (
                        session_id, cp_code, self._text(response.get("rfq_a")),
                        self._text(response.get("confidence")), self._text(response.get("raw_text")),
                        self._text(response.get("approved_at")), self._text(response.get("approved_by")),
                        self._json(response),
                    ),
                )
                for quote in response.get("quotes", []) or []:
                    if not isinstance(quote, dict):
                        continue
                    connection.execute(
                        """
                        INSERT INTO cp_quotes(
                            session_id, cp_code, tenor, band, premium,
                            premium_initial, premium_final, atm_strike, lower_strike,
                            swap_ref, quote_type, is_synthetic, quote_json
                        ) VALUES(?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                        """,
                        (
                            session_id, cp_code, str(quote.get("tenor", "")),
                            str(quote.get("band", "")), self._text(quote.get("premium")),
                            self._text(quote.get("premium_initial")), self._text(quote.get("premium_final")),
                            self._text(quote.get("atm_strike")), self._text(quote.get("lower_strike")),
                            self._text(quote.get("swap_ref")), self._text(quote.get("quote_type")),
                            1 if quote.get("is_synthetic") else 0, self._json(quote),
                        ),
                    )
            connection.execute(
                """
                INSERT INTO audit_events(event_type, entity_type, entity_id, payload_json, created_at)
                VALUES(?, 'rfq_session', ?, ?, ?)
                """,
                (event_type, session_id, self._json({"approved_count": len(approved_cps)}), saved_at),
            )
        return self.db_path

    def load(self, session_id: str) -> Optional[dict]:
        with self._connection() as connection:
            session_row = connection.execute(
                "SELECT session_json, exercise_sequence, source_workbook, source_sheet_name, saved_at "
                "FROM rfq_sessions "
                "WHERE session_id=? AND deleted_at IS NULL",
                (session_id,),
            ).fetchone()
            if session_row is None:
                return None
            response_rows = connection.execute(
                "SELECT cp_code, response_json FROM cp_responses WHERE session_id=? ORDER BY cp_code",
                (session_id,),
            ).fetchall()
        session = self._sanitize_session(json.loads(session_row["session_json"]))
        session["exercise_sequence"] = int(session_row["exercise_sequence"] or 1)
        session["source_workbook"] = session_row["source_workbook"] or ""
        session["source_sheet_name"] = session_row["source_sheet_name"] or ""
        return {
            "session": session,
            "approved_cps": {row["cp_code"]: json.loads(row["response_json"]) for row in response_rows},
            "saved_at": session_row["saved_at"],
        }

    def list(self) -> list[dict]:
        with self._connection() as connection:
            rows = connection.execute(
                """
                SELECT s.session_id, s.exercise_date, s.exercise_sequence, s.commodity,
                       s.source_workbook, s.source_sheet_name, s.rfq_t,
                       s.session_json, s.saved_at, COUNT(r.cp_code) approved_count
                FROM rfq_sessions s LEFT JOIN cp_responses r ON r.session_id=s.session_id
                WHERE s.deleted_at IS NULL GROUP BY s.session_id
                ORDER BY s.exercise_date DESC, s.exercise_sequence DESC, s.session_id DESC
                """
            ).fetchall()
        result = []
        for row in rows:
            session = json.loads(row["session_json"])
            result.append({
                "session_id": row["session_id"], "date": row["exercise_date"],
                "exercise_sequence": int(row["exercise_sequence"] or 1),
                "commodity": row["commodity"],
                "source_workbook": row["source_workbook"] or "",
                "source_sheet_name": row["source_sheet_name"] or "",
                "rfq_t": row["rfq_t"] or "", "tenor_count": len(session.get("tenors", [])),
                "approved_count": int(row["approved_count"]), "saved_at": row["saved_at"],
            })
        return result

    def list_month(self, month: str) -> Dict[str, dict]:
        normalised = month.replace("_", "-")
        if len(normalised) == 6 and normalised.isdigit():
            normalised = f"{normalised[:4]}-{normalised[4:]}"
        with self._connection() as connection:
            ids = [row["session_id"] for row in connection.execute(
                "SELECT session_id FROM rfq_sessions WHERE exercise_date LIKE ? "
                "AND deleted_at IS NULL ORDER BY exercise_date, exercise_sequence, session_id",
                (normalised + "%",),
            ).fetchall()]
        return {session_id: payload for session_id in ids if (payload := self.load(session_id))}

    def list_range(self, date_from: str, date_to: str) -> Dict[str, dict]:
        """Load active RFQs in an inclusive ISO date range."""
        with self._connection() as connection:
            ids = [
                row["session_id"]
                for row in connection.execute(
                    "SELECT session_id FROM rfq_sessions "
                    "WHERE exercise_date BETWEEN ? AND ? AND deleted_at IS NULL "
                    "ORDER BY exercise_date, exercise_sequence, session_id",
                    (str(date_from), str(date_to)),
                ).fetchall()
            ]
        return {
            session_id: payload
            for session_id in ids
            if (payload := self.load(session_id))
        }

    def delete(self, session_id: str) -> bool:
        deleted_at = datetime.now().isoformat()
        with self._connection() as connection:
            cursor = connection.execute(
                "UPDATE rfq_sessions SET deleted_at=? WHERE session_id=? AND deleted_at IS NULL",
                (deleted_at, session_id),
            )
            if cursor.rowcount:
                connection.execute(
                    "INSERT INTO audit_events(event_type,entity_type,entity_id,payload_json,created_at) VALUES('session_deleted','rfq_session',?,'{}',?)",
                    (session_id, deleted_at),
                )
            return bool(cursor.rowcount)

    def save_insight_scores(self, session_id: str, ratings: Dict[str, Any], *, rated_by: str = "") -> None:
        rated_at = datetime.now().isoformat()
        with self._connection() as connection:
            for cp_code, value in ratings.items():
                score = value.get("score") if isinstance(value, dict) else value
                rationale = value.get("rationale") if isinstance(value, dict) else None
                connection.execute(
                    """
                    INSERT INTO fo_insight_ratings(session_id,cp_code,score,rationale,rated_by,rated_at)
                    VALUES(?,?,?,?,?,?) ON CONFLICT(session_id,cp_code) DO UPDATE SET
                    score=excluded.score,rationale=excluded.rationale,rated_by=excluded.rated_by,rated_at=excluded.rated_at
                    """,
                    (session_id, cp_code, str(score), rationale, rated_by, rated_at),
                )

    def load_month_insight_scores(self, session_ids: Iterable[str]) -> Dict[str, float]:
        ids = list(session_ids)
        if not ids:
            return {}
        placeholders = ",".join("?" for _ in ids)
        with self._connection() as connection:
            rows = connection.execute(
                f"SELECT cp_code,AVG(CAST(score AS REAL)) avg_score FROM fo_insight_ratings WHERE session_id IN ({placeholders}) GROUP BY cp_code",
                ids,
            ).fetchall()
        return {row["cp_code"]: float(row["avg_score"]) for row in rows}
