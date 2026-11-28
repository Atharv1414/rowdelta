from __future__ import annotations

import pandas as pd
import pytest

import rowdelta
from rowdelta import DiffError, compare

BEFORE = [
    {"id": 1, "name": "Ann", "city": "Leeds", "amount": 10.0},
    {"id": 2, "name": "Bob", "city": "York", "amount": 20.5},
    {"id": 3, "name": "Cy", "city": "Hull", "amount": 30.0},
]


def test_identical_tables_have_no_differences(table):
    a = table(BEFORE)
    with compare(a, a, key="id") as d:
        assert not d.has_differences
        assert (d.added, d.removed, d.changed, d.unchanged) == (0, 0, 0, 3)
        assert d.column_changes == {}
        assert d.rows() == []


def test_added_removed_changed_and_column_counts(table):
    after = [
        {"id": 1, "name": "Ann", "city": "Leeds", "amount": 11.0},  # amount changed
        {"id": 3, "name": "Cyd", "city": "Hull", "amount": 30.0},  # name changed
        {"id": 4, "name": "Dee", "city": "Bath", "amount": 40.0},  # added
    ]  # id 2 removed
    with compare(table(BEFORE), table(after), key="id") as d:
        assert (d.added, d.removed, d.changed, d.unchanged) == (1, 1, 2, 0)
        assert d.column_changes == {"amount": 1, "name": 1}
        assert d.samples["added"][0].key == {"id": 4}
        assert d.samples["added"][0].values["name"] == "Dee"
        assert d.samples["removed"][0].key == {"id": 2}
        changed = {s.key["id"]: s.changes for s in d.samples["changed"]}
        assert changed == {1: {"amount": (10.0, 11.0)}, 3: {"name": ("Cy", "Cyd")}}


def test_symmetry(table):
    after = [
        {"id": 1, "name": "A", "city": "Leeds", "amount": 1.0},
        {"id": 9, "name": "Z", "city": "X", "amount": 0},
    ]
    a, b = table(BEFORE), table(after)
    with compare(a, b, key="id") as ab, compare(b, a, key="id") as ba:
        assert (ab.added, ab.removed, ab.changed) == (ba.removed, ba.added, ba.changed)


def test_composite_key(table):
    a = table(
        [
            {"order": 1, "line": 1, "qty": 2},
            {"order": 1, "line": 2, "qty": 1},
            {"order": 2, "line": 1, "qty": 5},
        ]
    )
    b = table(
        [
            {"order": 1, "line": 1, "qty": 2},
            {"order": 1, "line": 2, "qty": 3},
            {"order": 2, "line": 2, "qty": 5},
        ]
    )
    with compare(a, b, key=["order", "line"]) as d:
        assert (d.added, d.removed, d.changed, d.unchanged) == (1, 1, 1, 1)
        assert d.samples["changed"][0].key == {"order": 1, "line": 2}
    with compare(a, b, key="order,line") as d2:
        assert d2.changed == 1


def test_nulls_compare_safely(table):
    a = table("id,x\n1,\n2,\n3,5\n")
    b = table("id,x\n1,\n2,7\n3,\n")
    with compare(a, b, key="id") as d:
        assert (d.changed, d.unchanged) == (2, 1)
        changes = {s.key["id"]: s.changes["x"] for s in d.samples["changed"]}
        assert changes == {2: (None, 7), 3: (5, None)}


def test_numeric_tolerance(table):
    a = table("id,v\n1,100.0\n2,100.0\n3,100.0\n4,\n")
    b = table("id,v\n1,100.004\n2,100.02\n3,101.0\n4,\n")
    with compare(a, b, key="id") as d:
        assert d.changed == 3
    with compare(a, b, key="id", atol=0.005) as d:
        assert d.changed == 2
    with compare(a, b, key="id", rtol=0.001) as d:  # 0.1% of ~100 = 0.1
        assert d.changed == 1
    with pytest.raises(DiffError, match="negative"):
        compare(a, b, key="id", atol=-1)


def test_integer_and_float_columns_compare_as_numbers(table):
    a = table("id,v\n1,1\n2,2\n")  # BIGINT
    b = table("id,v\n1,1.0\n2,2.5\n")  # DOUBLE
    with compare(a, b, key="id") as d:
        assert d.schema.type_changes == (("v", "BIGINT", "DOUBLE"),)
        assert (d.changed, d.unchanged) == (1, 1)


