from __future__ import annotations

import json
from pathlib import Path

import pandas as pd
import pytest
from rich.console import Console

from rowdelta import compare
from rowdelta.cli import main
from rowdelta.report import html, markdown, show, terminal

A = "id,name,city,score\n1,Ann,Leeds,1.5\n2,Bob,York,2\n3,Cy,Hull,3\n"
B = "id,name,city,score\n1,Ann,leeds ,1.5\n2,Bob,York,2.25\n4,<script>alert(1)</script>,X|Y,4\n"


@pytest.fixture
def pair(table):
    return table(A, name="before.csv"), table(B, name="after.csv")


def test_show_makes_values_unambiguous():
    assert show(None) == "NULL"
    assert show("leeds ") == "'leeds '"
    assert show("") == "''"
    assert show("a\nb") == "a\\nb"
    assert show("x" * 200).endswith("…") and len(show("x" * 200)) == 80
    assert show(1.0) == "1.0"


def test_terminal_report(pair):
    with compare(*pair, key="id") as d:
        con = Console(record=True, width=120, color_system=None)
        terminal.render(d.result, con)
    text = con.export_text()
    for needle in (
        "+ added",
        "− removed",
        "~ changed",
        "CHANGED COLUMNS",
        "'leeds '",
        "Differences in 4 rows",
    ):
        assert needle in text


def test_markdown_report_escapes_table_breakers(pair):
    with compare(*pair, key="id") as d:
        md = markdown.render(d.result, title="Customer data")
    assert md.startswith("### Customer data: differences found")
    assert "| 🟢 Added | 1 |" in md
    assert "X\\|Y" in md
    assert "&lt;script&gt;" in md and "<script>" not in md
    assert "'leeds '" in md


def test_html_report_escapes_everything(pair):
    with compare(*pair, key="id") as d:
        page = html.render(d.result, title="<b>t</b>")
    assert "<script>alert" not in page
    assert "&lt;script&gt;alert(1)&lt;/script&gt;" in page
    assert "<title>&lt;b&gt;t&lt;/b&gt;</title>" in page
    assert page.count("<table>") >= 3


def test_cli_exit_codes(pair, table, capsys):
    a, b = pair
    assert main([a, a, "-k", "id", "--no-color"]) == 0
    assert "No differences" in capsys.readouterr().out
    assert main([a, b, "-k", "id", "-q"]) == 1
    assert capsys.readouterr().out == ""
    assert main([a, "missing.csv", "-k", "id"]) == 2
    assert "file not found" in capsys.readouterr().err
    assert main([a, b]) == 2  # no key


def test_cli_fail_on(pair, table):
    a, _ = pair
    only_added = table("id,name,city,score\n1,Ann,Leeds,1.5\n2,Bob,York,2\n3,Cy,Hull,3\n9,Z,Z,9\n")
    assert main([a, only_added, "-k", "id", "-q", "--fail-on", "changed"]) == 0
    assert main([a, only_added, "-k", "id", "-q", "--fail-on", "removed,changed"]) == 0
    assert main([a, only_added, "-k", "id", "-q", "--fail-on", "added"]) == 1
    assert main([a, only_added, "-k", "id", "-q", "--fail-on", "none"]) == 0
    assert main([a, only_added, "-k", "id", "-q", "--fail-on", "bogus"]) == 2


def test_cli_formats_and_files(pair, tmp_path: Path, capsys):
    a, b = pair
    assert main([a, b, "-k", "id", "-f", "json"]) == 1
    data = json.loads(capsys.readouterr().out)
    assert data["summary"] == {"added": 1, "removed": 1, "changed": 2, "unchanged": 0}
    assert data["column_changes"] == {"city": 1, "score": 1}

    for name, needle in (
        ("r.md", "### rowdelta"),
        ("r.html", "<!doctype html>"),
        ("r.json", '"summary"'),
        ("r.txt", "CHANGED COLUMNS"),
    ):
        out = tmp_path / name
        assert main([a, b, "-k", "id", "-o", str(out)]) == 1
        assert needle in out.read_text(encoding="utf-8")


def test_cli_export_and_labels(pair, tmp_path: Path, capsys):
    a, b = pair
    out = tmp_path / "changes.csv"
    assert main([a, b, "-k", "id", "--export", str(out), "--labels", "old", "new", "--no-color"]) == 1
    captured = capsys.readouterr()
    assert "old → new" in captured.out
    assert "4 rows written" in captured.err
    df = pd.read_csv(out)
    assert sorted(df.status) == ["added", "changed", "changed", "removed"]


