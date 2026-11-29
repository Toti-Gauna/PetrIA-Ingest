"""Cleaning rules for production, first production and fracturing (no database)."""

import csv
from decimal import Decimal
from pathlib import Path

import pytest

from petria_ingest.csvio import kind_of_file, parse_month, parse_number
from petria_ingest.first_production import clean_first_production
from petria_ingest.fracturing import clean_fracturing
from petria_ingest.production import clean_production

FIX = Path(__file__).parent / "fixtures"
PRODUCTION = FIX / "production_synthetic.csv"
FRACTURING = FIX / "fracturing_synthetic.csv"
FIRST = FIX / "first_production_synthetic.csv"
# What the registry fixture loads: idpozo -> sigla.
KNOWN = {101: "SYN-A-1", 102: "SYN-A-1", 201: "SYN-B-2", 301: "SYN-C-3",
         401: "SYN-D-4", 601: "SYN-F-6", 701: "SYN-G-7"}  # fmt: skip


# --- parsing -------------------------------------------------------------------


@pytest.mark.parametrize(
    "text, expected",
    [
        ("12", (Decimal("12"), "ok")),
        ("12.5", (Decimal("12.5"), "ok")),
        ("12,5", (Decimal("12.5"), "ok")),  # decimal comma
        ("0", (Decimal("0"), "zero")),
        ("-3", (Decimal("-3"), "negative")),
        ("", (None, "empty")),
        (None, (None, "empty")),
        ("abc", (None, "unreadable")),
        ("1.234,5", (None, "unreadable")),  # ambiguous: never guessed
    ],
)
def test_numbers_are_parsed_strictly(text, expected):
    assert parse_number(text) == expected


def test_months_must_be_real():
    assert parse_month("2023", "1") == (2023, 1)
    assert parse_month("2023", "13") is None
    assert parse_month("", "1") is None


def test_each_file_is_recognized_by_its_columns_not_its_name():
    assert kind_of_file(PRODUCTION) == "production"
    assert kind_of_file(FRACTURING) == "fracturing"
    assert kind_of_file(FIRST) == "first_production"
    assert kind_of_file(FIX / "registry_synthetic.csv") == "registry"


def test_a_missing_expected_column_stops_the_cleaning(tmp_path):
    with open(PRODUCTION, encoding="utf-8", newline="") as f:
        rows = list(csv.DictReader(f))
    bad = tmp_path / "no_oil.csv"
    with open(bad, "w", encoding="utf-8", newline="") as f:
        fields = [c for c in rows[0] if c != "prod_pet"]
        w = csv.DictWriter(f, fieldnames=fields, extrasaction="ignore")
        w.writeheader()
        w.writerows(rows)
    with pytest.raises(ValueError, match="prod_pet"):
        clean_production(bad, KNOWN)


# --- production -----------------------------------------------------------------


def test_production_report_counts_every_case():
    r = clean_production(PRODUCTION, KNOWN).report
    assert r["rows_read"] == 8
    assert r["rows_rejected"] == {"bad_idpozo": 0, "bad_month": 1}
    assert r["rejected_lines_sample"]["bad_month"] == [8]
    assert r["duplicate_key_rows"] == 1
    assert r["rows_to_load"] == 5
    assert r["orphan_rows"] == 1 and r["orphan_idpozo"] == 1
    assert r["sigla_differs_from_registry"] == 1
    assert (r["first_month"], r["last_month"]) == (202301, 202302)
    assert r["number_values"]["prod_pet"] == {"ok": 4, "unreadable": 1}
    assert r["number_values"]["prod_agua"] == {"ok": 3, "zero": 1, "empty": 1}


def test_unknown_idpozo_goes_to_quarantine_raw():
    clean = clean_production(PRODUCTION, KNOWN)
    [orphan] = clean.orphans
    assert orphan["idpozo"] == 999 and orphan["reason"] == "unknown_idpozo"
    assert orphan["raw"]["sigla"] == "SYN-X-9"  # kept exactly as published
    assert all(r["idpozo"] != 999 for r in clean.rows)  # and never loaded as a well


def test_numbers_are_never_invented():
    rows = {(r["idpozo"], r["anio"], r["mes"]): r for r in clean_production(PRODUCTION, KNOWN).rows}
    assert rows[(201, 2023, 1)]["prod_pet"] is None  # "abc": not readable, not guessed
    assert rows[(101, 2023, 2)]["prod_agua"] == 0  # a real zero stays zero
    assert rows[(102, 2023, 1)]["prod_pet"] == Decimal("7.25")  # decimal comma read


def test_without_the_registry_orphans_are_not_checked():
    r = clean_production(PRODUCTION, None).report
    assert r["orphan_rows"] == "not checked"


# --- first production -------------------------------------------------------------


def test_first_production_flags_conflicts_truncation_and_orphans():
    clean = clean_first_production(FIRST, KNOWN)
    r = clean.report
    assert r["rows_read"] == 8
    assert r["rows_rejected"]["bad_month"] == 1
    assert r["identical_repeated_rows"] == 1
    assert r["idpozo_with_conflicting_months"] == 1
    assert r["orphan_idpozo"] == 1
    assert r["first_month_2006_01_may_be_truncated"] == 1
    by_id = {row["idpozo"]: row for row in clean.rows}
    assert set(by_id) == {101, 102, 201}  # 301 conflicts, 999 unknown, 401 bad month
    assert by_id[101]["may_be_truncated"] is True
    reasons = sorted(o["reason"] for o in clean.orphans)
    assert reasons == ["conflicting_duplicate", "conflicting_duplicate", "unknown_idpozo"]


# --- fracturing -------------------------------------------------------------------


def test_fracturing_keeps_several_operations_per_well():
    clean = clean_fracturing(FRACTURING, KNOWN)
    ops_101 = [r for r in clean.rows if r["idpozo"] == 101]
    assert len(ops_101) == 2  # one well, two operations: two rows
    assert clean.report["wells_with_several_operations"] == 1


def test_fracturing_counts_suspicious_zeros_without_changing_them():
    clean = clean_fracturing(FRACTURING, KNOWN)
    r = clean.report
    assert r["zero_or_empty_lateral_with_stages"] == 1
    [op_201] = [row for row in clean.rows if row["idpozo"] == 201]
    assert op_201["longitud_rama_horizontal_m"] == 0  # kept as published


def test_fracturing_quarantine_rejects_and_rows_without_month():
    clean = clean_fracturing(FRACTURING, KNOWN)
    r = clean.report
    assert r["rows_read"] == 6
    assert r["rows_rejected_bad_idpozo"] == 1
    assert r["orphan_idpozo"] == 1
    assert r["rows_without_a_valid_month"] == 1
    assert r["operations_to_load"] == 4
    [no_month] = [row for row in clean.rows if row["idpozo"] == 102]
    assert no_month["anio"] is None
    assert '"fecha_inicio_synthetic"' in no_month["raw"]  # the whole row is kept
