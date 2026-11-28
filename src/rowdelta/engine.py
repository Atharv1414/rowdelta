"""The diff itself. Everything heavy happens inside DuckDB; Python only builds SQL and reads small results.

How a keyed diff works
----------------------
1. Both sides are loaded into temp tables (`a`, `b`), filtered by --where if given.
2. Rows with an empty key, and keys that appear more than once on either side, are counted and set aside:
   they cannot be matched one-to-one.
3. One FULL OUTER JOIN on the key gives every key a status: added, removed, changed or same. For each
   compared column a boolean flag says whether that column differs, using NULL-safe comparison and the
   chosen tolerance and text normalisation.
4. Counts and per-column totals come from that one table; samples join back to `a` and `b` for values.

A keyless diff treats each side as a multiset of whole rows and compares row counts per distinct row.
"""

from __future__ import annotations

import contextlib
import re
import tempfile
import time
from dataclasses import asdict, dataclass, field
from pathlib import Path
from typing import Any

import duckdb

from rowdelta.model import ColumnType, DiffResult, Duplicates, RowSample, SchemaDiff, SourceInfo
from rowdelta.sources import Loaded, SourceError, lit, q, register

_NUMERIC = re.compile(
    r"^(TINYINT|SMALLINT|INTEGER|BIGINT|HUGEINT|UTINYINT|USMALLINT|UINTEGER|UBIGINT|UHUGEINT|FLOAT|REAL|DOUBLE|DECIMAL.*)$"
)
_TEXT = {"VARCHAR"}


class DiffError(ValueError):
    """The comparison could not be run as asked (bad key, unknown column, unreadable file...)."""


@dataclass(frozen=True)
class Options:
    key: tuple[str, ...] = ()
    keyless: bool = False
    columns: tuple[str, ...] | None = None  # compare only these (plus the key)
    ignore: tuple[str, ...] = ()
    atol: float = 0.0
    rtol: float = 0.0
    ignore_case: bool = False
    trim: bool = False
    where: str | None = None
    sample: int = 10
    a_label: str | None = None
    b_label: str | None = None
    extra: dict[str, Any] = field(default_factory=dict)


def _is_numeric(t: str) -> bool:
    return bool(_NUMERIC.match(t.upper()))


def family(t: str) -> str:
    """Broad type family. Width-only differences (INTEGER vs BIGINT, FLOAT vs DOUBLE) are not schema changes."""
    u = t.upper()
    if re.match(r"^U?(TINYINT|SMALLINT|INTEGER|BIGINT|HUGEINT)$", u):
        return "integer"
    if u in {"FLOAT", "REAL", "DOUBLE"}:
        return "float"
    if u.startswith("DECIMAL"):
        return "decimal"
    if u.startswith("TIMESTAMP"):
        return "timestamp"
    return u


def _split(names: str | list[str] | tuple[str, ...] | None) -> tuple[str, ...]:
    if names is None:
        return ()
    if isinstance(names, str):
        names = [names]
    out: list[str] = []
    for n in names:
        out.extend(p.strip() for p in n.split(",") if p.strip())
    return tuple(out)


def _resolve(name: str, available: tuple[str, ...], what: str) -> str:
    """Match a column name exactly, else case-insensitively; give a helpful error otherwise."""
    if name in available:
        return name
    folded = [c for c in available if c.lower() == name.lower()]
    if len(folded) == 1:
        return folded[0]
    hint = ", ".join(available[:12]) + (" …" if len(available) > 12 else "")
    raise DiffError(f"{what} column {name!r} not found. Columns are: {hint}")


