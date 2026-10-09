"""Schema-10 storage for v2 immutable RFQ revisions and outright puts.

Legacy rows/snapshots/hashes are deliberately not backfilled or rewritten.
Their new read model is projected on demand by the domain adapter.
"""
from contextlib import closing
import sqlite3
from uuid import uuid4

from rfq_platform.domain.structures import DeliveryPeriod, requested_structure, canonical_json, decimal_text
from .schema import SCHEMA_VERSION, read_schema_version, require_supported_schema


TABLES = ("revision_contracts", "revision_delivery_periods", "revision_exact_structures",
          "revision_exact_quotes", "revision_exact_benchmarks")


def _decimal_check(field, *, positive=False, nonnegative=False):
    # Canonical numeric text, not REAL columns. Precise ordering/arithmetic is
    # validated with Decimal in the domain layer; SQLite must not round it.
    extra = f" AND substr({field},1,1) != '-'" if positive or nonnegative else ""
    if positive:
        extra += f" AND {field} != '0'"
    return (f"CHECK({field} IS NULL OR (typeof({field})='text' AND json_valid({field}) "
            f"AND {field} NOT GLOB '*[^0-9.-]*' AND json_type({field}) IN ('integer','real'){extra}))")


def _create_structure_table(db, name='revision_exact_structures'):
    db.execute(f'''CREATE TABLE {name} (
        revision_id TEXT NOT NULL, structure_id TEXT NOT NULL CHECK(length(structure_id)>0),
        period_id TEXT NOT NULL, economic_key TEXT NOT NULL CHECK(length(economic_key)=64),
        buy_put_strike TEXT NOT NULL {_decimal_check('buy_put_strike', positive=True)},
        sell_put_strike TEXT {_decimal_check('sell_put_strike', positive=True)},
        width TEXT {_decimal_check('width', positive=True)},
        payload_json TEXT NOT NULL CHECK(json_valid(payload_json)),
        CHECK((json_extract(payload_json,'$.product')='BRENT_APO_PUT' AND sell_put_strike IS NULL AND width IS NULL)
          OR (coalesce(json_extract(payload_json,'$.product'),'BRENT_APO_PUT_SPREAD')='BRENT_APO_PUT_SPREAD'
              AND sell_put_strike IS NOT NULL AND width IS NOT NULL)),
        PRIMARY KEY(revision_id,structure_id), UNIQUE(revision_id,economic_key),
        FOREIGN KEY(revision_id,period_id) REFERENCES revision_delivery_periods(revision_id,period_id))''')


def _freeze_table(db, table):
    db.execute(f"CREATE TRIGGER seal_{table} BEFORE INSERT ON {table} WHEN EXISTS(SELECT 1 FROM revision_seals WHERE revision_id=NEW.revision_id) BEGIN SELECT RAISE(ABORT,'Frozen revision evidence'); END")
    for action in ('UPDATE', 'DELETE'):
        db.execute(f"CREATE TRIGGER freeze_{table}_{action} BEFORE {action} ON {table} BEGIN SELECT RAISE(ABORT,'Frozen revision evidence'); END")


def _create_schema(db):
    db.execute('''CREATE TABLE revision_contracts (
        revision_id TEXT PRIMARY KEY NOT NULL REFERENCES rfq_revisions(revision_id),
        snapshot_version INTEGER NOT NULL CHECK(snapshot_version=2))''')
    db.execute('''CREATE TRIGGER exact_contract_version BEFORE INSERT ON revision_contracts
        WHEN coalesce((SELECT json_extract(snapshot_json,'$.snapshot_version') FROM rfq_revisions
        WHERE revision_id=NEW.revision_id),0) != NEW.snapshot_version
        BEGIN SELECT RAISE(ABORT,'Snapshot contract version mismatch'); END''')
    db.execute('''CREATE TABLE revision_delivery_periods (
        revision_id TEXT NOT NULL REFERENCES revision_contracts(revision_id),
        period_id TEXT NOT NULL CHECK(length(period_id)>0), label TEXT NOT NULL,
        months_json TEXT NOT NULL CHECK(json_valid(months_json) AND json_type(months_json)='array' AND json_array_length(months_json)>0),
        quantities_json TEXT CHECK(quantities_json IS NULL OR (json_valid(quantities_json) AND json_type(quantities_json)='array')),
        payload_json TEXT NOT NULL CHECK(json_valid(payload_json)),
        PRIMARY KEY(revision_id,period_id))''')
    _create_structure_table(db)
    for table, cp_fields, cp_key, cp_fk in (
        ("revision_exact_quotes", "cp_code TEXT NOT NULL,", "cp_code,",
         ",FOREIGN KEY(revision_id,cp_code) REFERENCES revision_responses(revision_id,cp_code)"),
        ("revision_exact_benchmarks", "", "", ""),
    ):
        db.execute(f'''CREATE TABLE {table} (
            revision_id TEXT NOT NULL, {cp_fields} structure_id TEXT NOT NULL,
            net_premium TEXT {_decimal_check('net_premium', nonnegative=True)},
            buy_leg_premium TEXT {_decimal_check('buy_leg_premium', nonnegative=True)},
            sell_leg_premium TEXT {_decimal_check('sell_leg_premium', nonnegative=True)},
            swap_ref TEXT {_decimal_check('swap_ref')},
            review_status TEXT NOT NULL CHECK(review_status IN ('unreviewed','needs_review','approved','rejected')),
            payload_json TEXT NOT NULL CHECK(json_valid(payload_json)),
            PRIMARY KEY(revision_id,{cp_key}structure_id),
            FOREIGN KEY(revision_id,structure_id) REFERENCES revision_exact_structures(revision_id,structure_id)
            {cp_fk})''')
    for table in TABLES:
        _freeze_table(db, table)