def test_type_change_text_vs_number_compares_as_text(table):
    a = table("id,zip\n1,01234\n2,99999\n", name="a.csv")
    b = table([{"id": 1, "zip": 1234}, {"id": 2, "zip": 99999}], name="b.parquet")
    with compare(a, b, key="id") as d:
        assert d.schema.type_changes
        assert d.changed == 1  # '01234' vs '1234'
        assert d.unchanged == 1


def test_key_with_different_types_on_each_side(table):
    a = table([{"id": "1", "v": "x"}, {"id": "2", "v": "y"}], name="a.parquet")
    b = table([{"id": 1, "v": "x"}, {"id": 2, "v": "z"}], name="b.parquet")
    with compare(a, b, key="id") as d:
        assert (d.added, d.removed, d.changed, d.unchanged) == (0, 0, 1, 1)


def test_text_normalisation(table):
    a = table([{"id": 1, "c": "Leeds"}, {"id": 2, "c": "York"}], name="a.parquet")
    b = table([{"id": 1, "c": " leeds "}, {"id": 2, "c": "YORK"}], name="b.parquet")
    with compare(a, b, key="id") as d:
        assert d.changed == 2
    with compare(a, b, key="id", trim=True) as d:
        assert d.changed == 2
    with compare(a, b, key="id", ignore_case=True) as d:
        assert d.changed == 1
    with compare(a, b, key="id", trim=True, ignore_case=True) as d:
        assert d.changed == 0


def test_ignore_and_columns(table):
    a = table("id,a,b,updated\n1,1,1,2024\n2,2,2,2024\n")
    b = table("id,a,b,updated\n1,1,9,2025\n2,2,2,2025\n")
    with compare(a, b, key="id") as d:
        assert d.column_changes == {"updated": 2, "b": 1}
    with compare(a, b, key="id", ignore="updated") as d:
        assert d.column_changes == {"b": 1}
        assert "updated" not in d.compared_columns
    with compare(a, b, key="id", columns=["a"]) as d:
        assert d.compared_columns == ("a",)
        assert not d.has_differences


def test_width_only_type_differences_are_not_schema_changes(table):
    a = table([{"id": 1, "v": 1}], name="a.parquet")  # BIGINT from pandas
    b = table("id,v\n1,1\n")  # BIGINT from CSV
    import duckdb

    p = str(a).replace("a.parquet", "c.parquet")
    duckdb.sql(f"COPY (SELECT 1::INTEGER AS id, 1::SMALLINT AS v) TO '{p}' (FORMAT parquet)")
    with compare(p, b, key="id") as d:
        assert not d.has_differences
        assert d.schema.type_changes == ()


def test_schema_changes_count_as_differences(table):
    a = table("id,a,old\n1,1,x\n")
    b = table("id,a,new\n1,1,y\n")
    with compare(a, b, key="id") as d:
        assert d.row_changes == 0
        assert d.has_differences
        assert [c.name for c in d.schema.only_in_a] == ["old"]
        assert [c.name for c in d.schema.only_in_b] == ["new"]


def test_column_order_and_case_do_not_matter(table):
    a = table("id,Name,city\n1,Ann,Leeds\n")
    b = table("city,name,ID\nLeeds,Ann,1\n")
    with compare(a, b, key="id") as d:
        assert not d.has_differences
        assert d.unchanged == 1


def test_duplicate_and_empty_keys_are_reported_and_left_out(table):
    a = table("id,v\n1,a\n1,b\n2,c\n,d\n3,e\n")
    b = table("id,v\n1,a\n2,c\n3,x\n3,y\n4,z\n")
    with compare(a, b, key="id") as d:
        assert d.duplicates.in_a == 1 and d.duplicates.in_b == 1
        assert d.null_keys == (1, 0)
        # 1 and 3 are duplicated on some side, so only 2 (same) and 4 (added) are compared.
        assert (d.added, d.removed, d.changed, d.unchanged) == (1, 0, 0, 1)
        assert len(d.problems) == 2
        assert {s["id"] for s in d.duplicates.sample} == {"1", "3"}


