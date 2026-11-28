"""rowdelta: diff two tables by key, fast, on DuckDB."""

__version__ = "0.2.0"

from rowdelta.engine import Diff, DiffError, Options, compare
from rowdelta.model import ColumnType, DiffResult, Duplicates, RowSample, SchemaDiff, SourceInfo
from rowdelta.testing import TablesDiffer, assert_same

__all__ = [
    "ColumnType",
    "Diff",
    "DiffError",
    "DiffResult",
    "Duplicates",
    "Options",
    "RowSample",
    "SchemaDiff",
    "SourceInfo",
    "TablesDiffer",
    "__version__",
    "assert_same",
    "compare",
]