def migrate(repository):
    with repository._connection() as db:
        # Rebuild only the structure index. Existing immutable snapshot JSON,
        # hashes, child rows and seals are copied byte-for-byte, never re-derived.
        db.execute('PRAGMA foreign_keys=OFF')
        db.execute("BEGIN IMMEDIATE")
        version = read_schema_version(db)
        require_supported_schema(version)
        if version == SCHEMA_VERSION:
            return
        if version not in (8, 9):
            raise ValueError("Exact-structure migration requires schema 8 or 9")
        if db.execute("PRAGMA quick_check").fetchone()[0] != "ok" or db.execute("PRAGMA foreign_key_check").fetchone():
            raise ValueError("Database integrity failed before exact-structure migration")
        backup_dir = repository.db_path.parent / "migration-backups"
        backup_dir.mkdir(exist_ok=True)
        backup_path = backup_dir / f"schema-{version}-flexible-{uuid4().hex}.db"
        # A separate read connection includes committed WAL data without trying
        # to back up our own open write transaction (which would deadlock).
        with closing(sqlite3.connect(repository.db_path.resolve().as_uri() + "?mode=ro", uri=True)) as source:
            with closing(sqlite3.connect(backup_path)) as backup:
                source.backup(backup)
                if backup.execute("PRAGMA quick_check").fetchone()[0] != "ok" or read_schema_version(backup) != version:
                    raise ValueError("Pre-migration backup validation failed")
        if version == 8:
            _create_schema(db)
        else:
            _create_structure_table(db, 'revision_exact_structures_v10')
            db.execute('INSERT INTO revision_exact_structures_v10 SELECT * FROM revision_exact_structures')
            db.execute('DROP TABLE revision_exact_structures')
            db.execute('ALTER TABLE revision_exact_structures_v10 RENAME TO revision_exact_structures')
            _freeze_table(db, 'revision_exact_structures')
        if db.execute("PRAGMA quick_check").fetchone()[0] != 'ok' or db.execute("PRAGMA foreign_key_check").fetchone():
            raise ValueError("Exact-structure migration foreign-key check failed")
        db.execute("UPDATE schema_metadata SET value=? WHERE key='schema_version'", (str(SCHEMA_VERSION),))


def insert_evidence(db, revision_id, payload):
    """Called inside the existing revision transaction, before sealing."""
    session = payload["session"]
    db.execute("INSERT INTO revision_contracts VALUES(?,2)", (revision_id,))
    periods = {}
    for row in session["delivery_periods"]:
        period = DeliveryPeriod.from_dict(row)
        periods[period.period_id] = period
        quantities = row["monthly_quantities_bbl"]
        db.execute("INSERT INTO revision_delivery_periods VALUES(?,?,?,?,?,?)", (
            revision_id, period.period_id, period.label, canonical_json(row["delivery_months"]),
            canonical_json(quantities) if quantities is not None else None, canonical_json(row)))
    for row in session["requested_structures"]:
        structure = requested_structure(row)
        db.execute("INSERT INTO revision_exact_structures VALUES(?,?,?,?,?,?,?,?)", (
            revision_id, structure.structure_id, structure.period_id,
            structure.economic_key(periods[structure.period_id]), row["buy_put_strike"],
            row["sell_put_strike"], decimal_text(structure.width), canonical_json(row)))
    for cp, response in payload["approved_cps"].items():
        db.execute("INSERT INTO revision_responses VALUES(?,?,?,?)", (
            revision_id, cp, response.get("received_at"), canonical_json(response)))
        for quote in response["quotes"]:
            db.execute("INSERT INTO revision_exact_quotes VALUES(?,?,?,?,?,?,?,?,?)", (
                revision_id, cp, quote["structure_id"], quote["net_premium"], quote["buy_leg_premium"],
                quote["sell_leg_premium"], quote["swap_ref"], quote["review_status"], canonical_json(quote)))
    for quote in session["benchmarks"]:
        db.execute("INSERT INTO revision_exact_benchmarks VALUES(?,?,?,?,?,?,?,?)", (
            revision_id, quote["structure_id"], quote["net_premium"], quote["buy_leg_premium"],
            quote["sell_leg_premium"], quote["swap_ref"], quote["review_status"], canonical_json(quote)))