def test_keyless_multiset(table):
    a = table("a,b\n1,x\n1,x\n2,y\n3,z\n")
    b = table("a,b\n1,x\n2,y\n2,y\n4,w\n")
    with compare(a, b, keyless=True) as d:
        assert d.keyless
        assert (d.added, d.removed, d.unchanged) == (2, 2, 2)
        rows = d.rows()
        assert {(r["status"], r["a"], r["copies"]) for r in rows} == {
            ("removed", 1, 1),
            ("removed", 3, 1),
            ("added", 2, 1),
            ("added", 4, 1),
        }


def test_keyless_rules(table):
    a = table(BEFORE)
    with pytest.raises(DiffError, match="either"):
        compare(a, a, key="id", keyless=True)
    with pytest.raises(DiffError, match="tolerance"):
        compare(a, a, keyless=True, atol=0.1)


def test_missing_key_suggests_candidates(table):
    a = table("customer_id,name,score\n1,Ann,5\n2,Bob,5\n")
    with pytest.raises(DiffError, match="customer_id"):
        compare(a, a)


def test_unknown_column_errors_name_the_columns(table):
    a = table(BEFORE)
    with pytest.raises(DiffError, match=r"key column 'nope' not found\. Columns are: id, name"):
        compare(a, a, key="nope")
    with pytest.raises(DiffError, match="--ignore"):
        compare(a, a, key="id", ignore="nope")


def test_where_filter(table):
    a = table("id,country,v\n1,GB,1\n2,FR,1\n")
    b = table("id,country,v\n1,GB,1\n2,FR,2\n3,FR,3\n")
    with compare(a, b, key="id", where="country = 'GB'") as d:
        assert not d.has_differences
    with pytest.raises(DiffError, match="--where"):
        compare(a, b, key="id", where="no_such_column = 1")


def test_export_writes_every_changed_row(table, tmp_path):
    a = table([{"id": i, "v": i} for i in range(100)])
    b = table([{"id": i, "v": i + (1 if i % 10 == 0 else 0)} for i in range(5, 105)])
    with compare(a, b, key="id", sample=2) as d:
        assert (d.added, d.removed, d.changed) == (5, 5, 9)
        assert len(d.samples["changed"]) == 2
        out = tmp_path / "changes.parquet"
        assert d.export(out) == 19
        df = pd.read_parquet(out)
        assert df["status"].value_counts().to_dict() == {"removed": 5, "added": 5, "changed": 9}
        row = df[df.id == 10].iloc[0]
        assert (row.v_before, row.v_after, row.changed_columns) == (10, 11, "v")
        assert d.export(tmp_path / "all.csv", include_unchanged=True) == 105
        with pytest.raises(DiffError):
            d.export(tmp_path / "x.txt")


def test_dataframes_are_accepted():
    a = pd.DataFrame({"id": [1, 2], "v": ["a", "b"]})
    b = pd.DataFrame({"id": [1, 2], "v": ["a", "c"]})
    with compare(a, b, key="id", a_label="old", b_label="new") as d:
        assert d.changed == 1
        assert d.a.label == "old" and d.a.kind == "dataframe"


def test_odd_column_names_and_unicode(table):
    cols = ["id", 'we"ird', "a.b", "d.x", "naïve", "space name"]
    a = table([dict(zip(cols, [1, "x", "y", "z", "café", "s"]))], name="a.parquet")
    b = table([dict(zip(cols, [1, "x", "y", "Z", "cafe", "s"]))], name="b.parquet")
    with compare(a, b, key="id") as d:
        assert d.column_changes == {"d.x": 1, "naïve": 1}
        assert d.samples["changed"][0].changes["naïve"] == ("café", "cafe")


def test_empty_tables(table):
    a = table("id,v\n")
    b = table("id,v\n1,2\n")
    with compare(a, b, key="id") as d:
        assert (d.added, d.removed) == (1, 0)
    with compare(a, a, key="id") as d:
        assert not d.has_differences


def test_no_common_columns(table):
    with pytest.raises(DiffError, match="no columns in common"):
        compare(table("a\n1\n"), table("b\n1\n"), key="a")


def test_result_round_trips_to_json(table):
    import json

    from rowdelta.report import to_json

    a = table(BEFORE)
    b = table([{**BEFORE[0], "amount": 1.5}])
    with compare(a, b, key="id") as d:
        data = json.loads(to_json(d.result))
    assert data["rowdelta"] == rowdelta.__version__
    assert data["summary"] == {"added": 0, "removed": 2, "changed": 1, "unchanged": 0}
    assert data["samples"]["changed"][0]["changes"]["amount"] == {"before": 10.0, "after": 1.5}
