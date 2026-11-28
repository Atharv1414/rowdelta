"""Property tests: rowdelta must agree with a plain-Python reference diff on random tables."""

from __future__ import annotations

from collections import Counter

import pandas as pd
from hypothesis import HealthCheck, given, settings
from hypothesis import strategies as st

from rowdelta import compare

values = st.one_of(st.none(), st.integers(-5, 5))
texts = st.one_of(st.none(), st.sampled_from(["", "a", "b", "A", " a", "ä", "x|y", "<b>"]))
row = st.tuples(values, texts)
tables = st.dictionaries(st.integers(0, 40), row, max_size=30)


def frame(t: dict[int, tuple[int | None, str | None]]) -> pd.DataFrame:
    return pd.DataFrame(
        {
            "id": pd.Series(list(t), dtype="Int64"),
            "n": pd.Series([v[0] for v in t.values()], dtype="Int64"),
            "s": pd.Series([v[1] for v in t.values()], dtype="string"),
        }
    )


@settings(max_examples=60, deadline=None, suppress_health_check=[HealthCheck.too_slow])
@given(tables, tables)
def test_keyed_diff_matches_reference(a, b):
    with compare(frame(a), frame(b), key="id") as d:
        added = set(b) - set(a)
        removed = set(a) - set(b)
        changed = {k for k in set(a) & set(b) if a[k] != b[k]}
        assert (d.added, d.removed, d.changed) == (len(added), len(removed), len(changed))
        assert d.unchanged == len(set(a) & set(b)) - len(changed)
        assert d.column_changes.get("n", 0) == sum(a[k][0] != b[k][0] for k in changed)
        assert d.column_changes.get("s", 0) == sum(a[k][1] != b[k][1] for k in changed)
        rows = d.rows()
        assert {r["id"] for r in rows if r["status"] == "changed"} == changed


@settings(max_examples=40, deadline=None, suppress_health_check=[HealthCheck.too_slow])
@given(tables)
def test_diff_with_itself_is_empty(a):
    with compare(frame(a), frame(a), key="id") as d:
        assert not d.has_differences
        assert d.unchanged == len(a)


@settings(max_examples=40, deadline=None, suppress_health_check=[HealthCheck.too_slow])
@given(st.lists(row, max_size=25), st.lists(row, max_size=25))
def test_keyless_diff_matches_multiset_difference(ra, rb):
    a = pd.DataFrame(
        {
            "n": pd.Series([r[0] for r in ra], dtype="Int64"),
            "s": pd.Series([r[1] for r in ra], dtype="string"),
        }
    )
    b = pd.DataFrame(
        {
            "n": pd.Series([r[0] for r in rb], dtype="Int64"),
            "s": pd.Series([r[1] for r in rb], dtype="string"),
        }
    )
    ca, cb = Counter(ra), Counter(rb)
    with compare(a, b, keyless=True) as d:
        assert d.added == sum((cb - ca).values())
        assert d.removed == sum((ca - cb).values())
        assert d.unchanged == sum((ca & cb).values())


@settings(max_examples=30, deadline=None, suppress_health_check=[HealthCheck.too_slow])
@given(
    st.dictionaries(st.integers(0, 30), st.floats(-1e6, 1e6, allow_nan=False), max_size=20), st.floats(0, 1)
)
def test_tolerance_matches_reference(a, atol):
    b = {k: v + (0.5 if k % 2 else 0.0) for k, v in a.items()}
    fa = pd.DataFrame({"id": list(a), "x": list(a.values())})
    fb = pd.DataFrame({"id": list(b), "x": list(b.values())})
    with compare(fa, fb, key="id", atol=atol) as d:
        expected = sum(1 for k in a if abs(a[k] - b[k]) > atol)
        assert d.changed == expected
