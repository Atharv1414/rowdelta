# Changelog

## Unreleased

## 0.2.0 (2026-11-28)

- `assert_same()` for tests: fails with a readable diff, takes every `compare` option and `fail_on`, and
  raises `TablesDiffer` (an `AssertionError`) that carries the full result.
- GitHub Action: `comment: true` posts the report on the pull request and updates the same comment on
  later pushes. `comment-id` separates several reports; fork pull requests warn instead of failing. New
  `exit-code` output, and the check now fails only after the summary and comment are written.
- Published on PyPI: `pip install rowdelta`.

## 0.1.0 (2026-11-28)

First release.

- Keyed diff of two tables: added, removed, changed and unchanged rows, per-column change counts, and
  example rows with before and after values.
- Sources: CSV/TSV (also gzip and zstd), Parquet files and globs, JSON and JSON Lines, SQLite and DuckDB
  tables, files at a git revision (`REV:path`), and pandas, polars or Arrow data in Python.
- Composite keys; keys that are text on one side and numbers on the other.
- NULL-safe comparison, numeric tolerance (`--atol`, `--rtol`), `--trim`, `--ignore-case`, `--ignore`,
  `--columns` and `--where`.
- Schema diff: added and removed columns and type changes (width-only changes are ignored).
- Duplicate and empty keys are counted, reported and left out rather than mismatched.
- Keyless multiset mode.
- Reports for the terminal, Markdown, JSON and HTML; `--export` of every changed row to Parquet, CSV or JSON.
- Exit codes and `--fail-on` for CI, and a composite GitHub Action.
- Key suggestions when no key is given.
