"""Build a three-file OneDrive distribution around the approved RFQ release."""
import argparse
import hashlib
import json
from pathlib import Path
import sys
import uuid
import zipfile

if not __package__:
    sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from scripts import shared_release_launcher as shared


def build(root, output, archive=None):
    root, output = Path(root).resolve(), Path(output).absolute()
    if output.exists():
        raise shared.SharedLaunchError('Choose a new output filename; an existing bundle is never replaced.')
    archive = Path(archive).resolve() if archive is not None else root/shared.ARCHIVE_NAME
    shared._package(archive)
    inputs = {'Open-RFQ.bat':root/'scripts/open-shared-release.bat',
              'shared_release_launcher.py':root/'scripts/shared_release_launcher.py',
              shared.ARCHIVE_NAME:archive}
    payloads = {name:path.read_bytes() for name,path in inputs.items()}
    if hashlib.sha256(payloads[shared.ARCHIVE_NAME]).hexdigest() != shared.ARCHIVE_SHA256:
        raise shared.SharedLaunchError('The release ZIP changed during packaging.')
    output.parent.mkdir(parents=True, exist_ok=True)
    temporary = output.with_name('.rfq-shared-'+uuid.uuid4().hex+'.zip')
    with zipfile.ZipFile(temporary, 'x', zipfile.ZIP_DEFLATED) as bundle:
        for name, data in payloads.items():
            bundle.writestr(name, data)
    with zipfile.ZipFile(temporary) as bundle:
        if bundle.testzip() or set(bundle.namelist()) != set(payloads) or any(bundle.read(n) != v for n,v in payloads.items()):
            raise shared.SharedLaunchError('The OneDrive distribution could not be verified.')
    temporary.rename(output)
    return dict(release=shared.VERSION, distribution_files=3, bytes=output.stat().st_size,
                sha256=hashlib.sha256(output.read_bytes()).hexdigest())


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--output', type=Path, required=True)
    parser.add_argument('--archive', type=Path, help='Approved application ZIP; its pinned checksum is still required.')
    args = parser.parse_args(argv)
    try:
        print(json.dumps(build(Path(__file__).resolve().parents[1], args.output, args.archive)))
        return 0
    except (OSError, ValueError, KeyError, zipfile.BadZipFile, shared.SharedLaunchError) as exc:
        print('OneDrive distribution was not created: '+str(exc), file=sys.stderr)
        return 2


if __name__ == '__main__':
    raise SystemExit(main())