class Diff:
    """A finished comparison. Holds the DuckDB connection so the full set of changed rows can be exported.

    Use as a context manager, or call close() when done.
    """

    def __init__(
        self, con: duckdb.DuckDBPyConnection, result: DiffResult, join: dict[str, Any], temps: list[Path]
    ):
        self.result = result
        self._con = con
        self._join = join
        self._temps = temps

    # Convenience pass-throughs so `diff.added` etc. read naturally.
    def __getattr__(self, name: str) -> Any:
        return getattr(self.result, name)

    def __enter__(self) -> Diff:
        return self

    def __exit__(self, *exc: object) -> None:
        self.close()

    def close(self) -> None:
        with contextlib.suppress(Exception):
            self._con.close()
        for t in self._temps:
            with contextlib.suppress(OSError):
                t.unlink()
        self._temps = []

    def export(self, path: str | Path, include_unchanged: bool = False) -> int:
        """Write every added, removed and changed row (with before and after values) to CSV, Parquet or JSON.

        Returns the number of rows written.
        """
        if self.result.keyless:
            sql = self._join["keyless_export"]
        else:
            sql = self._join["export"]
            if not include_unchanged:
                sql = f"SELECT * FROM ({sql}) WHERE status <> 'same'"
        ext = Path(path).suffix.lower()
        fmt = {".parquet": "parquet", ".csv": "csv", ".json": "json", ".jsonl": "json"}.get(ext)
        if not fmt:
            raise DiffError("export to .csv, .parquet or .json")
        opts = (
            "FORMAT parquet"
            if fmt == "parquet"
            else ("FORMAT csv, HEADER true" if fmt == "csv" else "FORMAT json")
        )
        self._con.execute(f"COPY ({sql}) TO {lit(str(path))} ({opts})")
        n = self._con.execute(f"SELECT count(*) FROM ({sql})").fetchone()
        return int(n[0]) if n else 0

    def rows(self, status: str | None = None, limit: int | None = None) -> list[dict[str, Any]]:
        """Changed rows as dictionaries, optionally filtered by status (added, removed, changed)."""
        sql = self._join["keyless_export"] if self.result.keyless else self._join["export"]
        where = " WHERE status <> 'same'" if status is None else f" WHERE status = {lit(status)}"
        sql = f"SELECT * FROM ({sql}){where}" + (f" LIMIT {int(limit)}" if limit else "")
        cur = self._con.execute(sql)
        cols = [d[0] for d in cur.description]
        return [dict(zip(cols, r)) for r in cur.fetchall()]


def compare(
    a: Any,
    b: Any,
    key: str | list[str] | tuple[str, ...] | None = None,
    *,
    keyless: bool = False,
    columns: str | list[str] | None = None,
    ignore: str | list[str] | None = None,
    atol: float = 0.0,
    rtol: float = 0.0,
    ignore_case: bool = False,
    trim: bool = False,
    where: str | None = None,
    sample: int = 10,
    a_label: str | None = None,
    b_label: str | None = None,
    memory_limit: str | None = None,
) -> Diff:
    """Compare two tables. `a` is the "before" side and `b` the "after" side.

    a, b: a file path (CSV, TSV, Parquet, JSON/JSONL, optionally .gz), ``db.sqlite::table``,
          ``db.duckdb::table``, ``REV:path`` for a file at a git revision, or a pandas/polars
          DataFrame or Arrow table.
    key: column name(s) that identify a row. Required unless keyless=True.
    """
    opts = Options(
        key=_split(key),
        keyless=keyless,
        columns=_split(columns) or None,
        ignore=_split(ignore),
        atol=float(atol),
        rtol=float(rtol),
        ignore_case=ignore_case,
        trim=trim,
        where=where,
        sample=max(0, int(sample)),
        a_label=a_label,
        b_label=b_label,
    )
    if opts.atol < 0 or opts.rtol < 0:
        raise DiffError("tolerances must not be negative")
    if keyless and opts.key:
        raise DiffError("use either a key or keyless, not both")
    if keyless and (opts.atol or opts.rtol):
        raise DiffError("numeric tolerance needs a key: without one, rows can only match exactly")

    con = duckdb.connect()
    tmpdir = Path(tempfile.gettempdir()) / "rowdelta-spill"
    con.execute(f"SET temp_directory = {lit(str(tmpdir))}")
    if memory_limit:
        con.execute(f"SET memory_limit = {lit(memory_limit)}")
    temps: list[Path] = []
    try:
        started = time.perf_counter()
        la = _load(con, "a", a, opts.a_label, opts.where, temps)
        lb = _load(con, "b", b, opts.b_label, opts.where, temps)
        result, join = _run(con, la, lb, opts, started)
        return Diff(con, result, join, temps)
    except SourceError as e:
        _cleanup(con, temps)
        raise DiffError(str(e)) from e
    except Exception:
        _cleanup(con, temps)
        raise


