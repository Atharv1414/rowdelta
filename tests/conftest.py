from __future__ import annotations

import csv
from collections.abc import Callable
from pathlib import Path
from typing import Any

import pytest


@pytest.fixture
def table(tmp_path: Path) -> Callable[..., str]:
    """Write rows to a CSV (or other format by extension) and return the path."""
    counter = {"n": 0}

    def make(
        rows: list[dict[str, Any]] | str, name: str | None = None, columns: list[str] | None = None
    ) -> str:
        counter["n"] += 1
        path = tmp_path / (name or f"t{counter['n']}.csv")
        if isinstance(rows, str):
            path.write_text(rows, encoding="utf-8")
            return str(path)
        cols = columns or (list(rows[0]) if rows else [])
        if path.suffix in {".parquet", ".json", ".jsonl"}:
            import duckdb
            import pandas as pd

            df = pd.DataFrame(rows, columns=cols)  # noqa: F841 (read by DuckDB below)
            fmt = {".parquet": "parquet", ".json": "json", ".jsonl": "json"}[path.suffix]
            duckdb.sql(f"COPY (SELECT * FROM df) TO '{path}' (FORMAT {fmt})")
            return str(path)
        with path.open("w", newline="", encoding="utf-8") as f:
            w = csv.DictWriter(f, fieldnames=cols)
            w.writeheader()
            for r in rows:
                w.writerow({k: ("" if v is None else v) for k, v in r.items()})
        return str(path)

    return make
