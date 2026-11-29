"""Clean the fracturing file (Adjunto IV, "datos de fractura de pozos").

Verified: 5,064 rows, 30 columns, ONE ROW PER OPERATION (a well can have several),
4,820 idpozo, 7 of them not in the registry. Sample rows show 0 for lateral length and
sand next to a non-zero stage count: probably "not measured". Zeros are kept as
published and COUNTED, never changed.

Each operation gets its own number (op_id, made by the database): idpozo only links it
to its well. The typed columns are the ones the model may use; the whole row is also
kept as published (raw), because the exact names of the date columns are not verified.
"""

from __future__ import annotations

import json
from collections import Counter
from pathlib import Path

from .csvio import parse_month, parse_number, parse_whole, read_chunks, read_header, require_columns
from .production import SAMPLE_SIZE, CleanFacts

MEASURES = [
    "longitud_rama_horizontal_m", "cantidad_fracturas", "arena_bombeada_nacional_tn",
    "arena_bombeada_importada_tn", "agua_inyectada_m3", "co2_inyectado_m3",
    "presion_maxima_psi", "potencia_equipos_fractura_hp",
]  # fmt: skip
REQUIRED = ["idpozo", "anio", "mes", "tipo_terminacion", *MEASURES]


def clean_fracturing(path: str | Path, known: dict[int, str] | None) -> CleanFacts:
    columns, meta = read_header(path)
    require_columns(columns, REQUIRED, "fracturing")

    rows, orphans = [], []
    rejected: list[int] = []
    status = {c: Counter() for c in MEASURES}
    ops_per_well: Counter[int] = Counter()
    unknown: set[int] = set()
    bad_month = zero_lateral_with_stages = rows_read = 0

    for first_line, chunk in read_chunks(path, meta):
        for i, raw in enumerate(chunk):
            rows_read += 1
            line = first_line + i
            idpozo = parse_whole(raw["idpozo"])
            if idpozo is None:
                rejected.append(line)
                continue
            if known is not None and idpozo not in known:
                unknown.add(idpozo)
                orphans.append({"source": "fracturing", "reason": "unknown_idpozo",
                                "idpozo": idpozo, "line": line, "raw": raw})  # fmt: skip
                continue
            month = parse_month(raw["anio"], raw["mes"])
            if month is None:
                bad_month += 1  # kept, with no month: the operation still happened
            row = {
                "idpozo": idpozo,
                "anio": month[0] if month else None,
                "mes": month[1] if month else None,
                "tipo_terminacion": raw["tipo_terminacion"],
                "raw": json.dumps(raw, ensure_ascii=False),
            }
            for c in MEASURES:
                row[c], state = parse_number(raw[c])
                status[c][state] += 1
            lateral, stages = row["longitud_rama_horizontal_m"], row["cantidad_fracturas"]
            if (lateral is None or lateral == 0) and stages is not None and stages > 0:
                zero_lateral_with_stages += 1
            ops_per_well[idpozo] += 1
            rows.append(row)

    report = {
        **{k: v for k, v in meta.items() if not k.startswith("_")},
        "rows_read": rows_read,
        "rows_rejected_bad_idpozo": len(rejected),
        "rejected_lines_sample": rejected[:SAMPLE_SIZE],
        "operations_to_load": len(rows),
        "wells_idpozo": len(ops_per_well),
        "wells_with_several_operations": sum(1 for n in ops_per_well.values() if n > 1),
        "most_operations_on_one_well": max(ops_per_well.values()) if ops_per_well else 0,
        "rows_without_a_valid_month": bad_month,
        "orphan_rows": len(orphans) if known is not None else "not checked",
        "orphan_idpozo": len(unknown) if known is not None else "not checked",
        "zero_or_empty_lateral_with_stages": zero_lateral_with_stages,
        "measure_values": {c: dict(status[c]) for c in MEASURES},
        "units": "as published, not verified",
    }
    return CleanFacts(rows=rows, orphans=orphans, report=report)