def _cleanup(con: duckdb.DuckDBPyConnection, temps: list[Path]) -> None:
    with contextlib.suppress(Exception):
        con.close()
    for t in temps:
        with contextlib.suppress(OSError):
            t.unlink()


def _load(
    con: duckdb.DuckDBPyConnection,
    name: str,
    source: Any,
    label: str | None,
    where: str | None,
    temps: list[Path],
) -> Loaded:
    loaded = register(con, f"src_{name}", source, label)
    if loaded.temp:
        temps.append(loaded.temp)
    filt = f" WHERE {where}" if where else ""
    try:
        try:
            con.execute(f"CREATE TEMP TABLE {name} AS SELECT * FROM src_{name}{filt}")
        except duckdb.Error as e:
            # DuckDB guesses CSV column types from a sample. If a later row breaks the guess,
            # read again with every row scanned for types.
            if not loaded.kind.endswith("csv") or "conver" not in str(e).lower():
                raise
            register(con, f"src_{name}", loaded.temp or source, loaded.label, full_scan=True)
            con.execute(f"CREATE TEMP TABLE {name} AS SELECT * FROM src_{name}{filt}")
    except duckdb.Error as e:
        first = str(e).splitlines()[0]
        if where:
            raise DiffError(f"could not apply --where to {loaded.label}: {first}") from e
        raise DiffError(f"could not read {loaded.label}: {first}") from e
    return loaded


def _columns(con: duckdb.DuckDBPyConnection, table: str) -> tuple[ColumnType, ...]:
    rows = con.execute(f"DESCRIBE {table}").fetchall()
    return tuple(ColumnType(r[0], str(r[1])) for r in rows)


def _scalar(con: duckdb.DuckDBPyConnection, sql: str) -> int:
    row = con.execute(sql).fetchone()
    return int(row[0] or 0) if row else 0


def suggest_keys(
    con: duckdb.DuckDBPyConnection, table: str, cols: tuple[str, ...], limit: int = 3
) -> list[str]:
    """Columns that are unique and never empty: likely keys. Checks the first 25 columns."""
    picks: list[str] = []
    total = _scalar(con, f"SELECT count(*) FROM {table}")
    if total == 0:
        return picks
    keyish = re.compile(r"(^id$|_id$|^key$|_key$|uuid|guid|code$|^sku$)", re.I)
    ordered = sorted(cols[:25], key=lambda c: (not keyish.search(c), cols.index(c)))
    for c in ordered:
        n = con.execute(f"SELECT count(DISTINCT {q(c)}), count({q(c)}) FROM {table}").fetchone()
        if n and n[0] == total and n[1] == total:
            picks.append(c)
            if len(picks) == limit:
                break
    return picks


def _norm(expr: str, t: str, opts: Options) -> str:
    if t.upper() in _TEXT:
        if opts.trim:
            expr = f"trim({expr})"
        if opts.ignore_case:
            expr = f"lower({expr})"
    return expr


def _differs(col: str, ta: str, tb: str, opts: Options) -> str:
    """SQL that is true when column `col` differs between a and b for a matched key (NULL-safe)."""
    a, b = f"a.{q(col)}", f"b.{q(col)}"
    if _is_numeric(ta) and _is_numeric(tb):
        if opts.atol or opts.rtol:
            da, db = f"{a}::DOUBLE", f"{b}::DOUBLE"
            close = f"abs({da} - {db}) <= {opts.atol!r} + {opts.rtol!r} * abs({db})"
            return (
                f"NOT (({a} IS NULL AND {b} IS NULL) OR "
                f"({a} IS NOT NULL AND {b} IS NOT NULL AND ({close} OR {da} = {db})))"
            )
        if ta.upper() != tb.upper():
            return f"{a}::DOUBLE IS DISTINCT FROM {b}::DOUBLE"
        return f"{a} IS DISTINCT FROM {b}"
    if ta.upper() != tb.upper():
        ea, eb = (
            _norm(f"CAST({a} AS VARCHAR)", "VARCHAR", opts),
            _norm(f"CAST({b} AS VARCHAR)", "VARCHAR", opts),
        )
        return f"{ea} IS DISTINCT FROM {eb}"
    return f"{_norm(a, ta, opts)} IS DISTINCT FROM {_norm(b, tb, opts)}"


