"""Turn whatever the user passed into a DuckDB view.

Supported:
  path/to/file.csv | .tsv | .txt   (also .gz / .zst compressed)
  path/to/file.parquet, or a glob such as "data/*.parquet"
  path/to/file.json | .jsonl | .ndjson
  path/to/db.sqlite::table | db.sqlite3::table | db.db::table
  path/to/db.duckdb::table
  REV:path, for example main:data/users.csv or HEAD~1:data/users.csv (read with `git show`)
  pandas / polars DataFrames and Arrow tables (Python API)
"""

from __future__ import annotations

import os
import re
import subprocess
import tempfile
from dataclasses import dataclass
from pathlib import Path
from typing import Any

import duckdb

SQLITE_EXT = {".sqlite", ".sqlite3", ".db"}
CSV_EXT = {".csv", ".tsv", ".txt", ".tab"}
JSON_EXT = {".json", ".jsonl", ".ndjson"}
COMPRESSED = {".gz", ".zst"}
_DRIVE = re.compile(r"^[A-Za-z]:[\\/]")


class SourceError(ValueError):
    """The input could not be read."""


def q(name: str) -> str:
    """Quote an identifier for DuckDB."""
    return '"' + name.replace('"', '""') + '"'


def lit(value: str) -> str:
    """Quote a string literal for DuckDB."""
    return "'" + value.replace("'", "''") + "'"


@dataclass
class Loaded:
    label: str
    kind: str
    temp: Path | None = None  # a temporary file to delete afterwards (git sources)


def _suffixes(path: str) -> tuple[str, str]:
    """(real extension, compression) for a path such as data.csv.gz -> ('.csv', '.gz')."""
    p = Path(path.lower())
    ext = p.suffix
    if ext in COMPRESSED:
        return Path(p.stem).suffix, ext
    return ext, ""


def _git_show(spec: str) -> Path:
    rev, _, path = spec.partition(":")
    try:
        data = subprocess.run(
            ["git", "show", f"{rev}:{path}"], capture_output=True, check=True, timeout=120
        ).stdout
    except FileNotFoundError as e:
        raise SourceError("git is not installed, so a REV:path source cannot be read") from e
    except subprocess.CalledProcessError as e:
        msg = e.stderr.decode(errors="replace").strip().splitlines()
        raise SourceError(f"git could not read {spec!r}: {msg[-1] if msg else 'unknown error'}") from e
    suffix = "".join(Path(path).suffixes[-2:]) or ".csv"
    fd, tmp = tempfile.mkstemp(prefix="rowdelta-", suffix=suffix)
    with os.fdopen(fd, "wb") as f:
        f.write(data)
    return Path(tmp)


def looks_like_git(spec: str) -> bool:
    if "::" in spec or "://" in spec or _DRIVE.match(spec) or os.path.exists(spec):
        return False
    rev, sep, path = spec.partition(":")
    return bool(sep and rev and path and not rev.startswith(("/", ".")))


def file_select(path: str, full_scan: bool = False) -> tuple[str, str]:
    """(SELECT statement, kind) reading a file. Raises SourceError for unknown types."""
    ext, _comp = _suffixes(path)  # DuckDB detects .gz / .zst compression itself
    has_glob = any(ch in path for ch in "*?[")
    if not has_glob and not os.path.exists(path):
        raise SourceError(f"file not found: {path}")
    if ext == ".parquet":
        return f"SELECT * FROM read_parquet({lit(path)}, union_by_name = true)", "parquet"
    if ext in CSV_EXT:
        opts = ["header = true"] + (["sample_size = -1"] if full_scan else [])
        if ext in {".tsv", ".tab"}:
            opts.append("delim = '\\t'")
        return f"SELECT * FROM read_csv({lit(path)}, {', '.join(opts)})", "csv"
    if ext in JSON_EXT:
        fmt = "newline_delimited" if ext in {".jsonl", ".ndjson"} else "auto"
        return f"SELECT * FROM read_json({lit(path)}, format = {lit(fmt)})", "json"
    raise SourceError(
        f"don't know how to read {path!r}. Use .csv, .tsv, .parquet, .json or .jsonl, "
        "or db.sqlite::table / db.duckdb::table"
    )


def register(
    con: duckdb.DuckDBPyConnection, view: str, source: Any, label: str | None = None, full_scan: bool = False
) -> Loaded:
    """Create a view called `view` over `source` and say what it was."""
    if not isinstance(source, (str, Path)):
        # DataFrames and Arrow tables: DuckDB reads these directly.
        try:
            con.register(f"{view}_obj", source)
        except Exception as e:  # duckdb raises several types here
            # Older DuckDB cannot scan non-contiguous pandas data (e.g. df.iloc[::-1]); a copy can be.
            copy = getattr(source, "copy", None)
            try:
                if not callable(copy):
                    raise
                con.register(f"{view}_obj", copy())
            except Exception:
                raise SourceError(f"can't read a {type(source).__name__} object: {e}") from e
        con.execute(f"CREATE OR REPLACE TEMP VIEW {q(view)} AS SELECT * FROM {q(view + '_obj')}")
        return Loaded(label or type(source).__name__, "dataframe")

    spec = str(source)
    temp: Path | None = None
    kind_prefix = ""
    if isinstance(source, str) and looks_like_git(spec):
        temp = _git_show(spec)
        path, kind_prefix = str(temp), "git "
    else:
        path = spec

    if "::" in path:
        db, _, table = path.rpartition("::")
        if not os.path.exists(db):
            raise SourceError(f"database file not found: {db}")
        ext = Path(db).suffix.lower()
        alias = f"{view}_db"
        if ext in SQLITE_EXT:
            try:
                con.execute(f"ATTACH {lit(db)} AS {q(alias)} (TYPE sqlite, READ_ONLY)")
            except duckdb.Error as e:
                raise SourceError(
                    f"could not open SQLite file {db}. DuckDB's sqlite extension is needed; it downloads "
                    f"automatically on first use, so check your internet connection. ({e})"
                ) from e
            kind = "sqlite"
        else:
            con.execute(f"ATTACH {lit(db)} AS {q(alias)} (READ_ONLY)")
            kind = "duckdb"
        try:
            con.execute(f"CREATE OR REPLACE TEMP VIEW {q(view)} AS SELECT * FROM {q(alias)}.{q(table)}")
        except duckdb.Error as e:
            raise SourceError(f"table {table!r} not found in {db}") from e
        return Loaded(label or spec, kind_prefix + kind, temp)

    select, kind = file_select(path, full_scan)
    try:
        con.execute(f"CREATE OR REPLACE TEMP VIEW {q(view)} AS {select}")
        con.execute(f"SELECT * FROM {q(view)} LIMIT 0")
    except duckdb.Error as e:
        raise SourceError(f"could not read {spec}: {str(e).splitlines()[0]}") from e
    return Loaded(label or spec, kind_prefix + kind, temp)
