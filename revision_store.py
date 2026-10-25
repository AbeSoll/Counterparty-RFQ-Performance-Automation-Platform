"""Immutable RFQ snapshots, additive migrations and versioned compatibility reads."""
from copy import deepcopy
from contextvars import ContextVar
from datetime import datetime, timezone
from decimal import Decimal
import json
import sqlite3
import uuid

from rfq_platform.domain.rules import CANONICAL_CPS, CALCULATION_VERSION
from workbook_import.fingerprint import content_hash, canonicalize, FINGERPRINT_VERSION
from workbook_import.models import ImportFailure
from workbook_import.review import legacy_snapshot
from counterparty_store import migrate as migrate_counterparties, directory, frozen_directory
from rfq_platform.domain.structure_snapshot import (
    CONTENT_VERSION, flexible_content_hash, flexible_payload, snapshot_version, structure_read_model,
)
from rfq_platform.infrastructure.schema import SCHEMA_VERSION, read_schema_version, require_supported_schema
from rfq_platform.infrastructure.structure_storage import migrate as migrate_structures, insert_evidence
from rfq_platform.domain.time import session_activity_dates

mutation_expected = ContextVar('rfq_mutation_expected', default=None)


def utcnow():
    return datetime.now(timezone.utc).isoformat()


def encode(value):
    return json.dumps(value, ensure_ascii=False, sort_keys=True, separators=(',', ':'), allow_nan=False, default=str)


def business_payload(session, responses, ratings):
    if session.get('structure_schema_version') == 2:
        return flexible_payload(session, responses, ratings)['business']
    insights = [{"cp": cp, "score": r['score'], "rationale": r.get('rationale') or '',
                 "source_kind": r.get('source_type') or 'manual', "source_session_id": r.get('source_session_id'),
                 "source_revision_id": r.get('source_revision_id')} for cp, r in ratings.items()]
    return legacy_snapshot(session, responses, insights)


def imported_payload(snapshot, session_id, sequence, source, sheet):
    """Compatibility is frozen alongside business data; no writes to legacy pricing tables."""
    session = {'session_id': session_id, 'date': snapshot['date'], 'exercise_sequence': sequence,
               'commodity': snapshot['context']['commodity'], 'rfq_t': snapshot['sent_at']['value'],
               'tenor_band_pairs': snapshot['structures'], 'tenors': list(dict.fromkeys(s['tenor'] for s in snapshot['structures'])),
               'bands': list(dict.fromkeys(s['band'] for s in snapshot['structures'])),
               'source_workbook': source, 'source_sheet_name': sheet,
               'bbg_benchmarks': {b['tenor']+'|'+b['band']: {**b, 'timestamp': b['valuation_at']} for b in snapshot['benchmarks']}}
    responses = {r['cp']: {'cp_name': r['cp'], 'rfq_a': r['arrival_at']['value'], 'quotes': r['quotes']} for r in snapshot['responses']}
    ratings = {r['cp']: {'session_id': session_id, 'cp_code': r['cp'], 'score': r['score'], 'rationale': r['rationale'],
                        'source_type': r['source_kind'], 'source_session_id': r.get('source_session_id'),
                        'source_revision_id': r.get('source_revision_id'), 'rated_by': '', 'rated_at': utcnow(), 'inherited_at': None} for r in snapshot['insights']}
    return {'session': session, 'approved_cps': responses, 'insight_ratings': ratings, 'business': snapshot}


def _check_snapshot(payload, allow_flexible):
    version = snapshot_version(payload)
    if version == 2 and not allow_flexible:
        raise ValueError('Explicit-structure RFQs are not enabled in this workflow yet; use a compatible application before editing or analysing them')
    return version


def revision_payload(db, row, *, allow_flexible=False):
    if not row or not row['active_revision_id']: return None
    revision = db.execute('SELECT * FROM rfq_revisions WHERE revision_id=? AND session_id=?', (row['active_revision_id'], row['session_id'])).fetchone()
    result = json.loads(revision['snapshot_json'])
    _check_snapshot(result, allow_flexible)
    result['session']['counterparty_snapshot'] = frozen_directory(db, result['session'])
    result.update(saved_at=revision['created_at'], active_revision_id=revision['revision_id'], row_version=row['row_version'])
    return result


