"""Loading production, first production and fracturing into a real Postgres."""

from pathlib import Path

import pytest
from sqlalchemy import text
from sqlalchemy.exc import DBAPIError

from petria_ingest.load import load_registry
from petria_ingest.load_facts import inspect_facts, load_facts

from .conftest import needs_db

pytestmark = needs_db

FIX = Path(__file__).parent / "fixtures"
REGISTRY = FIX / "registry_synthetic.csv"
FILES = {
    "production": FIX / "production_synthetic.csv",
    "first_production": FIX / "first_production_synthetic.csv",
    "fracturing": FIX / "fracturing_synthetic.csv",
}


def _count(engine, sql: str) -> int:
    with engine.connect() as c:
        return c.execute(text(sql)).scalar()


@pytest.fixture
def with_registry(empty_geo):
    load_registry(REGISTRY, empty_geo)
    return empty_geo


def test_facts_need_the_registry_first(empty_geo):
    with pytest.raises(RuntimeError, match="registry first"):
        load_facts("production", FILES["production"], empty_geo)


def test_all_three_files_load_with_their_orphans_in_quarantine(with_registry):
    for kind, path in FILES.items():
        assert load_facts(kind, path, with_registry)["status"] == "done"
    e = with_registry
    assert _count(e, "SELECT count(*) FROM geo.production_monthly") == 5
    assert _count(e, "SELECT count(*) FROM geo.first_production") == 3
    assert _count(e, "SELECT count(*) FROM geo.fracturing") == 4
    with e.connect() as c:  # always close: an open transaction blocks the next TRUNCATE
        orphans = dict(
            c.execute(text("SELECT source, count(*) FROM geo.orphan_rows GROUP BY 1")).all()
        )
    assert orphans == {"production": 1, "first_production": 3, "fracturing": 1}


def test_loading_the_same_files_twice_changes_nothing(with_registry):
    for kind, path in FILES.items():
        load_facts(kind, path, with_registry)
    for kind, path in FILES.items():
        assert load_facts(kind, path, with_registry)["status"] == "skipped"
    for kind, path in FILES.items():  # forced: rows are updated or replaced, never doubled
        assert load_facts(kind, path, with_registry, force=True)["status"] == "done"
    e = with_registry
    assert _count(e, "SELECT count(*) FROM geo.production_monthly") == 5
    assert _count(e, "SELECT count(*) FROM geo.first_production") == 3
    assert _count(e, "SELECT count(*) FROM geo.fracturing") == 4
    assert _count(e, "SELECT count(*) FROM geo.orphan_rows") == 5


def test_each_fracturing_operation_has_its_own_number(with_registry):
    load_facts("fracturing", FILES["fracturing"], with_registry)
    e = with_registry
    assert _count(e, "SELECT count(DISTINCT op_id) FROM geo.fracturing WHERE idpozo = 101") == 2


def test_the_first_production_truncation_flag_is_stored(with_registry):
    load_facts("first_production", FILES["first_production"], with_registry)
    flag = "SELECT may_be_truncated FROM geo.first_production WHERE idpozo = 101"
    assert _count(with_registry, flag) is True


def test_inspect_writes_nothing_and_checks_orphans(with_registry):
    report = inspect_facts("production", FILES["production"], with_registry)
    assert report["orphan_idpozo"] == 1
    assert _count(with_registry, "SELECT count(*) FROM geo.production_monthly") == 0


def test_readers_can_read_the_new_tables_but_never_write(with_registry, ml_engine):
    for kind, path in FILES.items():
        load_facts(kind, path, with_registry)
    reads = [
        "SELECT count(*) FROM geo.production_monthly",
        "SELECT count(*) FROM geo.first_production",
        "SELECT count(*) FROM geo.fracturing",
        "SELECT count(*) FROM geo.orphan_rows",
    ]
    with ml_engine.connect() as c:
        for query in reads:
            assert c.execute(text(query)).scalar() >= 1
    with ml_engine.connect() as c, pytest.raises(DBAPIError) as err:
        c.execute(text("DELETE FROM geo.production_monthly"))
    assert err.value.orig.sqlstate == "42501"
