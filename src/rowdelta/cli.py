"""Command line: rowdelta BEFORE AFTER --key id

Exit codes: 0 no differences, 1 differences found, 2 error (bad arguments, unreadable input).
"""

from __future__ import annotations

import argparse
import contextlib
import os
import sys
from pathlib import Path

from rich.console import Console

from rowdelta import __version__
from rowdelta.engine import DiffError, compare
from rowdelta.model import DiffResult
from rowdelta.report import html, markdown, terminal, to_json

EPILOG = """\
sources:
  file.csv / .tsv / .parquet / .json / .jsonl (also .gz), a Parquet glob such as "data/*.parquet",
  db.sqlite::table, db.duckdb::table, or REV:path for a file at a git revision (main:data/users.csv)

examples:
  rowdelta before.csv after.csv --key id
  rowdelta main:data/customers.csv data/customers.csv --key customer_id
  rowdelta old.parquet new.parquet --key order_id,line --atol 0.005 --ignore updated_at
  rowdelta a.csv b.csv --key id --format markdown --output diff.md
  rowdelta a.csv b.csv --key id --export changes.parquet

exit codes: 0 no differences, 1 differences found, 2 error
"""

FAIL_ON = {"any", "rows", "schema", "added", "removed", "changed", "none"}


def parser() -> argparse.ArgumentParser:
    p = argparse.ArgumentParser(
        prog="rowdelta",
        description="Diff two tables by key: added, removed and changed rows, column by column.",
        epilog=EPILOG,
        formatter_class=argparse.RawDescriptionHelpFormatter,
    )
    p.add_argument("before", help="the old table (A)")
    p.add_argument("after", help="the new table (B)")
    p.add_argument(
        "-k",
        "--key",
        action="append",
        default=[],
        help="column(s) that identify a row; repeat or comma-separate for a composite key",
    )
    p.add_argument("--keyless", action="store_true", help="compare whole rows as a multiset, without a key")
    g = p.add_argument_group("what to compare")
    g.add_argument("-c", "--columns", action="append", default=[], help="compare only these columns")
    g.add_argument("-i", "--ignore", action="append", default=[], help="leave these columns out")
    g.add_argument("--atol", type=float, default=0.0, help="absolute tolerance for numbers (e.g. 0.01)")
    g.add_argument("--rtol", type=float, default=0.0, help="relative tolerance for numbers (e.g. 1e-6)")
    g.add_argument("--ignore-case", action="store_true", help="treat text that differs only in case as equal")
    g.add_argument("--trim", action="store_true", help="ignore spaces at the start and end of text")
    g.add_argument("--where", help="SQL filter applied to both sides, e.g. \"country = 'GB'\"")
    o = p.add_argument_group("output")
    o.add_argument(
        "-f",
        "--format",
        choices=["terminal", "markdown", "json", "html"],
        default=None,
        help="report format (default: terminal, or taken from the --output extension)",
    )
    o.add_argument(
        "-o",
        "--output",
        action="append",
        help="write the report to a file instead of the screen; the format comes from the "
        "extension (.md, .json, .html, anything else is text). Repeat for several files",
    )
    o.add_argument("-n", "--sample", type=int, default=10, help="example rows to show per kind (default 10)")
    o.add_argument(
        "--export",
        metavar="FILE",
        help="write every added, removed and changed row, with before and after values, "
        "to .csv, .parquet or .json",
    )
    o.add_argument("--title", help="title for Markdown and HTML reports")
    o.add_argument("--labels", nargs=2, metavar=("A", "B"), help="names to show instead of the paths")
    o.add_argument("-q", "--quiet", action="store_true", help="print nothing; use the exit code")
    o.add_argument(
        "--fail-on",
        default="any",
        help="what counts as a difference for the exit code: any, rows, schema, added, removed, "
        "changed or none; comma-separate several (default: any)",
    )
    p.add_argument("--memory-limit", help="cap DuckDB's memory, e.g. 2GB; larger work spills to disk")
    p.add_argument("--no-color", action="store_true", help="plain text output")
    p.add_argument("-V", "--version", action="version", version=f"rowdelta {__version__}")
    return p


