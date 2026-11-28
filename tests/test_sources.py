from __future__ import annotations

import gzip
import shutil
import sqlite3
import subprocess
from pathlib import Path

import duckdb
import pytest

from rowdelta import DiffError, compare
from rowdelta.sources import looks_like_git


def test_csv_tsv_parquet_json_and_gzip_read_the_same(tmp_path: Path):
    rows = "id,name\n1,Ann\n2,Bob\n"
    csv = tmp_path / "a.csv"
    csv.write_text(rows)
    tsv = tmp_path / "a.tsv"
    tsv.write_text(rows.replace(",", "\t"))
    gz = tmp_path / "a.csv.gz"
    with gzip.open(gz, "wt") as f:
        f.write(rows)
    pq, js, jl = tmp_path / "a.parquet", tmp_path / "a.json", tmp_path / "a.jsonl"
    duckdb.sql(f"COPY (SELECT * FROM read_csv('{csv}')) TO '{pq}' (FORMAT parquet)")
    duckdb.sql(f"COPY (SELECT * FROM read_csv('{csv}')) TO '{jl}' (FORMAT json)")
    js.write_text('[{"id": 1, "name": "Ann"}, {"id": 2, "name": "Bob"}]')
    for other in (tsv, gz, pq, js, jl):
        with compare(csv, other, key="id") as d:
            assert not d.has_differences, other.name
            assert d.b.kind in {"csv", "parquet", "json"}


def test_parquet_glob(tmp_path: Path):
    for i in range(3):
        duckdb.sql(
            f"COPY (SELECT {i} AS id, 'p{i}' AS v) TO '{tmp_path / f'part{i}.parquet'}' (FORMAT parquet)"
        )
    full = tmp_path / "full.csv"
    full.write_text("id,v\n0,p0\n1,p1\n2,p2\n")
    with compare(str(tmp_path / "part*.parquet"), full, key="id") as d:
        assert not d.has_differences
        assert d.a.rows == 3


def test_duckdb_table(tmp_path: Path):
    db = tmp_path / "w.duckdb"
    con = duckdb.connect(str(db))
    con.execute("CREATE TABLE users AS SELECT 1 AS id, 'Ann' AS name UNION ALL SELECT 2, 'Bob'")
    con.close()
    csv = tmp_path / "u.csv"
    csv.write_text("id,name\n1,Ann\n2,Bo\n")
    with compare(f"{db}::users", csv, key="id") as d:
        assert d.changed == 1
        assert d.a.kind == "duckdb"
    with pytest.raises(DiffError, match="not found"):
        compare(f"{db}::nope", csv, key="id")


def test_sqlite_table(tmp_path: Path):
    db = tmp_path / "app.sqlite"
    con = sqlite3.connect(db)
    con.execute("CREATE TABLE users (id INTEGER, name TEXT)")
    con.executemany("INSERT INTO users VALUES (?, ?)", [(1, "Ann"), (2, "Bob")])
    con.commit()
    con.close()
    csv = tmp_path / "u.csv"
    csv.write_text("id,name\n1,Ann\n3,Cy\n")
    try:
        d = compare(f"{db}::users", csv, key="id")
    except DiffError as e:  # the sqlite extension downloads on first use
        if "internet" in str(e):
            pytest.skip("DuckDB sqlite extension not available offline")
        raise
    with d:
        assert (d.added, d.removed) == (1, 1)
        assert d.a.kind == "sqlite"


@pytest.mark.skipif(shutil.which("git") is None, reason="git not installed")
def test_git_revision_source(tmp_path: Path, monkeypatch: pytest.MonkeyPatch):
    monkeypatch.chdir(tmp_path)

    def git(*args: str) -> None:
        subprocess.run(["git", *args], check=True, capture_output=True)

    git("init", "-q")
    git("config", "user.email", "t@example.com")
    git("config", "user.name", "t")
    Path("data.csv").write_text("id,v\n1,a\n2,b\n")
    git("add", ".")
    git("commit", "-qm", "one")
    Path("data.csv").write_text("id,v\n1,a\n2,c\n")
    with compare("HEAD:data.csv", "data.csv", key="id") as d:
        assert d.changed == 1
        assert d.a.kind == "git csv"
        assert d.a.label == "HEAD:data.csv"
    with pytest.raises(DiffError, match="git could not read"):
        compare("HEAD:missing.csv", "data.csv", key="id")


def test_looks_like_git():
    assert looks_like_git("main:data/a.csv")
    assert looks_like_git("HEAD~1:a.csv")
    assert not looks_like_git("db.sqlite::users")
    assert not looks_like_git("C:\\data\\a.csv")
    assert not looks_like_git("https://example.com/a.csv")
    assert not looks_like_git("plain.csv")


def test_unsupported_and_missing_files(tmp_path: Path):
    p = tmp_path / "a.xlsx"
    p.write_text("x")
    with pytest.raises(DiffError, match="don't know how to read"):
        compare(p, p, key="id")
    with pytest.raises(DiffError, match="file not found"):
        compare(tmp_path / "missing.csv", p, key="id")


def test_unreadable_object():
    with pytest.raises(DiffError, match="can't read"):
        compare(object(), object(), key="id")


def test_csv_type_guess_fallback(tmp_path: Path):
    """DuckDB guesses CSV types from a sample; a late row that breaks the guess must not fail the diff."""
    rows = "\n".join(f"{i},{i}" for i in range(60_000))
    a = tmp_path / "a.csv"
    a.write_text("id,code\n" + rows + "\n60000,ABC\n")
    b = tmp_path / "b.csv"
    b.write_text("id,code\n" + rows + "\n60000,ABD\n")
    with compare(a, b, key="id") as d:
        assert dict((c.name, c.type) for c in d.a.columns)["code"] == "VARCHAR"
        assert (d.changed, d.unchanged) == (1, 60_000)


def test_zstd_csv(tmp_path: Path):
    zstd = pytest.importorskip("zstandard")
    rows = b"id,name\n1,Ann\n2,Bob\n"
    plain = tmp_path / "a.csv"
    plain.write_bytes(rows)
    packed = tmp_path / "a.csv.zst"
    packed.write_bytes(zstd.ZstdCompressor().compress(rows))
    with compare(plain, packed, key="id") as d:
        assert not d.has_differences


def test_arrow_and_polars_objects():
    pa = pytest.importorskip("pyarrow")
    a = pa.table({"id": [1, 2], "v": ["x", "y"]})
    b = pa.table({"id": [1, 2], "v": ["x", "z"]})
    with compare(a, b, key="id") as d:
        assert d.changed == 1
    pl = pytest.importorskip("polars")
    with compare(pl.DataFrame({"id": [1, 2], "v": ["x", "y"]}), b, key="id") as d:
        assert d.changed == 1
