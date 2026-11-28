"""Plain data classes for a diff result. No DuckDB objects live here, so results are safe to keep and serialise."""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any, Literal

Status = Literal["added", "removed", "changed"]


@dataclass(frozen=True)
class ColumnType:
    name: str
    type: str


@dataclass(frozen=True)
class SourceInfo:
    """One side of the comparison."""

    label: str
    kind: str  # csv, parquet, json, sqlite, duckdb, dataframe, git, ...
    rows: int
    columns: tuple[ColumnType, ...]

    @property
    def column_names(self) -> tuple[str, ...]:
        return tuple(c.name for c in self.columns)


@dataclass(frozen=True)
class SchemaDiff:
    only_in_a: tuple[ColumnType, ...] = ()
    only_in_b: tuple[ColumnType, ...] = ()
    type_changes: tuple[tuple[str, str, str], ...] = ()  # (column, type in a, type in b)

    @property
    def changed(self) -> bool:
        return bool(self.only_in_a or self.only_in_b or self.type_changes)


@dataclass(frozen=True)
class Duplicates:
    """Keys that appear more than once on a side. Rows with these keys are left out of the row diff."""

    in_a: int = 0  # number of distinct keys duplicated in a
    in_b: int = 0
    sample: tuple[dict[str, Any], ...] = ()

    @property
    def any(self) -> bool:
        return bool(self.in_a or self.in_b)


@dataclass(frozen=True)
class RowSample:
    """One example row. For changed rows, `changes` maps column -> (before, after) for the columns that differ."""

    status: Status
    key: dict[str, Any]
    values: dict[str, Any] = field(default_factory=dict)
    changes: dict[str, tuple[Any, Any]] = field(default_factory=dict)


@dataclass(frozen=True)
class DiffResult:
    a: SourceInfo
    b: SourceInfo
    key: tuple[str, ...]
    keyless: bool
    schema: SchemaDiff
    compared_columns: tuple[str, ...]
    added: int
    removed: int
    changed: int
    unchanged: int
    column_changes: dict[str, int]
    duplicates: Duplicates
    null_keys: tuple[int, int]
    samples: dict[str, tuple[RowSample, ...]]
    elapsed: float
    options: dict[str, Any]

    @property
    def row_changes(self) -> int:
        return self.added + self.removed + self.changed

    @property
    def has_differences(self) -> bool:
        return self.row_changes > 0 or self.schema.changed

    @property
    def problems(self) -> list[str]:
        """Things that make the comparison incomplete: rows that could not be matched by key."""
        out = []
        if self.duplicates.in_a or self.duplicates.in_b:
            out.append(
                f"some key values appear more than once ({self.duplicates.in_a:,} in {self.a.label}, "
                f"{self.duplicates.in_b:,} in {self.b.label}); rows with these keys were left out"
            )
        if any(self.null_keys):
            out.append(
                f"rows with an empty key were left out ({self.null_keys[0]:,} in {self.a.label}, "
                f"{self.null_keys[1]:,} in {self.b.label})"
            )
        return out

    def to_dict(self) -> dict[str, Any]:
        from rowdelta import __version__

        def side(s: SourceInfo) -> dict[str, Any]:
            return {
                "label": s.label,
                "kind": s.kind,
                "rows": s.rows,
                "columns": [{"name": c.name, "type": c.type} for c in s.columns],
            }

        def sample(r: RowSample) -> dict[str, Any]:
            d: dict[str, Any] = {"key": r.key}
            if r.status == "changed":
                d["changes"] = {k: {"before": v[0], "after": v[1]} for k, v in r.changes.items()}
            else:
                d["values"] = r.values
            return d

        return {
            "rowdelta": __version__,
            "a": side(self.a),
            "b": side(self.b),
            "key": list(self.key),
            "keyless": self.keyless,
            "has_differences": self.has_differences,
            "summary": {
                "added": self.added,
                "removed": self.removed,
                "changed": self.changed,
                "unchanged": self.unchanged,
            },
            "schema": {
                "only_in_a": [{"name": c.name, "type": c.type} for c in self.schema.only_in_a],
                "only_in_b": [{"name": c.name, "type": c.type} for c in self.schema.only_in_b],
                "type_changes": [{"name": n, "a": ta, "b": tb} for n, ta, tb in self.schema.type_changes],
            },
            "compared_columns": list(self.compared_columns),
            "column_changes": self.column_changes,
            "problems": self.problems,
            "duplicates": {
                "in_a": self.duplicates.in_a,
                "in_b": self.duplicates.in_b,
                "sample": list(self.duplicates.sample),
            },
            "null_keys": {"a": self.null_keys[0], "b": self.null_keys[1]},
            "samples": {k: [sample(r) for r in v] for k, v in self.samples.items()},
            "options": self.options,
            "elapsed_seconds": round(self.elapsed, 3),
        }
