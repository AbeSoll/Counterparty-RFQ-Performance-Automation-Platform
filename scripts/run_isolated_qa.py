"""Run repository tests on a disposable source copy, without operational data.

Usage: python scripts/run_isolated_qa.py
Requires pytest and pytest-cov in the invoking Python environment.
Artifacts and the disposable copy are retained in the printed temporary directory.
"""
from pathlib import Path
import argparse
import os
import shutil
import subprocess
import sys
import tempfile
import xml.etree.ElementTree as ET


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--legacy-fixtures', action='store_true',
                        help='Copy private session JSON used by historical golden tests (never SQLite).')
    parser.add_argument('--response-corpus', action='store_true',
                        help='Copy Markdown and text response examples from data/rfq-data-collection for parser regression.')
    parser.add_argument('--tests', nargs='+', default=['tests'])
    parser.add_argument('--unittest', action='store_true',
                        help='Run unittest discover -s tests -p test_*.py in the isolated copy.')
    args = parser.parse_args()
    source = Path(__file__).resolve().parents[1]
    root = Path(tempfile.mkdtemp(prefix="rfq-qa-run-"))
    workspace = root / "workspace"
    workspace.mkdir()
    # Include current tracked edits and non-ignored new test/code files.
    files = subprocess.check_output(
        ["git", "ls-files", "-z", "--cached", "--others", "--exclude-standard"],
        cwd=source,
    ).decode().split("\0")
    # Operational fixtures are intentionally untracked. They enter the private
    # disposable QA copy only through these explicit opt-in switches; never a
    # runtime release. Keep the historical golden-test workflow available.
    for enabled, folder, suffixes in (
        (args.legacy_fixtures, source / 'data/sessions', {'.json'}),
        (args.response_corpus, source / 'data/rfq-data-collection', {'.md', '.txt'}),
    ):
        if enabled and folder.is_dir():
            for path in folder.iterdir():
                if (path.suffix.lower() in suffixes and path.is_file() and not path.is_symlink()
                        and path.resolve().is_relative_to(source)):
                    files.append(path.relative_to(source).as_posix())
    for relative in set(files):
        path = Path(relative)
        legacy_fixture = (args.legacy_fixtures and path.parent == Path('data/sessions')
                          and path.suffix == '.json')
        response_fixture = (args.response_corpus and path.parent == Path('data/rfq-data-collection')
                            and path.suffix in ('.md', '.txt'))
        if not relative or (path.parts[0] in {"data", "uat-seed", "exports", "config"} and not (legacy_fixture or response_fixture)):
            continue
        if path.name == ".env" or not (source / path).is_file():
            continue
        target = workspace / path
        target.parent.mkdir(parents=True, exist_ok=True)
        shutil.copy2(source / path, target)
    env = {k: v for k, v in os.environ.items()
           if not k.startswith("RFQ_") and k.upper() not in {"ONEDRIVE", "ONEDRIVECOMMERCIAL", "ONEDRIVECONSUMER"}}
    env.update({
        "RFQ_DB_PATH": str(root / "state" / "qa.db"),
        "RFQ_SESSION_BACKUP_DIR": str(root / "state" / "sessions"),
        "RFQ_ONEDRIVE_STATE_DIR": str(root / "shared"),
        "RFQ_ONEDRIVE_PUBLISH": "0",
        "LOCALAPPDATA": str(root / "localappdata"),
        "PYTHONIOENCODING": "utf-8",
        "PYTHONPATH": str(workspace),
        "COVERAGE_FILE": str(root / ".coverage"),
    })
    print(f"QA artifacts: {root}", flush=True)
    command = [sys.executable, "-m", "pytest", *args.tests, "-q", "--tb=short",
               "--junitxml=" + str(root / "pytest.xml"), "--cov=.",
               "--cov-report=json:" + str(root / "coverage.json"),
               "--cov-report=term:skip-covered"]
    if args.unittest:
        command = [sys.executable, "-m", "unittest", "discover", "-s", "tests", "-p", "test_*.py"]
    with (root / "pytest.log").open("w", encoding="utf-8") as log:
        result = subprocess.run(command, cwd=workspace, env=env, stdout=log, stderr=subprocess.STDOUT)
    # A failing golden assertion can contain quotations or chat text. Keep the
    # full output local instead of echoing private fixture contents to a tool.
    report = root / "pytest.xml"
    if report.is_file():
        suites = ET.parse(report).getroot()
        names = ('tests', 'failures', 'errors', 'skipped')
        totals = {name: sum(int(s.get(name, 0)) for s in suites.iter('testsuite'))
                  for name in names}
        print('QA totals: ' + ', '.join(f'{name}={value}' for name, value in totals.items()), flush=True)
    else:
        print(f'QA exit status: {result.returncode}. Detailed output retained locally.', flush=True)
    print(f"QA artifacts retained: {root}", flush=True)
    return result.returncode


if __name__ == "__main__":
    raise SystemExit(main())
