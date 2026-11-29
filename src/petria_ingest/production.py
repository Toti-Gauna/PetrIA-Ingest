"""Clean the monthly production file ("producción de pozos de gas y petróleo no convencional").

Verified (docs/data-sources.md in the PetrIA repo): 436,308 rows, 40 columns, one row per
(idpozo, anio, mes) with no duplicates, 5,214 idpozo; 50 of them are not in the registry.

Kept (decision 1A): the key (idpozo, anio, mes) and the three numbers. The well's
description already lives once in geo.well_records.
- Units of prod_pet, prod_gas, prod_agua are NOT verified: stored as published.
- A row whose idpozo is not in the registry goes to quarantine (geo.orphan_rows).
"""

from __future__ import annotations

from collections import Counter
from dataclasses import dataclass
from pathlib import Path

from .csvio import parse_month, parse_number, parse_whole, read_chunks, read_header, require_columns

REQUIRED = ["idpozo", "anio", "mes", "prod_pet", "prod_gas", "prod_agua"]
NUMBERS = ["prod_pet", "prod_gas", "prod_agua"]
SAMPLE_SIZE = 10


@dataclass
class CleanFacts:
    rows: list[dict]  # rows to load
    orphans: list[dict]  # rows for geo.orphan_rows (quarantine)
    report: dict


def clean_production(path: str | Path, known: dict[int, str] | None) -> CleanFacts:
    """known: registry idpozo -> sigla (from geo.well_records). None = not checked."""
    columns, meta = read_header(path)
    require_columns(columns, REQUIRED, "production")

    rows, orphans = [], []
    rejected: dict[str, list[int]] = {"bad_idpozo": [], "bad_month": []}
    seen: set[tuple[int, int, int]] = set()
    duplicates = vaca_muerta = sigla_differs = 0
    status = {c: Counter() for c in NUMBERS}
    orphan_ids: set[int] = set()
    months: list[int] = []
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
            key = (idpozo, *month)
            if key in seen:  # a set: "seen before?" is one step, like the hash map
                duplicates += 1
                continue
            seen.add(key)
            if raw.get("formacion") == "vaca muerta":
                vaca_muerta += 1
            if known is not None and idpozo not in known:
                orphans.append({"source": "production", "reason": "unknown_idpozo",
                                "idpozo": idpozo, "line": line, "raw": raw})  # fmt: skip
                orphan_ids.add(idpozo)
                continue
            if known is not None and raw.get("sigla") and raw["sigla"].strip() != known[idpozo]:
                sigla_differs += 1
            row = {"idpozo": idpozo, "anio": month[0], "mes": month[1]}
            for c in NUMBERS:
                row[c], state = parse_number(raw[c])
                status[c][state] += 1
            rows.append(row)
            months.append(month[0] * 100 + month[1])

    report = {
        **{k: v for k, v in meta.items() if not k.startswith("_")},
        "rows_read": rows_read,
        "rows_rejected": {k: len(v) for k, v in rejected.items()},
        "rejected_lines_sample": {k: v[:SAMPLE_SIZE] for k, v in rejected.items()},
        "duplicate_key_rows": duplicates,
        "rows_to_load": len(rows),
        "wells_idpozo": len({r["idpozo"] for r in rows}),
        "orphan_rows": len(orphans) if known is not None else "not checked",
        "orphan_idpozo": len(orphan_ids) if known is not None else "not checked",
        "orphan_idpozo_sample": sorted(orphan_ids)[:SAMPLE_SIZE],
        "sigla_differs_from_registry": sigla_differs if known is not None else "not checked",
        "first_month": min(months) if months else None,
        "last_month": max(months) if months else None,
        "rows_formacion_vaca_muerta": vaca_muerta,
        "number_values": {c: dict(status[c]) for c in NUMBERS},
        "units": "as published, not verified",
    }
    return CleanFacts(rows=rows, orphans=orphans, report=report)
