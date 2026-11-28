"""Which differences count as a failure: shared by --fail-on, the GitHub Action and assert_same()."""

from __future__ import annotations

from rowdelta.engine import DiffError
from rowdelta.model import DiffResult

FAIL_ON = frozenset({"any", "rows", "schema", "added", "removed", "changed", "none"})


def parse(rule: str | list[str] | tuple[str, ...]) -> set[str]:
    raw = rule.split(",") if isinstance(rule, str) else list(rule)
    parts = {x.strip() for x in raw if x.strip()}
    unknown = parts - FAIL_ON
    if unknown:
        raise DiffError(
            f"fail-on: unknown value(s) {', '.join(sorted(unknown))}; use {', '.join(sorted(FAIL_ON))}"
        )
    return parts


def failed(r: DiffResult, rule: str | list[str] | tuple[str, ...]) -> bool:
    """True when the result has any of the differences named in `rule` (comma-separated or a list)."""
    checks = {
        "any": r.has_differences,
        "rows": r.row_changes > 0,
        "schema": r.schema.changed,
        "added": r.added > 0,
        "removed": r.removed > 0,
        "changed": r.changed > 0,
        "none": False,
    }
    return any(checks[x] for x in parse(rule))
