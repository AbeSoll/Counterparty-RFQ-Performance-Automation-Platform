"""SQLite persistence for RFQ sessions, quotes, benchmarks, and audit events."""

from __future__ import annotations

import json
import sqlite3
from contextlib import contextmanager
from datetime import datetime
from pathlib import Path
from typing import Any, Dict, Iterable, Optional

from business_rules import CANONICAL_CPS, CP_CLASSIFICATION


SCHEMA_VERSION = 1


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
                    session_type TEXT NOT NULL,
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
                    ON rfq_sessions(exercise_date, session_type);
                CREATE INDEX IF NOT EXISTS idx_cp_quotes_structure
                    ON cp_quotes(session_id, tenor, band);
                CREATE INDEX IF NOT EXISTS idx_audit_entity
                    ON audit_events(entity_type, entity_id, created_at);
                """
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

    def contains(self, session_id: str, *, include_deleted: bool = True) -> bool:
        query = "SELECT 1 FROM rfq_sessions WHERE session_id = ?"
        if not include_deleted:
            query += " AND deleted_at IS NULL"
        with self._connection() as connection:
            return connection.execute(query, (session_id,)).fetchone() is not None

    def save(self, session: dict, approved_cps: dict, *, event_type: str = "session_saved") -> Path:
        session_id = str(session["session_id"])
        saved_at = datetime.now().isoformat()
        with self._connection() as connection:
            connection.execute(
                """
                INSERT INTO rfq_sessions(
                    session_id, exercise_date, session_type, commodity, rfq_t,
                    session_json, saved_at, deleted_at
                ) VALUES(?, ?, ?, ?, ?, ?, ?, NULL)
                ON CONFLICT(session_id) DO UPDATE SET
                    exercise_date=excluded.exercise_date,
                    session_type=excluded.session_type,
                    commodity=excluded.commodity,
                    rfq_t=excluded.rfq_t,
                    session_json=excluded.session_json,
                    saved_at=excluded.saved_at,
                    deleted_at=NULL
                """,
                (
                    session_id,
                    str(session.get("date", "")),
                    str(session.get("session_type") or "AM"),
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
                        lower_strike, swap_ref, valuation_at, source, bop_id, benchmark_json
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
                "SELECT session_json, saved_at FROM rfq_sessions WHERE session_id=? AND deleted_at IS NULL",
                (session_id,),
            ).fetchone()
            if session_row is None:
                return None
            response_rows = connection.execute(
                "SELECT cp_code, response_json FROM cp_responses WHERE session_id=? ORDER BY cp_code",
                (session_id,),
            ).fetchall()
        return {
            "session": json.loads(session_row["session_json"]),
            "approved_cps": {row["cp_code"]: json.loads(row["response_json"]) for row in response_rows},
            "saved_at": session_row["saved_at"],
        }

    def list(self) -> list[dict]:
        with self._connection() as connection:
            rows = connection.execute(
                """
                SELECT s.session_id, s.exercise_date, s.session_type, s.commodity,
                       s.rfq_t, s.session_json, s.saved_at, COUNT(r.cp_code) approved_count
                FROM rfq_sessions s LEFT JOIN cp_responses r ON r.session_id=s.session_id
                WHERE s.deleted_at IS NULL GROUP BY s.session_id
                ORDER BY s.exercise_date DESC, s.session_type DESC, s.session_id DESC
                """
            ).fetchall()
        result = []
        for row in rows:
            session = json.loads(row["session_json"])
            result.append({
                "session_id": row["session_id"], "date": row["exercise_date"],
                "session_type": row["session_type"], "commodity": row["commodity"],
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
                "SELECT session_id FROM rfq_sessions WHERE exercise_date LIKE ? AND deleted_at IS NULL ORDER BY exercise_date, session_type, session_id",
                (normalised + "%",),
            ).fetchall()]
        return {session_id: payload for session_id in ids if (payload := self.load(session_id))}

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
