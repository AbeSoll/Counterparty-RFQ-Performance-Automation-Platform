"""Read copied Markdown tables or heading-delimited text RFQ responses.

This is a regression corpus, not a trained model or an approval/import mechanism.
Unlabelled blocks stay unlabelled; caller supplies the authoritative RFQ request.
"""
from hashlib import sha256
from html import unescape
from pathlib import Path
import re


def read_response_blocks(path):
    path = Path(path)
    content = path.read_text(encoding="utf-8-sig")
    blocks = []
    if path.suffix.lower() == '.txt':
        # A standalone heading is a source label, never an inferred identity
        # from dealer names or message contents. No CP-specific parser routing.
        headings = list(re.finditer(r'^([A-Za-z][A-Za-z0-9/_-]*)\s*:[ \t]*\r?$', content, re.M))
        for index, heading in enumerate(headings):
            end = headings[index + 1].start() if index + 1 < len(headings) else len(content)
            source = content[heading.start():end]
            blocks.append(dict(counterparty_label=heading[1], text=source.strip(),
                source_file=path.name, source_line=content[:heading.start()].count('\n') + 1,
                source_sha256=sha256(source.encode('utf-8')).hexdigest(), raw_source=source))
        return blocks
    for line_number, source in enumerate(content.splitlines(), 1):
        if not source.startswith("|") or not source.rstrip().endswith("|"):
            continue
        cell = source.strip()[1:-1]
        if not cell.strip() or re.fullmatch(r"[\s:|-]+", cell):
            continue
        text = unescape(re.sub(r"<br\s*/?>", "\n", cell, flags=re.I))
        # Keep trailing tab cells: an explicit empty quote is not a missing column.
        text = re.sub(r"\\([\[\]&_])", r"\1", text).strip(" \r\n")
        if not text:
            continue
        # Only the block heading identifies the sender, never a number/clock.
        heading = re.match(r"^([A-Za-z][A-Za-z0-9/_-]*)\s*(?::|(?=\s|$))", text)
        label = heading.group(1) if heading else None
        blocks.append(dict(counterparty_label=label, text=text,
                           source_file=path.name, source_line=line_number,
                           source_sha256=sha256(source.encode("utf-8")).hexdigest(),
                           raw_source=source))
    return blocks


def audit_flexible_responses(path, session):
    """Measure extraction coverage; it is NOT a probability of correctness."""
    from rfq_platform.application.flexible_quotes import extract_quotes

    rows = []
    for block in read_response_blocks(path):
        result = extract_quotes(block["text"], session)
        candidates = result["candidates"]
        matched = {q["structure_id"] for q in candidates if q["mapping_status"] == "matched"}
        rows.append({k: block[k] for k in ("counterparty_label", "source_file", "source_line", "source_sha256")} | dict(
            parser_version=result["parser_version"], expected=result["expected_count"],
            matched_structures=len(matched), candidate_count=len(candidates),
            price_ready_structures=result['coverage']['direct_count'],
            review_only_candidates=sum(q.get('effective_net') is None for q in candidates),
            explicit_corrections=sum(bool(q.get('correction_history')) for q in candidates),
            with_both_legs=sum(all(q["values"].get(k) is not None for k in
                                  ("buy_leg_premium", "sell_leg_premium")) for q in candidates),
            arithmetic_mismatches=sum(q["arithmetic_status"] == "mismatch" for q in candidates),
            conflicting_candidates=sum(q["conflict"] for q in candidates),
            missing_structure_ids=result["missing_structure_ids"],
            unmapped_line_count=len(result["unmapped_lines"]),
        ))
    return rows