class RevisionRepositoryMixin:
    def _initialise(self):
        with self._connection() as db:
            version = read_schema_version(db)
        require_supported_schema(version)
        if version == SCHEMA_VERSION:
            return
        if version < 7:
            self._initialise_revisions()
        if version < 8:
            migrate_counterparties(self)
        migrate_structures(self)

    def _initialise_revisions(self):
        with self._connection() as db:
            exists = db.execute("SELECT 1 FROM sqlite_master WHERE name='schema_metadata'").fetchone()
            version_row = db.execute("SELECT value FROM schema_metadata WHERE key='schema_version'").fetchone() if exists else None
            version = int(version_row[0]) if version_row else 0
            if version > 7: raise ValueError('Database schema is newer than this application; refusing to modify it.')
            if version == 7: return
            # Snapshot SQLite through its backup API; includes committed WAL contents.
            if db.execute("SELECT 1 FROM sqlite_master WHERE name='rfq_sessions'").fetchone():
                backup_dir = self.db_path.parent / 'migration-backups'; backup_dir.mkdir(exist_ok=True)
                destination = sqlite3.connect(backup_dir / ('schema-'+str(version)+'-'+uuid.uuid4().hex+'.db'))
                try: db.backup(destination)
                finally: destination.close()
        if version < 6:
            super()._initialise()
        with self._connection() as db:
            db.execute('BEGIN IMMEDIATE')
            if db.execute("SELECT value FROM schema_metadata WHERE key='schema_version'").fetchone()[0] == '7': return
            if db.execute('SELECT 1 FROM rfq_sessions GROUP BY exercise_date,exercise_sequence HAVING count(*)>1').fetchone():
                raise ValueError('Duplicate RFQ date/sequence keys require repair before revision migration.')
            if db.execute('PRAGMA foreign_key_check').fetchone(): raise ValueError('Orphan legacy rows prevent revision migration.')
            rows = db.execute('SELECT * FROM rfq_sessions ORDER BY exercise_date,exercise_sequence').fetchall()
            payloads = []
            for row in rows:
                session = self._sanitize_session(json.loads(row['session_json']))
                session.update(exercise_sequence=row['exercise_sequence'], source_workbook=row['source_workbook'] or '', source_sheet_name=row['source_sheet_name'] or '')
                responses = {r['cp_code']: json.loads(r['response_json']) for r in db.execute('SELECT * FROM cp_responses WHERE session_id=? ORDER BY cp_code', (row['session_id'],))}
                ratings = {r['cp_code']: dict(r) for r in db.execute('SELECT * FROM fo_insight_ratings WHERE session_id=?', (row['session_id'],))}
                for cp, response in responses.items():
                    normalized = [json.loads(q[0]) for q in db.execute('SELECT quote_json FROM cp_quotes WHERE session_id=? AND cp_code=? ORDER BY tenor,band', (row['session_id'], cp))]
                    if sorted(map(encode, normalized)) != sorted(map(encode, response.get('quotes', []))):
                        raise ValueError('Divergent legacy quote representations: '+row['session_id']+'/'+cp)
                payload = {'session': session, 'approved_cps': responses, 'insight_ratings': ratings, 'business': business_payload(session, responses, ratings)}
                content_hash(payload['business'])
                payloads.append((row, payload))
            self._create_revision_schema(db)
            for row, payload in payloads:
                self._append_revision(db, row['session_id'], payload, origin='baseline', reason='Schema 6 baseline; original times/source are legacy-unverified', activate=not row['deleted_at'])
            if db.execute('PRAGMA foreign_key_check').fetchone(): raise ValueError('Revision migration foreign-key check failed.')
            db.execute("UPDATE schema_metadata SET value='7' WHERE key='schema_version'")

    def _create_revision_schema(self, db):
        db.execute('ALTER TABLE rfq_sessions ADD COLUMN active_revision_id TEXT')
        db.execute('ALTER TABLE rfq_sessions ADD COLUMN row_version INTEGER NOT NULL DEFAULT 0 CHECK(row_version>=0)')
        db.execute('DROP INDEX IF EXISTS idx_rfq_sessions_import_source')
        db.execute('CREATE UNIQUE INDEX rfq_date_sequence ON rfq_sessions(exercise_date,exercise_sequence)')
        db.execute('''CREATE TABLE rfq_revisions(revision_id TEXT PRIMARY KEY,session_id TEXT NOT NULL REFERENCES rfq_sessions(session_id),
            revision_number INTEGER NOT NULL CHECK(revision_number>0),predecessor_id TEXT,content_hash TEXT NOT NULL,fingerprint_version TEXT NOT NULL,
            snapshot_json TEXT NOT NULL CHECK(json_valid(snapshot_json)),origin TEXT NOT NULL CHECK(origin IN ('baseline','manual','import')),
            source_id TEXT,candidate_id TEXT,batch_id TEXT,actor_kind TEXT NOT NULL DEFAULT 'local_operator',actor_id TEXT,
            created_at TEXT NOT NULL,reason TEXT NOT NULL,UNIQUE(session_id,revision_number),UNIQUE(session_id,revision_id),
            FOREIGN KEY(session_id,predecessor_id) REFERENCES rfq_revisions(session_id,revision_id))''')
        db.execute('''CREATE TABLE revision_structures(revision_id TEXT NOT NULL REFERENCES rfq_revisions,structure_key TEXT NOT NULL,
            tenor TEXT NOT NULL,band TEXT NOT NULL,payload_json TEXT NOT NULL CHECK(json_valid(payload_json)),PRIMARY KEY(revision_id,structure_key))''')
        db.execute('''CREATE TABLE revision_responses(revision_id TEXT NOT NULL REFERENCES rfq_revisions,cp_code TEXT NOT NULL REFERENCES counterparties,
            arrival_at TEXT,provenance_json TEXT NOT NULL,PRIMARY KEY(revision_id,cp_code))''')
        db.execute('''CREATE TABLE revision_quotes(revision_id TEXT NOT NULL,cp_code TEXT NOT NULL,structure_key TEXT NOT NULL,
            premium TEXT,premium_initial TEXT,premium_final TEXT,atm_strike TEXT,lower_strike TEXT,swap_ref TEXT,quote_type TEXT,
            is_synthetic INTEGER NOT NULL CHECK(is_synthetic IN (0,1)),provenance_json TEXT NOT NULL,
            PRIMARY KEY(revision_id,cp_code,structure_key),FOREIGN KEY(revision_id,cp_code) REFERENCES revision_responses,
            FOREIGN KEY(revision_id,structure_key) REFERENCES revision_structures)''')
        db.execute('''CREATE TABLE revision_benchmarks(revision_id TEXT NOT NULL,structure_key TEXT NOT NULL,premium TEXT,atm_strike TEXT,
            lower_strike TEXT,swap_ref TEXT,valuation_at TEXT,bop_id TEXT,provenance_json TEXT NOT NULL,
            PRIMARY KEY(revision_id,structure_key),FOREIGN KEY(revision_id,structure_key) REFERENCES revision_structures)''')
        db.execute('''CREATE TABLE revision_insights(revision_id TEXT NOT NULL REFERENCES rfq_revisions,cp_code TEXT NOT NULL REFERENCES counterparties,
            score TEXT NOT NULL,rationale TEXT,source_kind TEXT,source_session_id TEXT,source_revision_id TEXT REFERENCES rfq_revisions,
            provenance_json TEXT NOT NULL,PRIMARY KEY(revision_id,cp_code))''')
        db.execute('''CREATE TABLE report_manifests(report_id TEXT PRIMARY KEY,revision_selection_json TEXT NOT NULL,
            policy_version TEXT NOT NULL,calculation_version TEXT NOT NULL,scope_json TEXT NOT NULL,result_snapshot_json TEXT NOT NULL,
            created_at TEXT NOT NULL,output_status TEXT NOT NULL DEFAULT 'not_requested',output_path TEXT,output_hash TEXT)''')
        db.execute('''CREATE TABLE import_batches(batch_id TEXT PRIMARY KEY,preview_id TEXT NOT NULL UNIQUE REFERENCES import_previews,
            source_id TEXT NOT NULL REFERENCES workbook_sources,idempotency_key TEXT NOT NULL UNIQUE,request_hash TEXT NOT NULL,
            state TEXT NOT NULL CHECK(state IN ('committed','rolled_back')),result_json TEXT NOT NULL CHECK(json_valid(result_json)),committed_at TEXT NOT NULL)''')
        db.execute('''CREATE TABLE import_batch_items(batch_id TEXT NOT NULL REFERENCES import_batches,candidate_id TEXT NOT NULL,
            action TEXT NOT NULL CHECK(action IN ('create','revision','no_change','skip')),session_id TEXT REFERENCES rfq_sessions,
            prior_revision_id TEXT REFERENCES rfq_revisions,new_revision_id TEXT REFERENCES rfq_revisions,before_row_version INTEGER,
            after_row_version INTEGER,reason TEXT,PRIMARY KEY(batch_id,candidate_id))''')
        db.execute('CREATE TABLE revision_seals(revision_id TEXT PRIMARY KEY REFERENCES rfq_revisions)')
        for table in ('revision_structures','revision_responses','revision_quotes','revision_benchmarks','revision_insights'):
            db.execute(f"CREATE TRIGGER seal_{table} BEFORE INSERT ON {table} WHEN EXISTS(SELECT 1 FROM revision_seals WHERE revision_id=NEW.revision_id) BEGIN SELECT RAISE(ABORT,'Frozen revision evidence'); END")
        for table in ('rfq_revisions','revision_structures','revision_responses','revision_quotes','revision_benchmarks','revision_insights','revision_seals'):
            for action in ('UPDATE','DELETE'):
                db.execute(f"CREATE TRIGGER freeze_{table}_{action} BEFORE {action} ON {table} BEGIN SELECT RAISE(ABORT,'Frozen revision evidence'); END")
        for table in ('bbg_benchmarks','cp_responses','cp_quotes','fo_insight_ratings'):
            for action in ('INSERT','UPDATE','DELETE'):
                db.execute(f"CREATE TRIGGER legacy_{table}_{action} BEFORE {action} ON {table} BEGIN SELECT RAISE(ABORT,'Legacy pricing evidence is read only'); END")
        db.execute("CREATE TRIGGER legacy_session_evidence BEFORE UPDATE OF session_json,rfq_t,commodity,source_workbook,source_sheet_name ON rfq_sessions BEGIN SELECT RAISE(ABORT,'Legacy session evidence is read only'); END")
        db.execute("CREATE TRIGGER frozen_session_identity BEFORE UPDATE OF session_id,exercise_date,exercise_sequence ON rfq_sessions BEGIN SELECT RAISE(ABORT,'RFQ identity is immutable'); END")
        db.execute("CREATE TRIGGER retain_session BEFORE DELETE ON rfq_sessions BEGIN SELECT RAISE(ABORT,'Tombstone RFQs; retain history'); END")
        db.execute("CREATE TRIGGER valid_active_revision BEFORE UPDATE OF active_revision_id ON rfq_sessions WHEN NEW.active_revision_id IS NOT NULL AND NOT EXISTS(SELECT 1 FROM rfq_revisions WHERE session_id=NEW.session_id AND revision_id=NEW.active_revision_id) BEGIN SELECT RAISE(ABORT,'Revision belongs to another RFQ'); END")

    def _append_revision(self, db, session_id, payload, *, origin='manual', reason='Manual RFQ edit', source_id=None, candidate_id=None, batch_id=None, activate=True):
        version = _check_snapshot(payload, self.enable_flexible_structures)
        if version == 2:
            payload = flexible_payload(payload['session'], payload['approved_cps'], payload['insight_ratings'])
        row = db.execute('SELECT * FROM rfq_sessions WHERE session_id=?', (session_id,)).fetchone()
        old = revision_payload(db, row, allow_flexible=self.enable_flexible_structures)
        if old and snapshot_version(old) != version:
            raise ValueError('RFQ contract version cannot be changed in place; retain historical sessions')
        if old and all(old.get(k) == payload.get(k) for k in ('session','approved_cps','insight_ratings','business')):
            return row['active_revision_id']
        rid, stamp = uuid.uuid4().hex, utcnow()
        number = db.execute('SELECT coalesce(max(revision_number),0)+1 FROM rfq_revisions WHERE session_id=?', (session_id,)).fetchone()[0]
        business = payload['business'] if version == 2 else canonicalize(payload['business'])
        db.execute('INSERT INTO rfq_revisions(revision_id,session_id,revision_number,predecessor_id,content_hash,fingerprint_version,snapshot_json,origin,source_id,candidate_id,batch_id,created_at,reason) VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?)',
                   (rid, session_id, number, row['active_revision_id'],
                    flexible_content_hash(payload) if version == 2 else content_hash(business),
                    CONTENT_VERSION if version == 2 else FINGERPRINT_VERSION,
                    encode(payload), origin, source_id, candidate_id, batch_id, stamp, reason))
        if version == 2:
            insert_evidence(db, rid, payload)
            insights = [{'cp': cp, **rating} for cp, rating in payload['insight_ratings'].items()]
            for rating in insights:
                rating['source_kind'] = rating.get('source_type') or 'manual'
        else:
            self._insert_legacy_revision_evidence(db, rid, business)
            insights = business['insights']
        for r in insights:
            db.execute('INSERT INTO revision_insights VALUES(?,?,?,?,?,?,?,?)', (rid,r['cp'],r['score'],r.get('rationale'),r.get('source_kind'),r.get('source_session_id'),r.get('source_revision_id'),encode(r)))
        db.execute('INSERT INTO revision_seals VALUES(?)',(rid,))
        db.execute('UPDATE rfq_sessions SET active_revision_id=?,row_version=row_version+1,saved_at=? WHERE session_id=? AND row_version=?', (rid if activate else None, stamp, session_id,row['row_version']))
        db.execute("INSERT INTO audit_events(event_type,entity_type,entity_id,payload_json,created_at) VALUES('revision_created','rfq_session',?,?,?)", (session_id,encode({'revision_id':rid,'origin':origin,'reason':reason}),stamp))
        return rid

    def _insert_legacy_revision_evidence(self, db, rid, business):
        # Include stored quote/benchmark structures even if historical requested coverage differed.
        structures = {s['tenor']+'|'+s['band']: s for s in business['structures']}
        for s in business['benchmarks'] + [q for r in business['responses'] for q in r['quotes']]: structures.setdefault(s['tenor']+'|'+s['band'], {'tenor': s['tenor'], 'band': s['band'], 'legacy_extra': True})
        for key, s in structures.items(): db.execute('INSERT INTO revision_structures VALUES(?,?,?,?,?)', (rid, key, s['tenor'], s['band'], encode(s)))
        for response in business['responses']:
            cp = response['cp']
            db.execute('INSERT INTO revision_responses VALUES(?,?,?,?)', (rid, cp, response['arrival_at']['value'], encode(response)))
            for q in response['quotes']:
                db.execute('INSERT INTO revision_quotes VALUES(?,?,?,?,?,?,?,?,?,?,?,?)', (rid, cp, q['tenor']+'|'+q['band'], *(q.get(k) for k in ('premium','premium_initial','premium_final','atm_strike','lower_strike','swap_ref','quote_type')), int(q.get('is_synthetic',False)), encode(q)))
        for b in business['benchmarks']:
            db.execute('INSERT INTO revision_benchmarks VALUES(?,?,?,?,?,?,?,?,?)', (rid,b['tenor']+'|'+b['band'],*(b.get(k) for k in ('premium','atm_strike','lower_strike','swap_ref','valuation_at','bop_id')),encode(b)))

    def _new_identity(self, db, session):
        db.execute("INSERT INTO rfq_sessions(session_id,exercise_date,exercise_sequence,commodity,session_json,saved_at) VALUES(?,?,?,?,'{}',?)",
                   (session['session_id'], session['date'], session['exercise_sequence'], session.get('commodity') or 'Brent (CO1)', utcnow()))

    def _check_expected(self, row, expected):
        expected = expected if expected is not None else mutation_expected.get()
        if row and row['deleted_at']: raise ImportFailure('RFQ_DELETED','This RFQ was deleted; create a new exercise.',409)
        if expected is not None and not row and expected.get('expected_revision_id') is None and expected.get('expected_row_version') == 0: return
        if expected is not None and (not row or expected.get('expected_revision_id') != row['active_revision_id'] or type(expected.get('expected_row_version')) is not int or expected['expected_row_version'] != row['row_version']):
            raise ImportFailure('RFQ_CONFLICT','This RFQ changed. Reload it before saving.',409)

    def save(self, session, approved_cps, *, event_type='session_saved', inherit_insights=False, expected=None):
        version = session.get('structure_schema_version', 1)
        _check_snapshot({'snapshot_version': version}, self.enable_flexible_structures)
        if version == 2:
            # Validate the supplied sequence/terms before legacy sanitization
            # could coerce a bad value to a plausible default.
            flexible_payload(session, approved_cps, {})
        session = self._sanitize_session(session)
        with self._connection() as db:
            db.execute('BEGIN IMMEDIATE')
            row = db.execute('SELECT * FROM rfq_sessions WHERE session_id=?',(session['session_id'],)).fetchone()
            self._check_expected(row, expected)
            if row and (row['exercise_date'] != session['date'] or row['exercise_sequence'] != session['exercise_sequence']): raise ValueError('RFQ date and sequence are immutable')
            old = revision_payload(db,row, allow_flexible=self.enable_flexible_structures)
            # Directory changes never rewrite the category/panel of an existing RFQ.
            supplied_snapshot = session.get('counterparty_snapshot')
            session['counterparty_snapshot'] = (frozen_directory(db, old['session']) if old
                else supplied_snapshot if isinstance(supplied_snapshot, dict) else directory(db, session['date'], active_only=True))
            permitted = set(session['counterparty_snapshot']) | set((old or {}).get('approved_cps', {}))
            if set(approved_cps) - permitted:
                raise ValueError('Counterparty is not in this RFQ panel; add it to the directory before creating a new RFQ')
            if not row: self._new_identity(db,session)
            ratings = old['insight_ratings'] if old else self._inherit_ratings(db,session) if inherit_insights else {}
            payload = (flexible_payload(session, approved_cps, ratings) if version == 2 else
                       {'session':session,'approved_cps':deepcopy(approved_cps),'insight_ratings':ratings,'business':business_payload(session,approved_cps,ratings)})
            self._append_revision(db,session['session_id'],payload,reason=event_type)
            if not old and ratings:
                db.execute("INSERT INTO audit_events(event_type,entity_type,entity_id,payload_json,created_at) VALUES('insight_scores_inherited','rfq_session',?,?,?)",(session['session_id'],encode({'ratings':ratings}),utcnow()))
            db.execute('INSERT INTO audit_events(event_type,entity_type,entity_id,payload_json,created_at) VALUES(?,?,?,?,?)',(event_type,'rfq_session',session['session_id'],encode({'approved_count':len(approved_cps)}),utcnow()))
        return self.db_path

    def record_report(self, selection, scope, result):
        rid=uuid.uuid4().hex
        # Selection maps one RFQ to one revision; duplicate RFQs cannot enter a manifest.
        with self._connection() as db:
            db.execute('BEGIN IMMEDIATE')
            for sid,revision in selection.items():
                if not db.execute('SELECT 1 FROM rfq_revisions WHERE revision_id=? AND session_id=?',(revision,sid)).fetchone(): raise ValueError('Invalid report revision selection')
            values = (encode(selection), str(result.get('ranking_policy_version') or 'current-policy'),
                      str(result.get('calculation_version') or CALCULATION_VERSION), encode(scope), encode(result))
            db.execute('INSERT INTO report_manifests(report_id,revision_selection_json,policy_version,calculation_version,scope_json,result_snapshot_json,created_at) VALUES(?,?,?,?,?,?,?)',
                       (rid,*values,utcnow()))
        return rid

    def load(self, session_id):
        with self._connection() as db:
            db.execute('BEGIN')
            row = db.execute('SELECT * FROM rfq_sessions WHERE session_id=? AND deleted_at IS NULL',(session_id,)).fetchone()
            return revision_payload(db,row, allow_flexible=self.enable_flexible_structures)

    def load_report_snapshot(self, report_id):
        """Read a displayed report and its exact input revisions in one transaction."""
        with self._connection() as db:
            db.execute('BEGIN')
            row = db.execute('SELECT * FROM report_manifests WHERE report_id=?', (report_id,)).fetchone()
            if row is None:
                return None
            selection = json.loads(row['revision_selection_json'])
            payloads = {}
            for sid, revision in selection.items():
                saved = db.execute('SELECT snapshot_json FROM rfq_revisions WHERE session_id=? AND revision_id=?',
                                   (sid, revision)).fetchone()
                if saved is None:
                    raise ValueError('A report input revision is unavailable; refresh the summary')
                payload = json.loads(saved['snapshot_json'])
                _check_snapshot(payload, self.enable_flexible_structures)
                payload['session']['counterparty_snapshot'] = frozen_directory(db, payload['session'])
                payloads[sid] = payload
            return {'report_id': row['report_id'], 'revision_selection': selection,
                    'scope': json.loads(row['scope_json']),
                    'metrics': json.loads(row['result_snapshot_json']), 'sessions': payloads}

    def load_structure_snapshot(self, session_id, revision_id=None):
        """Explicit versioned read API; the existing legacy load shape is unchanged."""
        with self._connection() as db:
            db.execute('BEGIN')
            if revision_id is None:
                row = db.execute('SELECT active_revision_id FROM rfq_sessions WHERE session_id=? AND deleted_at IS NULL', (session_id,)).fetchone()
                revision_id = row[0] if row else None
            row = db.execute('SELECT * FROM rfq_revisions WHERE session_id=? AND revision_id=?', (session_id, revision_id)).fetchone()
            if not row:
                return None
            payload = json.loads(row['snapshot_json'])
            payload['session']['counterparty_snapshot'] = frozen_directory(db, payload['session'])
            result = structure_read_model(payload)
            result.update(revision_id=row['revision_id'], content_hash=row['content_hash'], fingerprint_version=row['fingerprint_version'])
            return result

    def list_range(self, date_from, date_to):
        with self._connection() as db:
            db.execute('BEGIN')
            return {r['session_id']:revision_payload(db,r, allow_flexible=self.enable_flexible_structures) for r in db.execute('SELECT * FROM rfq_sessions WHERE exercise_date BETWEEN ? AND ? AND deleted_at IS NULL ORDER BY exercise_date,exercise_sequence,session_id',(date_from,date_to)).fetchall()}

    def list_month(self, month):
        month = month.replace('_','-')
        if len(month)==6: month=month[:4]+'-'+month[4:]
        return self.list_range(month+'-01',month+'-31')

    def list(self):
        values = list(self.list_range('0000','9999').values())
        return [{**p['session'], **session_activity_dates(p['session'], p['approved_cps']),
                 'saved_at':p['saved_at'],'approved_count':len(p['approved_cps']),'tenor_count':len(p['session'].get('tenors',[])),
                 'active_revision_id':p['active_revision_id'],'row_version':p['row_version']} for p in reversed(values)]

    def delete(self, session_id, *, expected=None):
        with self._connection() as db:
            db.execute('BEGIN IMMEDIATE')
            row=db.execute('SELECT * FROM rfq_sessions WHERE session_id=?',(session_id,)).fetchone()
            if not row or row['deleted_at']: return False
            self._check_expected(row,expected)
            # A legacy-only workflow must not tombstone a contract it cannot
            # load/review, even if the caller already knows its session ID.
            revision_payload(db, row, allow_flexible=self.enable_flexible_structures)
            db.execute('UPDATE rfq_sessions SET active_revision_id=NULL,deleted_at=?,row_version=row_version+1 WHERE session_id=?',(utcnow(),session_id))
            db.execute("INSERT INTO audit_events(event_type,entity_type,entity_id,payload_json,created_at) VALUES('session_deleted','rfq_session',?,?,?)",(session_id,encode({'prior_revision_id':row['active_revision_id']}),utcnow()))
            return True

    def _inherit_ratings(self, db, session, cp_codes=None, *, revision_selection=None):
        cp_codes = cp_codes if cp_codes is not None else frozen_directory(db, session)
        result={}
        for row in db.execute('SELECT * FROM rfq_sessions WHERE deleted_at IS NULL AND (exercise_date<? OR (exercise_date=? AND exercise_sequence<?)) ORDER BY exercise_date DESC,exercise_sequence DESC',(session['date'],session['date'],session['exercise_sequence'])).fetchall():
            if revision_selection is not None:
                if row['session_id'] not in revision_selection:
                    continue
                # A batch inherits the coherent source snapshots reviewed
                # before it began, not transient siblings within that batch.
                row = dict(row, active_revision_id=revision_selection[row['session_id']])
            payload=revision_payload(db,row, allow_flexible=self.enable_flexible_structures)
            for cp,r in (payload or {}).get('insight_ratings',{}).items():
                if cp in cp_codes and cp not in result:
                    result[cp]={**r,'session_id':session['session_id'],'source_type':'inherited','source_session_id':row['session_id'],'source_revision_id':row['active_revision_id'],'inherited_at':utcnow()}
        return result

    def _edit_insights(self, session_id, edit, expected=None, event='insight_scores_updated'):
        with self._connection() as db:
            db.execute('BEGIN IMMEDIATE')
            row=db.execute('SELECT * FROM rfq_sessions WHERE session_id=?',(session_id,)).fetchone()
            self._check_expected(row,expected)
            payload=revision_payload(db,row, allow_flexible=self.enable_flexible_structures)
            if not payload: raise ValueError('RFQ not found')
            edit(db,payload)
            payload['business']=business_payload(payload['session'],payload['approved_cps'],payload['insight_ratings'])
            self._append_revision(db,session_id,payload,reason='Insight update')
            db.execute('INSERT INTO audit_events(event_type,entity_type,entity_id,payload_json,created_at) VALUES(?,?,?,?,?)',(event,'rfq_session',session_id,encode({'ratings':payload['insight_ratings']}),utcnow()))

    def save_insight_scores(self, session_id, ratings, *, rated_by='', expected=None):
        def edit(db,payload):
            for cp,value in ratings.items():
                if cp not in frozen_directory(db, payload['session']): raise ValueError('Counterparty is not in this RFQ panel')
                score=value.get('score') if isinstance(value,dict) else value
                if not Decimal(str(score)).is_finite(): raise ValueError('Insight must be finite')
                prior=payload['insight_ratings'].get(cp,{})
                rationale=value.get('rationale') if isinstance(value,dict) else None
                if prior.get('source_type')=='inherited' and not str(rationale or '').strip(): raise ValueError('Rationale required for inherited score override')
                payload['insight_ratings'][cp]={'session_id':session_id,'cp_code':cp,'score':str(score),'rationale':rationale,'rated_by':rated_by,'rated_at':utcnow(),'source_type':'override' if prior.get('source_type') in ('inherited','override') else 'manual','source_session_id':None,'source_revision_id':None,'inherited_at':None}
        self._edit_insights(session_id,edit,expected)

    def reset_insight_scores_to_inherited(self, session_id, cp_codes, *, expected=None):
        def edit(db,payload):
            inherited=self._inherit_ratings(db,payload['session'],cp_codes)
            for cp in cp_codes:
                payload['insight_ratings'].pop(cp,None)
                if cp in inherited: payload['insight_ratings'][cp]=inherited[cp]
        self._edit_insights(session_id,edit,expected,event='insight_score_reset')

    def load_insight_scores(self, session_id):
        payload=self.load(session_id)
        return {cp:{**r,'score':float(r['score'])} for cp,r in (payload or {}).get('insight_ratings',{}).items()}

    def load_insight_scores_for_sessions(self, session_ids):
        with self._connection() as db:
            db.execute('BEGIN')
            result=[]
            for sid in dict.fromkeys(session_ids):
                row=db.execute('SELECT * FROM rfq_sessions WHERE session_id=? AND deleted_at IS NULL',(sid,)).fetchone()
                result.extend({**r,'score':float(r['score'])} for r in (revision_payload(db,row, allow_flexible=self.enable_flexible_structures) or {}).get('insight_ratings',{}).values())
            return result

    def list_revisions(self, session_id):
        with self._connection() as db:
            db.execute('BEGIN')
            session = db.execute('SELECT * FROM rfq_sessions WHERE session_id=?', (session_id,)).fetchone()
            if not session: return None
            active_id = session['active_revision_id']
            rows = db.execute('SELECT * FROM rfq_revisions WHERE session_id=? ORDER BY revision_number ASC', (session_id,)).fetchall()
            return {
                'session_id': session_id,
                'active_revision_id': active_id,
                'row_version': session['row_version'],
                'deleted_at': session['deleted_at'],
                'revisions': [
                    {
                        'revision_id': r['revision_id'],
                        'revision_number': r['revision_number'],
                        'predecessor_id': r['predecessor_id'],
                        'content_hash': r['content_hash'],
                        'fingerprint_version': r['fingerprint_version'],
                        'origin': r['origin'],
                        'source_id': r['source_id'],
                        'candidate_id': r['candidate_id'],
                        'batch_id': r['batch_id'],
                        'actor_kind': r['actor_kind'],
                        'actor_id': r['actor_id'],
                        'created_at': r['created_at'],
                        'reason': r['reason'],
                        'is_active': (r['revision_id'] == active_id)
                    }
                    for r in rows
                ]
            }

    def get_revision(self, session_id, revision_id):
        with self._connection() as db:
            db.execute('BEGIN')
            rev = db.execute('SELECT * FROM rfq_revisions WHERE session_id=? AND revision_id=?', (session_id, revision_id)).fetchone()
            if not rev: return None
            payload = json.loads(rev['snapshot_json'])
            _check_snapshot(payload, self.enable_flexible_structures)
            payload['session']['counterparty_snapshot'] = frozen_directory(db, payload['session'])
            session = db.execute('SELECT * FROM rfq_sessions WHERE session_id=?', (session_id,)).fetchone()
            payload.update(
                revision_id=rev['revision_id'],
                revision_number=rev['revision_number'],
                predecessor_id=rev['predecessor_id'],
                origin=rev['origin'],
                reason=rev['reason'],
                created_at=rev['created_at'],
                source_id=rev['source_id'],
                candidate_id=rev['candidate_id'],
                batch_id=rev['batch_id'],
                is_active=bool(session and session['active_revision_id'] == rev['revision_id']),
                row_version=session['row_version'] if session else None
            )
            return payload