def _key_expr(side: str, col: str, ta: str, tb: str) -> str:
    """Key expression for joining: cast to text when the two sides disagree on the type."""
    e = f"{side}.{q(col)}"
    if ta.upper() == tb.upper():
        return e
    if _is_numeric(ta) and _is_numeric(tb):
        return f"CAST({e} AS DOUBLE)"
    return f"CAST({e} AS VARCHAR)"


def _run(
    con: duckdb.DuckDBPyConnection, la: Loaded, lb: Loaded, opts: Options, started: float
) -> tuple[DiffResult, dict[str, Any]]:
    cols_a, cols_b = _columns(con, "a"), _columns(con, "b")
    rows_a, rows_b = _scalar(con, "SELECT count(*) FROM a"), _scalar(con, "SELECT count(*) FROM b")
    info_a = SourceInfo(la.label, la.kind, rows_a, cols_a)
    info_b = SourceInfo(lb.label, lb.kind, rows_b, cols_b)
    names_a, names_b = info_a.column_names, info_b.column_names
    type_a = {c.name: c.type for c in cols_a}
    type_b = {c.name: c.type for c in cols_b}

    # Match column names across sides case-insensitively when there is no exact match.
    b_by_lower = {n.lower(): n for n in names_b}
    pairs: dict[str, str] = {}  # name in a -> name in b
    for n in names_a:
        if n in type_b:
            pairs[n] = n
        elif n.lower() in b_by_lower and b_by_lower[n.lower()] not in names_a:
            pairs[n] = b_by_lower[n.lower()]
    matched_b = set(pairs.values())
    schema = SchemaDiff(
        only_in_a=tuple(c for c in cols_a if c.name not in pairs),
        only_in_b=tuple(c for c in cols_b if c.name not in matched_b),
        type_changes=tuple(
            (n, type_a[n], type_b[pairs[n]]) for n in pairs if family(type_a[n]) != family(type_b[pairs[n]])
        ),
    )
    if not pairs:
        raise DiffError(f"{info_a.label} and {info_b.label} have no columns in common")

    common = tuple(pairs)
    ignore = {_resolve(c, common, "--ignore") for c in opts.ignore}
    key = tuple(_resolve(k, common, "key") for k in opts.key)
    if opts.columns:
        wanted = [_resolve(c, common, "--columns") for c in opts.columns]
        compared = tuple(c for c in wanted if c not in key and c not in ignore)
    else:
        compared = tuple(c for c in common if c not in key and c not in ignore)

    # Rename b's columns to a's spelling so SQL can treat them as the same name.
    if any(pairs[n] != n for n in common):
        sel = ", ".join(f"{q(pairs[n])} AS {q(n)}" for n in common)
        con.execute(f"CREATE OR REPLACE TEMP TABLE b AS SELECT {sel} FROM b")
        type_b = {n: type_b[pairs[n]] for n in common}

    options = {k: v for k, v in asdict(opts).items() if k not in {"extra"}}
    if opts.keyless:
        return _run_keyless(con, info_a, info_b, schema, compared, type_a, type_b, opts, options, started)

    if not key:
        hint = suggest_keys(con, "a", common)
        tip = f" Columns that look like keys: {', '.join(hint)}." if hint else ""
        raise DiffError(f"pass --key COLUMN (one or more), or --keyless to compare whole rows.{tip}")

    ka = {k: _key_expr("a", k, type_a[k], type_b[k]) for k in key}
    kb = {k: _key_expr("b", k, type_a[k], type_b[k]) for k in key}
    knull_a = " OR ".join(f"{q(k)} IS NULL" for k in key)
    kcols = ", ".join(q(k) for k in key)

    null_a = _scalar(con, f"SELECT count(*) FROM a WHERE {knull_a}")
    null_b = _scalar(con, f"SELECT count(*) FROM b WHERE {knull_a}")

    # Keys duplicated on either side (compared as text, so mixed key types still line up).
    ktxt = ", ".join(f"CAST({q(k)} AS VARCHAR) AS {q(k)}" for k in key)
    con.execute(f"""
        CREATE TEMP TABLE dup_a AS SELECT {ktxt}, count(*) AS __rd_n FROM a WHERE NOT ({knull_a})
        GROUP BY ALL HAVING count(*) > 1""")
    con.execute(f"""
        CREATE TEMP TABLE dup_b AS SELECT {ktxt}, count(*) AS __rd_n FROM b WHERE NOT ({knull_a})
        GROUP BY ALL HAVING count(*) > 1""")
    dup_a, dup_b = _scalar(con, "SELECT count(*) FROM dup_a"), _scalar(con, "SELECT count(*) FROM dup_b")
    dup_sample: tuple[dict[str, Any], ...] = ()
    if dup_a or dup_b:
        con.execute(
            f"CREATE TEMP TABLE dup_keys AS SELECT {kcols} FROM dup_a UNION SELECT {kcols} FROM dup_b"
        )
        cur = con.execute(f"""
            SELECT d.*, coalesce(x.__rd_n, 1) AS in_a, coalesce(y.__rd_n, 1) AS in_b FROM dup_keys d
            LEFT JOIN dup_a x USING ({kcols}) LEFT JOIN dup_b y USING ({kcols})
            ORDER BY ALL LIMIT {max(opts.sample, 1)}""")
        names = [c[0] for c in cur.description]
        dup_sample = tuple(dict(zip(names, r)) for r in cur.fetchall())
        anti = " ANTI JOIN dup_keys dk ON " + " AND ".join(
            f"CAST(t.{q(k)} AS VARCHAR) = dk.{q(k)}" for k in key
        )
    else:
        anti = ""
    tnull = " OR ".join(f"t.{q(k)} IS NULL" for k in key)
    for side, nulls in (("a", null_a), ("b", null_b)):
        if anti or nulls:
            con.execute(f"CREATE TEMP TABLE {side}c AS SELECT t.* FROM {side} t{anti} WHERE NOT ({tnull})")
        else:  # nothing to leave out: avoid copying the table
            con.execute(f"CREATE TEMP VIEW {side}c AS SELECT * FROM {side}")

    on = " AND ".join(f"{ka[k]} = {kb[k]}" for k in key)
    flags = [
        f"({_differs(c, type_a[c], type_b[c], opts)}) AS {q('__chg_' + str(i))}"
        for i, c in enumerate(compared)
    ]
    any_chg = " OR ".join(f"{q('__chg_' + str(i))}" for i in range(len(compared))) or "false"
    out_keys = ", ".join(f"coalesce({ka[k]}, {kb[k]}) AS {q(k)}" for k in key)
    con.execute(f"""
        CREATE TEMP TABLE d AS
        SELECT *,
          CASE WHEN __in_a IS NULL THEN 'added' WHEN __in_b IS NULL THEN 'removed'
               WHEN coalesce({any_chg}, false) THEN 'changed' ELSE 'same' END AS __status
        FROM (
          SELECT {out_keys},
                 a.__rd_in AS __in_a, b.__rd_in AS __in_b
                 {"".join(", " + f for f in flags)}
          FROM (SELECT *, true AS __rd_in FROM ac) a
          FULL OUTER JOIN (SELECT *, true AS __rd_in FROM bc) b ON {on}
        )""")

    counts = dict(con.execute("SELECT __status, count(*) FROM d GROUP BY 1").fetchall())
    col_changes: dict[str, int] = {}
    if compared:
        sums = ", ".join(
            f"sum(CASE WHEN {q('__chg_' + str(i))} THEN 1 ELSE 0 END)" for i in range(len(compared))
        )
        row = con.execute(f"SELECT {sums} FROM d WHERE __status = 'changed'").fetchone() or ()
        col_changes = {c: int(v or 0) for c, v in zip(compared, row)}
        col_changes = dict(sorted(((c, n) for c, n in col_changes.items() if n), key=lambda x: (-x[1], x[0])))

    # Join conditions from the diff table back to each side, for samples and export.
    def back(alias: str) -> str:
        return " AND ".join(f"{_key_expr(alias, k, type_a[k], type_b[k])} = d.{q(k)}" for k in key)

    da, db = back("a"), back("b")
    order = ", ".join(f"d.{q(k)}" for k in key)
    samples = _samples(con, key, compared, opts.sample, back)

    before_after = ", ".join(
        f"a.{q(c)} AS {q(c + '_before')}, b.{q(c)} AS {q(c + '_after')}" for c in compared
    )
    # concat_ws skips NULLs, so this lists only the columns that changed.
    changed_list = ", ".join(
        f"CASE WHEN d.{q('__chg_' + str(i))} THEN {lit(c)} END" for i, c in enumerate(compared)
    )
    changed_cols = f"concat_ws(',', {changed_list})" if compared else "NULL"
    export = f"""
        SELECT d.__status AS status, {", ".join(f"d.{q(k)}" for k in key)},
               CASE WHEN d.__status = 'changed' THEN {changed_cols} END AS changed_columns
               {(", " + before_after) if compared else ""}
        FROM d LEFT JOIN ac a ON {da} LEFT JOIN bc b ON {db}
        ORDER BY CASE d.__status WHEN 'removed' THEN 1 WHEN 'added' THEN 2 WHEN 'changed' THEN 3 ELSE 4 END, {order}"""

    result = DiffResult(
        a=info_a,
        b=info_b,
        key=key,
        keyless=False,
        schema=schema,
        compared_columns=compared,
        added=int(counts.get("added", 0)),
        removed=int(counts.get("removed", 0)),
        changed=int(counts.get("changed", 0)),
        unchanged=int(counts.get("same", 0)),
        column_changes=col_changes,
        duplicates=Duplicates(dup_a, dup_b, dup_sample),
        null_keys=(null_a, null_b),
        samples=samples,
        elapsed=time.perf_counter() - started,
        options=options,
    )
    return result, {"export": export}


