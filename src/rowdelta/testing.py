"""Assertions for tests: fail with a readable diff instead of "DataFrames are not equal".

from rowdelta import assert_same

def test_refactor_keeps_output(old_df, new_df):
    assert_same(old_df, new_df, key="order_id", atol=1e-9, ignore="loaded_at")
"""

from __future__ import annotations

import io
from typing import Any

from rich.console import Console

from rowdelta.engine import compare
from rowdelta.model import DiffResult
from rowdelta.report import terminal
from rowdelta.rules import failed

__all__ = ["TablesDiffer", "assert_same"]


class TablesDiffer(AssertionError):
    """Raised by assert_same. Carries the full result for anyone who wants to inspect it."""

    def __init__(self, message: str, result: DiffResult):
        super().__init__(message)
        self.result = result


def describe(result: DiffResult, width: int = 110) -> str:
    """The terminal report as plain text."""
    buf = io.StringIO()
    terminal.render(result, Console(file=buf, width=width, no_color=True, color_system=None, highlight=False))
    return "\n".join(line.rstrip() for line in buf.getvalue().splitlines()).strip("\n")


def assert_same(
    a: Any,
    b: Any,
    key: str | list[str] | tuple[str, ...] | None = None,
    *,
    fail_on: str | list[str] = "any",
    sample: int = 5,
    **options: Any,
) -> DiffResult:
    """Assert that two tables match. Raises TablesDiffer (an AssertionError) with a readable diff if not.

    a, b: anything rowdelta.compare accepts: file paths, ``db.sqlite::table``, ``REV:path``,
          pandas/polars DataFrames or Arrow tables.
    key: column(s) that identify a row. Pass ``keyless=True`` instead to compare whole rows.
    fail_on: which differences fail the assertion: any (default), rows, schema, added, removed, changed.
    options: any other rowdelta.compare option, such as atol, rtol, ignore, columns, trim, ignore_case.

    Returns the DiffResult when the tables match, so a test can check more about it.
    """
    options.setdefault("a_label", "expected" if not isinstance(a, str) else a)
    options.setdefault("b_label", "actual" if not isinstance(b, str) else b)
    with compare(a, b, key=key, sample=sample, **options) as diff:
        result = diff.result
    if failed(result, fail_on):
        raise TablesDiffer("tables differ\n\n" + describe(result), result)
    return result
