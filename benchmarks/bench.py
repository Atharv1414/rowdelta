"""Benchmark: diff two generated tables and print timings as a Markdown table.

    python benchmarks/bench.py                 # 1M and 10M rows, Parquet and CSV
    python benchmarks/bench.py --rows 100000   # one size

Table B is table A with 1% of rows changed, 0.5% removed and 0.5% added. Times include reading both
files and computing the full diff, samples and per-column counts; they do not include writing reports.
"""

from __future__ import annotations

import argparse
import platform
import tempfile
import time
from pathlib import Path

import duckdb

import rowdelta

COLUMNS = """
    i AS id,
    'customer_' || i AS name,
    ['Leeds', 'York', 'Hull', 'Bath', 'Ely', 'Derby'][1 + i % 6] AS city,
    round((i * 7919 % 100000) / 100.0, 2) AS balance,
    (i * 31) % 97 AS score,
    DATE '2020-01-01' + INTERVAL (i % 1500) DAY AS joined,
    i % 3 = 0 AS active,
    md5(i::VARCHAR) AS token
"""


def make(dirpath: Path, rows: int, fmt: str) -> tuple[Path, Path]:
    a, b = dirpath / f"a_{rows}.{fmt}", dirpath / f"b_{rows}.{fmt}"
    opts = "FORMAT parquet" if fmt == "parquet" else "FORMAT csv, HEADER true"
    con = duckdb.connect()
    con.execute(f"COPY (SELECT {COLUMNS} FROM range({rows}) t(i)) TO '{a}' ({opts})")
    # B: drop every 200th row, change every 100th row's balance and city, add 0.5% new rows.
    con.execute(f"""
        COPY (
          SELECT id, name,
                 CASE WHEN id % 100 = 1 THEN 'Moved' ELSE city END AS city,
                 CASE WHEN id % 100 = 1 THEN balance + 1 ELSE balance END AS balance,
                 score, joined, active, token
          FROM (SELECT {COLUMNS} FROM range({rows}) t(i)) WHERE id % 200 <> 7
          UNION ALL
          SELECT {COLUMNS} FROM range({rows}, {rows + rows // 200}) t(i)
        ) TO '{b}' ({opts})""")
    con.close()
    return a, b


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--rows", type=int, nargs="*", default=[1_000_000, 10_000_000])
    ap.add_argument("--formats", nargs="*", default=["parquet", "csv"])
    args = ap.parse_args()
    print(
        f"rowdelta {rowdelta.__version__} · DuckDB {duckdb.__version__} · Python {platform.python_version()} · "
        f"{platform.machine()} {platform.system()}\n"
    )
    print("| Rows | Format | Added | Removed | Changed | Time |")
    print("|---:|---|---:|---:|---:|---:|")
    with tempfile.TemporaryDirectory() as tmp:
        for rows in args.rows:
            for fmt in args.formats:
                if fmt == "csv" and rows > 1_000_000:
                    continue  # CSV files of 10M rows take longer to write than to diff; skip by default
                a, b = make(Path(tmp), rows, fmt)
                start = time.perf_counter()
                with rowdelta.compare(a, b, key="id") as d:
                    took = time.perf_counter() - start
                    print(
                        f"| {rows:,} | {fmt} | {d.added:,} | {d.removed:,} | {d.changed:,} | {took:.1f}s |",
                        flush=True,
                    )


if __name__ == "__main__":
    main()