def _samples(
    con: duckdb.DuckDBPyConnection, key: tuple[str, ...], compared: tuple[str, ...], n: int, back: Any
) -> dict[str, tuple[RowSample, ...]]:
    """Up to n example rows per status, in key order. `back(alias)` joins the diff table `d` to a side."""
    out: dict[str, tuple[RowSample, ...]] = {"added": (), "removed": (), "changed": ()}
    if n == 0:
        return out
    kc = len(key)
    order_plain = ", ".join(q(k) for k in key)
    order_d = ", ".join(f"d.{q(k)}" for k in key)
    keys_d = ", ".join(f"d.{q(k)}" for k in key)
    vals = ", ".join(f"x.{q(c)}" for c in compared)
    for status, side in (("added", "bc"), ("removed", "ac")):
        cur = con.execute(f"""
            SELECT {keys_d}{", " + vals if compared else ""}
            FROM (SELECT * FROM d WHERE __status = {lit(status)} ORDER BY {order_plain} LIMIT {n}) d
            JOIN {side} x ON {back("x")}
            ORDER BY {order_d}""")
        out[status] = tuple(
            RowSample(status, dict(zip(key, r[:kc])), dict(zip(compared, r[kc:])))  # type: ignore[arg-type]
            for r in cur.fetchall()
        )
    if compared:
        flags = ", ".join(f"d.{q('__chg_' + str(i))}" for i in range(len(compared)))
        pairs = ", ".join(f"a.{q(c)}, b.{q(c)}" for c in compared)
        cur = con.execute(f"""
            SELECT {keys_d}, {flags}, {pairs}
            FROM (SELECT * FROM d WHERE __status = 'changed' ORDER BY {order_plain} LIMIT {n}) d
            JOIN ac a ON {back("a")} JOIN bc b ON {back("b")}
            ORDER BY {order_d}""")
        m = len(compared)
        changed: list[RowSample] = []
        for r in cur.fetchall():
            fl, vs = r[kc : kc + m], r[kc + m :]
            ch = {c: (vs[2 * i], vs[2 * i + 1]) for i, c in enumerate(compared) if fl[i]}
            changed.append(RowSample("changed", dict(zip(key, r[:kc])), changes=ch))
        out["changed"] = tuple(changed)
    return out


