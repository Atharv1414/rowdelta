"""rowdelta: diff two tables by key, fast, on DuckDB."""

from rowdelta.engine import Diff, DiffError, Options, compare
from rowdelta.model import ColumnType, DiffResult, Duplicates, RowSample, SchemaDiff, SourceInfo

__version__ = "0.1.0"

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
    "__version__",
    "compare",
]