def test_cli_options_pass_through(pair):
    a, b = pair
    assert main([a, b, "-k", "id", "-q", "--ignore", "city,score", "--fail-on", "changed"]) == 0
    assert (
        main([a, b, "-k", "id", "-q", "--columns", "name", "--fail-on", "changed"]) == 0
    )  # names never change
    assert main([a, b, "-k", "id", "-q", "--columns", "city", "--fail-on", "changed"]) == 1
    assert (
        main([a, b, "-k", "id", "-q", "--trim", "--ignore-case", "--atol", "0.5", "--fail-on", "changed"])
        == 0
    )
    assert main([a, b, "--keyless", "-q", "--fail-on", "added"]) == 1
    assert main([a, b, "-k", "id", "-q", "--where", "id < 3", "--trim", "--ignore-case", "--atol", "1"]) == 0


def test_version(capsys):
    with pytest.raises(SystemExit) as e:
        main(["--version"])
    assert e.value.code == 0
    assert capsys.readouterr().out.startswith("rowdelta ")


@pytest.mark.parametrize("keyless", [False, True])
def test_every_report_renders_schema_and_keyless_and_clean_results(table, keyless):
    a = table("id,name,old_col,v\n1,Ann,x,1\n2,Bob,y,2\n")
    b = table("id,name,new_col,v\n1,Ann,x,one\n3,Cy,z,3\n")
    clean = table("id,name,old_col,v\n1,Ann,x,1\n2,Bob,y,2\n")
    kw = {"keyless": True} if keyless else {"key": "id"}
    with compare(a, b, **kw) as d, compare(a, clean, **kw) as same:
        con = Console(record=True, width=140, color_system=None)
        terminal.render(d.result, con)
        terminal.render(same.result, con)
        text = con.export_text()
        md = markdown.render(d.result) + markdown.render(same.result)
        page = html.render(d.result) + html.render(same.result)
    assert "SCHEMA" in text and "old_col" in text and "new_col" in text
    assert "BIGINT → VARCHAR" in text
    assert "No differences" in text
    assert "➕ `new_col`" in md and "➖ `old_col`" in md and "type changed from BIGINT to VARCHAR" in md
    assert "no differences" in md
    assert "type changed" in page and "No differences" in page
    assert ("~ changed" in text) is (not keyless)


def test_duplicates_render_as_warnings(table):
    a = table("id,v\n1,a\n1,b\n2,c\n")
    with compare(a, a, key="id") as d:
        con = Console(record=True, width=140, color_system=None)
        terminal.render(d.result, con)
        assert "appear more than once" in con.export_text()
        assert "[!WARNING]" in markdown.render(d.result)
        assert "class='warn'" in html.render(d.result)


def test_json_handles_dates_decimals_and_bytes(tmp_path: Path):
    import duckdb

    from rowdelta.report import pct, to_json

    p1, p2 = tmp_path / "a.parquet", tmp_path / "b.parquet"
    duckdb.sql(f"""COPY (SELECT 1 AS id, DATE '2024-01-01' AS d, TIMESTAMP '2024-01-01 10:00' AS t,
                  1.50::DECIMAL(10,2) AS m, '\\x01'::BLOB AS b, TIME '10:00' AS tm) TO '{p1}' (FORMAT parquet)""")
    duckdb.sql(f"""COPY (SELECT 1 AS id, DATE '2024-01-02' AS d, TIMESTAMP '2024-01-01 11:00' AS t,
                  2.50::DECIMAL(10,2) AS m, '\\x02'::BLOB AS b, TIME '11:00' AS tm) TO '{p2}' (FORMAT parquet)""")
    with compare(p1, p2, key="id") as d:
        data = json.loads(to_json(d.result))
    ch = data["samples"]["changed"][0]["changes"]
    assert ch["d"] == {"before": "2024-01-01", "after": "2024-01-02"}
    assert ch["m"] == {"before": "1.50", "after": "2.50"}
    assert ch["t"]["after"] == "2024-01-01T11:00:00"
    assert ch["tm"]["before"] == "10:00:00"
    assert ch["b"] == {"before": "01", "after": "02"}
    assert pct(1, 100000) == "<0.1%" and pct(1, 0) == ""


def test_cli_several_outputs_even_when_quiet(pair, tmp_path: Path, capsys):
    a, b = pair
    md, js = tmp_path / "r.md", tmp_path / "r.json"
    assert main([a, b, "-k", "id", "-q", "-o", str(md), "-o", str(js)]) == 1
    assert capsys.readouterr().out == ""
    assert md.read_text().startswith("### rowdelta")
    assert json.loads(js.read_text())["has_differences"] is True
    # --format applies when there is exactly one output file
    weird = tmp_path / "report.out"
    assert main([a, b, "-k", "id", "-f", "markdown", "-o", str(weird)]) == 1
    assert weird.read_text().startswith("### rowdelta")


def test_legacy_code_page_pipes_are_switched_to_utf8(pair, monkeypatch):
    import io
    import sys

    raw = io.BytesIO()
    fake = io.TextIOWrapper(raw, encoding="cp1252")
    monkeypatch.setattr(sys, "stdout", fake)
    a, b = pair
    assert main([a, b, "-k", "id", "--no-color"]) == 1
    fake.flush()
    assert "→".encode() in raw.getvalue()
