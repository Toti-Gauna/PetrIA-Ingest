"""Reading the official CSVs, shared by every loader.

- Encoding and separator are detected and reported, never assumed.
- Everything is read as text; only an EMPTY cell is "missing".
- Big files are read in chunks, so memory stays small (the production file is 150 MB).
- Numbers are parsed strictly: a value we cannot read is counted, never guessed.
"""

from __future__ import annotations

import re
from collections.abc import Iterator
from decimal import Decimal, InvalidOperation
from pathlib import Path

import pandas as pd

CHUNK_ROWS = 100_000
_WHOLE_NUMBER = re.compile(r"^\d+$")
_DOT_NUMBER = re.compile(r"^-?\d+(\.\d+)?$")
_COMMA_NUMBER = re.compile(r"^-?\d+,\d+$")


def detect_encoding(path: str | Path) -> str:
    """UTF-8 (with or without a BOM) if the bytes allow it, otherwise Latin-1."""
    raw = Path(path).read_bytes()
    try:
        raw.decode("utf-8-sig")
    except UnicodeDecodeError:
        return "latin-1"
    return "utf-8-sig" if raw.startswith(b"\xef\xbb\xbf") else "utf-8"


def detect_delimiter(path: str | Path, encoding: str) -> str:
    """The separator used in the header line: comma, semicolon or tab."""
    with open(path, encoding=encoding) as f:
        header = f.readline()
    counts = {d: header.count(d) for d in (",", ";", "\t")}
    best = max(counts, key=counts.get)
    if counts[best] == 0:
        raise ValueError("Could not find a column separator in the header line.")
    return best


def read_header(path: str | Path) -> tuple[list[str], dict]:
    encoding = detect_encoding(path)
    delimiter = detect_delimiter(path, encoding)
    columns = pd.read_csv(path, sep=delimiter, encoding=encoding, nrows=0).columns
    meta = {
        "encoding": encoding,
        "delimiter": {",": "comma", ";": "semicolon", "\t": "tab"}[delimiter],
        "_sep": delimiter,
    }
    return [c.strip() for c in columns], meta


def require_columns(columns: list[str], required: list[str], what: str) -> None:
    missing = [c for c in required if c not in columns]
    if missing:
        raise ValueError(f"The {what} file is missing expected columns {missing}. "
                         "Stopping: never guess.")  # fmt: skip


def read_chunks(path: str | Path, meta: dict) -> Iterator[tuple[int, list[dict]]]:
    """Yield (first_line_number, rows) with every value as text and empty -> None."""
    line = 2  # line 1 is the header
    for chunk in pd.read_csv(
        path,
        sep=meta["_sep"],
        encoding=meta["encoding"],
        dtype=str,
        keep_default_na=False,  # "NA", "null"... stay text
        na_values=[""],  # only an empty cell is missing
        chunksize=CHUNK_ROWS,
    ):
        chunk.columns = [c.strip() for c in chunk.columns]
        rows = chunk.astype(object).where(chunk.notna(), None).to_dict("records")
        yield line, rows
        line += len(rows)


def kind_of_file(path: str | Path) -> str:
    """Which official file is this? Decided by its columns, never by its name."""
    columns, _ = read_header(path)
    cols = set(columns)
    if {"prod_pet", "anio", "mes"} <= cols:
        return "production"
    if {"cantidad_fracturas", "longitud_rama_horizontal_m"} <= cols:
        return "fracturing"
    if cols == {"idpozo", "anio", "mes"}:
        return "first_production"
    if {"sigla", "idpozo", "geojson"} <= cols:
        return "registry"
    return "unknown"


# --- strict parsing -----------------------------------------------------------


def parse_whole(value: str | None) -> int | None:
    """A whole number like '101', or None."""
    if value is None:
        return None
    value = value.strip()
    return int(value) if _WHOLE_NUMBER.match(value) else None


def parse_number(value: str | None) -> tuple[Decimal | None, str]:
    """(number, status). status: 'ok', 'zero', 'negative', 'empty' or 'unreadable'.

    Accepts '12', '12.5', '-3.25' and the decimal comma '12,5'. Anything else is
    'unreadable' and becomes None: we never guess what a strange value meant.
    Units are not converted (they are not verified).
    """
    if value is None or value.strip() == "":
        return None, "empty"
    text = value.strip()
    if _COMMA_NUMBER.match(text):
        text = text.replace(",", ".")
    if not _DOT_NUMBER.match(text):
        return None, "unreadable"
    try:
        number = Decimal(text)
    except InvalidOperation:  # pragma: no cover (the pattern already guards it)
        return None, "unreadable"
    if number == 0:
        return number, "zero"
    return number, "negative" if number < 0 else "ok"


def parse_month(anio: str | None, mes: str | None) -> tuple[int, int] | None:
    """A valid (year, month), or None."""
    year, month = parse_whole(anio), parse_whole(mes)
    if year is None or month is None or not (1900 <= year <= 2100 and 1 <= month <= 12):
        return None
    return year, month
