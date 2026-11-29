"""Load production, first production and fracturing into geo (batch 1.1b).

Facts about wells: they all link to a registry record by idpozo, so the registry
(geo.well_records) must be loaded first. Rows with an unknown idpozo go to quarantine
(geo.orphan_rows), kept raw: never dropped, never invented.

Each load is ONE transaction (all or nothing) and is recorded in geo.load_runs with the
file's fingerprint. Loading the same file again is skipped unless forced.
- production, first production: upsert by their key, never duplicated.
- fracturing: a full snapshot (the source republishes the whole list), so each load
  replaces the table. op_id is therefore not stable between loads.
- quarantine: replaced per source on each load.

All SQL is plain fixed text (no string templates).
"""

from __future__ import annotations

import json
from pathlib import Path

from psycopg import sql
from sqlalchemy import text
from sqlalchemy.engine import Connection, Engine

from .first_production import clean_first_production
from .fracturing import MEASURES, clean_fracturing
from .load import file_sha256
from .production import NUMBERS, CleanFacts, clean_production

CLEANERS = {
    "production": clean_production,
    "first_production": clean_first_production,
    "fracturing": clean_fracturing,
}


def known_idpozo(conn: Connection) -> dict[int, str]:
    """The registry, idpozo -> sigla. A dict: "is it known?" is one step per row."""
    rows = conn.execute(text("SELECT idpozo, sigla FROM geo.well_records")).all()
    return {idpozo: sigla for idpozo, sigla in rows}


def inspect_facts(kind: str, path: str | Path, engine: Engine | None = None) -> dict:
    """The quality report, without writing anything. With an engine, orphans are checked."""
    known = None
    if engine is not None:
        with engine.connect() as conn:
            known = known_idpozo(conn)
    clean = CLEANERS[kind](path, known)
    return {"file_name": Path(path).name, "file_sha256": file_sha256(path), **clean.report}


def _copy(conn: Connection, schema: str | None, table: str, columns: list[str], rows) -> None:
    """Stream rows with COPY; names quoted by the driver, values travel as data."""
    name = sql.Identifier(schema, table) if schema else sql.Identifier(table)
    statement = sql.SQL("COPY {} ({}) FROM STDIN").format(
        name, sql.SQL(", ").join(sql.Identifier(c) for c in columns)
    )
    cursor = conn.connection.driver_connection.cursor()
    with cursor.copy(statement) as copy:
        for row in rows:
            copy.write_row([row[c] for c in columns])


def _already_loaded(conn: Connection, source: str, sha: str) -> int | None:
    return conn.execute(
        text(
            "SELECT id FROM geo.load_runs WHERE source = :s AND file_sha256 = :h "
            "AND status = 'done' ORDER BY id DESC LIMIT 1"
        ),
        {"s": source, "h": sha},
    ).scalar()


def _start_run(conn: Connection, source: str, file_name: str, sha: str) -> int:
    return conn.execute(
        text(
            "INSERT INTO geo.load_runs (source, file_name, file_sha256, status) "
            "VALUES (:s, :f, :h, 'running') RETURNING id"
        ),
        {"s": source, "f": file_name, "h": sha},
    ).scalar_one()


def _finish_run(conn: Connection, load_id: int, clean: CleanFacts, report: dict) -> None:
    conn.execute(
        text(
            "UPDATE geo.load_runs SET status = 'done', finished_at = now(), "
            "rows_read = :read, rows_loaded = :loaded, report = CAST(:report AS jsonb) "
            "WHERE id = :id"
        ),
        {
            "read": report["rows_read"],
            "loaded": len(clean.rows),
            "report": json.dumps(report, ensure_ascii=False, default=str),
            "id": load_id,
        },
    )


def _replace_orphans(conn: Connection, source: str, clean: CleanFacts, load_id: int) -> None:
    conn.execute(text("DELETE FROM geo.orphan_rows WHERE source = :s"), {"s": source})
    rows = (
        {**o, "raw": json.dumps(o["raw"], ensure_ascii=False), "load_id": load_id}
        for o in clean.orphans
    )
    _copy(
        conn, "geo", "orphan_rows", ["source", "reason", "idpozo", "line", "raw", "load_id"], rows
    )


def load_facts(kind: str, path: str | Path, engine: Engine, *, force: bool = False) -> dict:
    """Load one file: kind is 'production', 'first_production' or 'fracturing'."""
    path = Path(path)
    sha = file_sha256(path)
    with engine.begin() as conn:  # one transaction: all or nothing
        already = _already_loaded(conn, kind, sha)
        if already and not force:
            return {"status": "skipped", "reason": "this exact file was already loaded",
                    "load_id": already}  # fmt: skip
        known = known_idpozo(conn)
        if not known:
            raise RuntimeError("Load the well registry first: geo.well_records is empty.")
        clean = CLEANERS[kind](path, known)
        report = {"file_name": path.name, "file_sha256": sha, **clean.report}
        load_id = _start_run(conn, kind, path.name, sha)
        rows = ({**r, "load_id": load_id} for r in clean.rows)

        if kind == "production":
            conn.exec_driver_sql(
                "CREATE TEMP TABLE stage_production (idpozo bigint, anio smallint, "
                "mes smallint, prod_pet numeric, prod_gas numeric, prod_agua numeric) "
                "ON COMMIT DROP"
            )
            _copy(conn, None, "stage_production", ["idpozo", "anio", "mes", *NUMBERS], rows)
            conn.execute(
                text(
                    """
                    INSERT INTO geo.production_monthly
                      (idpozo, anio, mes, prod_pet, prod_gas, prod_agua, load_id)
                    SELECT idpozo, anio, mes, prod_pet, prod_gas, prod_agua, :load_id
                    FROM stage_production
                    ON CONFLICT (idpozo, anio, mes) DO UPDATE SET
                      prod_pet = EXCLUDED.prod_pet,
                      prod_gas = EXCLUDED.prod_gas,
                      prod_agua = EXCLUDED.prod_agua,
                      load_id = EXCLUDED.load_id
                    """
                ),
                {"load_id": load_id},
            )
        elif kind == "first_production":
            conn.exec_driver_sql(
                "CREATE TEMP TABLE stage_first_production (idpozo bigint, anio smallint, "
                "mes smallint, may_be_truncated boolean) ON COMMIT DROP"
            )
            columns = ["idpozo", "anio", "mes", "may_be_truncated"]
            _copy(conn, None, "stage_first_production", columns, rows)
            conn.execute(
                text(
                    """
                    INSERT INTO geo.first_production
                      (idpozo, anio, mes, may_be_truncated, load_id)
                    SELECT idpozo, anio, mes, may_be_truncated, :load_id
                    FROM stage_first_production
                    ON CONFLICT (idpozo) DO UPDATE SET
                      anio = EXCLUDED.anio,
                      mes = EXCLUDED.mes,
                      may_be_truncated = EXCLUDED.may_be_truncated,
                      load_id = EXCLUDED.load_id
                    """
                ),
                {"load_id": load_id},
            )
        else:  # fracturing: a full snapshot, replaced as a whole
            conn.execute(text("DELETE FROM geo.fracturing"))
            columns = ["idpozo", "anio", "mes", "tipo_terminacion", *MEASURES, "raw", "load_id"]
            _copy(conn, "geo", "fracturing", columns, rows)

        _replace_orphans(conn, kind, clean, load_id)
        _finish_run(conn, load_id, clean, report)
    return {"status": "done", "load_id": load_id, "report": report}


def report_text(report: dict) -> str:
    """The report as readable lines: one fact per line."""
    return "\n".join(f"{key}: {value}" for key, value in report.items())