def failed(r: DiffResult, rule: str) -> bool:
    parts = {x.strip() for x in rule.split(",") if x.strip()}
    unknown = parts - FAIL_ON
    if unknown:
        raise DiffError(
            f"--fail-on: unknown value(s) {', '.join(sorted(unknown))}; use {', '.join(sorted(FAIL_ON))}"
        )
    checks = {
        "any": r.has_differences,
        "rows": r.row_changes > 0,
        "schema": r.schema.changed,
        "added": r.added > 0,
        "removed": r.removed > 0,
        "changed": r.changed > 0,
        "none": False,
    }
    return any(checks[x] for x in parts)


EXTENSIONS = {".md": "markdown", ".markdown": "markdown", ".json": "json", ".html": "html", ".htm": "html"}


def _write(result: DiffResult, fmt: str, path: str | None, title: str | None, color: bool) -> None:
    """Render one report to a file, or to stdout when path is None."""
    if fmt == "terminal":
        if path:
            with open(path, "w", encoding="utf-8") as f:
                terminal.render(result, Console(file=f, width=120, no_color=True))
        else:
            terminal.render(result, Console(no_color=not color))
        return
    text = {
        "markdown": lambda: markdown.render(result, title),
        "json": lambda: to_json(result),
        "html": lambda: html.render(result, title),
    }[fmt]()
    if path:
        Path(path).write_text(text, encoding="utf-8")
    else:
        sys.stdout.write(text if text.endswith("\n") else text + "\n")


def _utf8_streams() -> None:
    """Windows pipes default to a legacy code page that cannot print → or ✓; switch them to UTF-8."""
    for stream in (sys.stdout, sys.stderr):
        enc = (getattr(stream, "encoding", None) or "").lower().replace("-", "")
        if enc != "utf8" and hasattr(stream, "reconfigure") and not stream.isatty():
            with contextlib.suppress(OSError, ValueError):
                stream.reconfigure(encoding="utf-8")


def main(argv: list[str] | None = None) -> int:
    _utf8_streams()
    args = parser().parse_args(argv)
    err = Console(stderr=True, no_color=args.no_color or bool(os.environ.get("NO_COLOR")))
    labels = args.labels or (args.before, args.after)
    try:
        with compare(
            args.before,
            args.after,
            key=args.key or None,
            keyless=args.keyless,
            columns=args.columns or None,
            ignore=args.ignore or None,
            atol=args.atol,
            rtol=args.rtol,
            ignore_case=args.ignore_case,
            trim=args.trim,
            where=args.where,
            sample=args.sample,
            a_label=labels[0],
            b_label=labels[1],
            memory_limit=args.memory_limit,
        ) as diff:
            result = diff.result
            exported = diff.export(args.export) if args.export else None
            code = 1 if failed(result, args.fail_on) else 0
    except DiffError as e:
        err.print(f"[bold red]rowdelta:[/] {e}")
        return 2
    except KeyboardInterrupt:
        err.print("[bold red]rowdelta:[/] interrupted")
        return 130

    color = not (args.no_color or os.environ.get("NO_COLOR"))
    outputs: list[str] = args.output or []
    for path in outputs:
        single = args.format if args.format and len(outputs) == 1 else None
        _write(
            result, single or EXTENSIONS.get(Path(path).suffix.lower(), "terminal"), path, args.title, color
        )
        if not args.quiet:
            err.print(f"[dim]report written to {path}[/]")
    if not outputs and not args.quiet:
        _write(result, args.format or "terminal", None, args.title, color)
    if exported is not None and not args.quiet:
        err.print(f"[dim]{exported:,} rows written to {args.export}[/]")
    return code


if __name__ == "__main__":  # pragma: no cover
    sys.exit(main())
