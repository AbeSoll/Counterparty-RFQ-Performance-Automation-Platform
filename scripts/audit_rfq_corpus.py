"""Read-only corpus inventory / extraction audit. No DB, approval or model training.

python scripts/audit_rfq_corpus.py
python scripts/audit_rfq_corpus.py --session request.json --files 23-Sept.md 24-Sept.md
The request JSON must contain the actual flexible RFQ configuration (or session key).
"""
import argparse
import json
from pathlib import Path
import sys

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
from rfq_platform.application.response_corpus import audit_flexible_responses, read_response_blocks


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--folder", type=Path, default=ROOT / "data/rfq-data-collection")
    parser.add_argument("--session", type=Path)
    parser.add_argument("--files", nargs="+")
    args = parser.parse_args()
    session = None
    if args.session:
        session = json.loads(args.session.read_text(encoding="utf-8-sig"))
        session = session.get("session", session)
        if session.get("structure_schema_version") != 2:
            parser.error("Extraction audit requires an explicit flexible RFQ request; do not mix ATM examples.")
    files = sorted(p for p in args.folder.iterdir()
                   if p.is_file() and p.suffix.lower() in {".md", ".txt"})
    if args.files:
        files = [p for p in files if p.name in args.files]
        if {p.name for p in files} != set(args.files):
            parser.error("One or more named corpus files were not found.")
    if not files:
        parser.error("No Markdown or TXT corpus files found.")
    rows = []
    for path in files:
        blocks = read_response_blocks(path)
        rows.append(dict(file=path.name, response_blocks=len(blocks),
                         unlabelled_blocks=sum(b["counterparty_label"] is None for b in blocks),
                         counterparties=[b["counterparty_label"] for b in blocks],
                         extraction=audit_flexible_responses(path, session) if session else None))
    print(json.dumps(dict(mode="read_only", correctness_probability=None,
                          note="Coverage is not accuracy. FO approval remains required.", files=rows), indent=2))


if __name__ == "__main__":
    main()