def _run_keyless(
    con: duckdb.DuckDBPyConnection,
    info_a: SourceInfo,
    info_b: SourceInfo,
    schema: SchemaDiff,
    compared: tuple[str, ...],
    type_a: dict[str, str],
    type_b: dict[str, str],
    opts: Options,
    options: dict[str, Any],
    started: float,
) -> tuple[DiffResult, dict[str, Any]]:
    if not compared:
        raise DiffError("no columns left to compare")

    def expr(side: str, c: str) -> str:
        ta, tb = type_a[c], type_b[c]
        if ta.upper() == tb.upper():
            return _norm(q(c), ta, opts)
        if _is_numeric(ta) and _is_numeric(tb):
            return f"CAST({q(c)} AS DOUBLE)"
        return _norm(f"CAST({q(c)} AS VARCHAR)", "VARCHAR", opts)

    sel_a = ", ".join(f"{expr('a', c)} AS {q(c)}" for c in compared)
    sel_b = ", ".join(f"{expr('b', c)} AS {q(c)}" for c in compared)
    on = " AND ".join(f"x.{q(c)} IS NOT DISTINCT FROM y.{q(c)}" for c in compared)
    cols = ", ".join(f"coalesce(x.{q(c)}, y.{q(c)}) AS {q(c)}" for c in compared)
    con.execute(f"""
        CREATE TEMP TABLE k AS
        SELECT {cols}, coalesce(x.__rd_n, 0) AS __na, coalesce(y.__rd_n, 0) AS __nb
        FROM (SELECT {sel_a}, count(*) AS __rd_n FROM a GROUP BY ALL) x
        FULL OUTER JOIN (SELECT {sel_b}, count(*) AS __rd_n FROM b GROUP BY ALL) y ON {on}""")
    row = con.execute("""
        SELECT sum(greatest(__nb - __na, 0)), sum(greatest(__na - __nb, 0)), sum(least(__na, __nb)) FROM k
    """).fetchone() or (0, 0, 0)
    added, removed, same = (int(v or 0) for v in row)

    out: dict[str, tuple[RowSample, ...]] = {"added": (), "removed": (), "changed": ()}
    names = ", ".join(q(c) for c in compared)
    for status, cond, count in (
        ("added", "__nb > __na", "__nb - __na"),
        ("removed", "__na > __nb", "__na - __nb"),
    ):
        if opts.sample == 0:
            break
        cur = con.execute(f"SELECT {names}, {count} FROM k WHERE {cond} ORDER BY ALL LIMIT {opts.sample}")
        out[status] = tuple(
            RowSample(status, {}, {**dict(zip(compared, r[:-1])), **({"×": r[-1]} if r[-1] > 1 else {})})  # type: ignore[arg-type]
            for r in cur.fetchall()
        )
    export = f"""
        SELECT CASE WHEN __nb > __na THEN 'added' ELSE 'removed' END AS status,
               abs(__nb - __na) AS copies, {names}
        FROM k WHERE __na <> __nb ORDER BY 1 DESC, {names}"""
    result = DiffResult(
        a=info_a,
        b=info_b,
        key=(),
        keyless=True,
        schema=schema,
        compared_columns=compared,
        added=added,
        removed=removed,
        changed=0,
        unchanged=same,
        column_changes={},
        duplicates=Duplicates(),
        null_keys=(0, 0),
        samples=out,
        elapsed=time.perf_counter() - started,
        options=options,
    )
    return result, {"keyless_export": export}
