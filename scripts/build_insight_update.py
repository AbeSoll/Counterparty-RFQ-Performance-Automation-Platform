"""Package a reviewed, score-only update without RFQ databases or quotations."""
import argparse
import ast
from contextlib import closing
from decimal import Decimal
import hashlib
import json
from pathlib import Path
import sqlite3
import sys
import tempfile
import zipfile

if not __package__:
    sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from scripts import shared_release_launcher as shared


def build(root, proposal_path, snapshot, archive, output):
    root, output = Path(root).resolve(), Path(output).absolute()
    if output.exists():
        raise ValueError('Choose a new output filename; an existing update is never replaced.')
    shared._package(Path(archive))
    proposal = json.loads(Path(proposal_path).read_text(encoding='utf-8'))
    output.parent.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory(prefix='insight-update-', dir=output.parent) as temporary:
        folder = Path(temporary)
        with zipfile.ZipFile(snapshot) as data:
            content = data.read('rfq_platform.db')
            manifest = json.loads(data.read('data-manifest.json'))
            if hashlib.sha256(content).hexdigest() != manifest['files']['rfq_platform.db']:
                raise ValueError('The reviewed data snapshot failed its checksum check.')
            (folder/'reviewed.db').write_bytes(content)
        targets = []
        with closing(sqlite3.connect((folder/'reviewed.db').as_uri()+'?mode=ro', uri=True)) as db:
            for target in proposal['targets']:
                row = db.execute("SELECT s.exercise_date,s.exercise_sequence,json_extract(r.snapshot_json,'$.insight_ratings') "
                    'FROM rfq_sessions s JOIN rfq_revisions r ON r.revision_id=s.active_revision_id '
                    'WHERE s.session_id=? AND s.deleted_at IS NULL', (target['session_id'],)).fetchone()
                ratings = json.loads(row[2]) if row else {}
                for cp, expected in target['fill_only'].items():
                    if cp not in ratings or Decimal(str(ratings[cp]['score'])) != Decimal(str(expected['score'])):
                        raise ValueError('The reviewed Insight repair is incomplete.')
                targets.append(dict(session_id=target['session_id'], date=row[0], exercise_sequence=row[1], cp_codes=sorted(target['fill_only'])))
        scope = (json.dumps(dict(schema_version=1, targets=targets), sort_keys=True, separators=(',', ':'))+'\n').encode('utf-8')
        digest = hashlib.sha256(scope).hexdigest()
        script = (root/'scripts/update_insight_scores.py').read_text(encoding='utf-8').replace('__SCOPE_SHA256__', digest)
        ast.parse(script)
        files = {'Update-Insight-Scores.bat':(root/'scripts/update-insights.bat').read_bytes(),
                 'update_insight_scores.py':script.encode('utf-8'), 'insight-update.json':scope,
                 'shared_release_launcher.py':(root/'scripts/shared_release_launcher.py').read_bytes(),
                 shared.ARCHIVE_NAME:Path(archive).read_bytes()}
        staged = folder/'update.zip'
        with zipfile.ZipFile(staged, 'x', zipfile.ZIP_DEFLATED) as bundle:
            for name, data in files.items():
                bundle.writestr(name, data)
        with zipfile.ZipFile(staged) as bundle:
            if bundle.testzip() or set(bundle.namelist()) != set(files) or any(bundle.read(name) != data for name,data in files.items()):
                raise ValueError('The update ZIP did not pass validation.')
        staged.rename(output)
    return dict(version=shared.VERSION, reviewed_rfqs=len(targets), reviewed_scores=sum(len(row['cp_codes']) for row in targets),
        files=len(files), database_included=False, sha256=hashlib.sha256(output.read_bytes()).hexdigest())


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--proposal', type=Path, required=True)
    parser.add_argument('--snapshot', type=Path, required=True)
    parser.add_argument('--archive', type=Path, required=True)
    parser.add_argument('--output', type=Path, required=True)
    args = parser.parse_args(argv)
    print(json.dumps(build(Path(__file__).resolve().parents[1], args.proposal, args.snapshot, args.archive, args.output)))
    return 0


if __name__ == '__main__':
    raise SystemExit(main())
