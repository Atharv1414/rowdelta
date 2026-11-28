from __future__ import annotations

import pandas as pd
import pytest

from rowdelta import DiffError, TablesDiffer, assert_same

OLD = pd.DataFrame({"id": [1, 2, 3], "price": [9.5, 20.0, 3.25], "loaded_at": ["a", "a", "a"]})


def test_passes_and_returns_the_result():
    result = assert_same(OLD, OLD.copy(), key="id")
    assert result.unchanged == 3


def test_failure_message_shows_the_changed_values():
    new = OLD.assign(price=[9.5, 21.0, 3.25])
    with pytest.raises(AssertionError) as e:
        assert_same(OLD, new, key="id")
    msg = str(e.value)
    assert msg.startswith("tables differ")
    assert "expected → actual" in msg
    assert "id=2" in msg and "20.0" in msg and "21.0" in msg
    assert "\x1b[" not in msg  # no colour codes in test output
    assert isinstance(e.value, TablesDiffer) and e.value.result.changed == 1


def test_options_pass_through():
    new = OLD.assign(price=[9.5000001, 20.0, 3.25], loaded_at=["b", "b", "b"])
    assert_same(OLD, new, key="id", atol=1e-6, ignore="loaded_at")
    with pytest.raises(TablesDiffer):
        assert_same(OLD, new, key="id", ignore="loaded_at")


def test_fail_on_narrows_what_counts():
    new = pd.concat([OLD, pd.DataFrame({"id": [4], "price": [1.0], "loaded_at": ["a"]})])
    assert_same(OLD, new, key="id", fail_on="removed,changed")
    with pytest.raises(TablesDiffer, match="added"):
        assert_same(OLD, new, key="id", fail_on=["added"])
    with pytest.raises(DiffError, match="unknown"):
        assert_same(OLD, new, key="id", fail_on="bogus")


def test_paths_keep_their_names(table):
    a = table("id,v\n1,x\n")
    b = table("id,v\n1,y\n")
    with pytest.raises(TablesDiffer) as e:
        assert_same(a, b, key="id")
    assert f"{a}→{b}" in "".join(str(e.value).split())  # long temp paths wrap across lines


def test_keyless():
    assert_same(OLD, OLD.iloc[::-1], keyless=True)
    with pytest.raises(TablesDiffer):
        assert_same(OLD, OLD.iloc[:2], keyless=True)
