"""Clean the first-production list ("padrón de pozos ... con fecha de primera producción").

Verified: 86,386 rows with three columns (idpozo, anio, mes). It is cut off at the start
of the dataset: on 3 checked wells drilled in the 1990s it says 2006-01. So a 2006-01 date
may not be the real first month: it is flagged (may_be_truncated), never corrected.

Not verified: whether an idpozo can appear twice. If it does with DIFFERENT months, both
rows go to quarantine: we do not pick one.
"""

from __future__ import annotations

from collections import defaultdict
from pathlib import Path

from .csvio import parse_month, parse_whole, read_chunks, read_header, require_columns
from .production import SAMPLE_SIZE, CleanFacts

REQUIRED = ["idpozo", "anio", "mes"]
DATASET_START = (2006, 1)


def clean_first_production(path: str | Path, known: dict[int, str] | None) -> CleanFacts:
    columns, meta = read_header(path)
    require_columns(columns, REQUIRED, "first-production")

    rejected: dict[str, list[int]] = {"bad_idpozo": [], "bad_month": []}
    by_id: dict[int, list[tuple[int, dict, tuple[int, int]]]] = defaultdict(list)
    rows_read = 0
    for first_line, chunk in read_chunks(path, meta):
        for i, raw in enumerate(chunk):
            rows_read += 1
            line = first_line + i
            idpozo = parse_whole(raw["idpozo"])
            if idpozo is None:
                rejected["bad_idpozo"].append(line)
                continue
            month = parse_month(raw["anio"], raw["mes"])
            if month is None:
                rejected["bad_month"].append(line)
                continue
            by_id[idpozo].append((line, raw, month))

    rows, orphans = [], []
    identical_repeats = 0
    conflicting, unknown = set(), set()
    for idpozo, entries in by_id.items():
        months = {m for _, _, m in entries}
        if len(months) > 1:  # two different "first months": do not choose
            conflicting.add(idpozo)
            orphans += [{"source": "first_production", "reason": "conflicting_duplicate",
                         "idpozo": idpozo, "line": line, "raw": raw}
                        for line, raw, _ in entries]  # fmt: skip
            continue
        identical_repeats += len(entries) - 1
        line, raw, month = entries[0]
        if known is not None and idpozo not in known:
            unknown.add(idpozo)
            orphans.append({"source": "first_production", "reason": "unknown_idpozo",
                            "idpozo": idpozo, "line": line, "raw": raw})  # fmt: skip
            continue
        rows.append({"idpozo": idpozo, "anio": month[0], "mes": month[1],
                     "may_be_truncated": month == DATASET_START})  # fmt: skip

    report = {
        **{k: v for k, v in meta.items() if not k.startswith("_")},
        "rows_read": rows_read,
        "rows_rejected": {k: len(v) for k, v in rejected.items()},
        "rejected_lines_sample": {k: v[:SAMPLE_SIZE] for k, v in rejected.items()},
        "identical_repeated_rows": identical_repeats,
        "idpozo_with_conflicting_months": len(conflicting),
        "idpozo_with_conflicting_months_sample": sorted(conflicting)[:SAMPLE_SIZE],
        "rows_to_load": len(rows),
        "orphan_idpozo": len(unknown) if known is not None else "not checked",
        "first_month_2006_01_may_be_truncated": sum(r["may_be_truncated"] for r in rows),
    }
    return CleanFacts(rows=rows, orphans=orphans, report=report)
