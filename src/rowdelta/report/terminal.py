"""Readable terminal output with rich."""

from __future__ import annotations

from rich import box
from rich.console import Console, Group, RenderableType
from rich.padding import Padding
from rich.table import Table
from rich.text import Text

from rowdelta.model import DiffResult
from rowdelta.report import key_text, pct, show

GREEN, RED, YELLOW, DIM = "green", "red", "yellow", "dim"


def _heading(text: str) -> Text:
    return Text(text.upper(), style="bold")


def _bar(n: int, top: int, width: int = 24) -> Text:
    filled = 0 if top == 0 else max(1, round(width * n / top))
    return Text("█" * filled, style=YELLOW) + Text("·" * (width - filled), style=DIM)


def render(result: DiffResult, console: Console | None = None) -> None:
    console = console or Console()
    console.print(build(result))


def build(r: DiffResult) -> RenderableType:
    parts: list[RenderableType] = []

    title = Text.assemble(
        ("rowdelta ", "bold"),
        (r.a.label, "cyan"),
        (" → ", DIM),
        (r.b.label, "cyan"),
    )
    meta = Text.assemble(
        ("key ", DIM),
        (", ".join(r.key) if r.key else "none (whole rows)", "bold"),
        ("   rows ", DIM),
        (f"{r.a.rows:,} → {r.b.rows:,}", ""),
        ("   columns compared ", DIM),
        (f"{len(r.compared_columns)}", ""),
        ("   ", ""),
        (f"{r.elapsed:.2f}s", DIM),
    )
    parts += [title, meta, Text("")]

    base = max(r.a.rows, r.b.rows)
    summary = Table(box=box.SIMPLE_HEAD, show_edge=False, pad_edge=False, padding=(0, 2, 0, 0))
    summary.add_column("rows")
    summary.add_column("count", justify="right")
    summary.add_column("share", justify="right", style=DIM)
    summary.add_row(Text("+ added", style=GREEN), f"{r.added:,}", pct(r.added, base))
    summary.add_row(Text("− removed", style=RED), f"{r.removed:,}", pct(r.removed, base))
    if not r.keyless:
        summary.add_row(Text("~ changed", style=YELLOW), f"{r.changed:,}", pct(r.changed, base))
    summary.add_row(Text("= unchanged", style=DIM), f"{r.unchanged:,}", pct(r.unchanged, base))
    parts += [summary, Text("")]

    if r.schema.changed:
        parts.append(_heading("Schema"))
        t = Table.grid(padding=(0, 2))
        for ct in r.schema.only_in_b:
            t.add_row(
                Text("+", style=GREEN),
                ct.name,
                Text(ct.type, style=DIM),
                Text(f"only in {r.b.label}", style=DIM),
            )
        for ct in r.schema.only_in_a:
            t.add_row(
                Text("−", style=RED),
                ct.name,
                Text(ct.type, style=DIM),
                Text(f"only in {r.a.label}", style=DIM),
            )
        for name, ta, tb in r.schema.type_changes:
            t.add_row(Text("~", style=YELLOW), name, Text(f"{ta} → {tb}", style=DIM), "")
        parts += [Padding(t, (0, 0, 0, 2)), Text("")]

    if r.column_changes:
        parts.append(_heading("Changed columns"))
        t = Table.grid(padding=(0, 2))
        top = max(r.column_changes.values())
        for col, n in r.column_changes.items():
            t.add_row(col, Text(f"{n:,}", justify="right"), _bar(n, top), Text(pct(n, r.changed), style=DIM))
        parts += [Padding(t, (0, 0, 0, 2)), Text("")]

    changed = r.samples.get("changed", ())
    if changed:
        parts.append(_heading(f"Changed rows ({len(changed)} of {r.changed:,})"))
        t = Table(box=box.SIMPLE_HEAD, show_edge=False, pad_edge=False)
        t.add_column("key", style="bold")
        t.add_column("column")
        t.add_column("before", style=RED)
        t.add_column("after", style=GREEN)
        for s in changed:
            first = True
            for col, (before, after) in s.changes.items():
                t.add_row(key_text(s.key) if first else "", col, show(before), show(after))
                first = False
        parts += [Padding(t, (0, 0, 0, 2)), Text("")]

    for status, label, style, total in (
        ("added", "Added rows", GREEN, r.added),
        ("removed", "Removed rows", RED, r.removed),
    ):
        rows = r.samples.get(status, ())
        if not rows:
            continue
        parts.append(_heading(f"{label} ({len(rows)} of {total:,})"))
        t = Table(box=box.SIMPLE_HEAD, show_edge=False, pad_edge=False, header_style="bold")
        keys = list(rows[0].key)
        cols = list(rows[0].values)[: max(0, 6 - len(keys))]
        for k in keys:
            t.add_column(k, style=style)
        for c in cols:
            t.add_column(c)
        for s in rows:
            t.add_row(*[show(s.key[k]) for k in keys], *[show(s.values.get(c)) for c in cols])
        parts += [Padding(t, (0, 0, 0, 2)), Text("")]

    for p in r.problems:
        parts.append(Text.assemble(("! ", "bold yellow"), (p, YELLOW)))
    if r.problems:
        parts.append(Text(""))

    if r.has_differences:
        what = []
        if r.row_changes:
            what.append(f"{r.row_changes:,} row{'s' if r.row_changes != 1 else ''}")
        if r.schema.changed:
            what.append("the schema")
        parts.append(Text.assemble(("✗ ", "bold red"), (f"Differences in {' and '.join(what)}.", "bold")))
    else:
        parts.append(
            Text.assemble(("✓ ", "bold green"), (f"No differences in {r.unchanged:,} matched rows.", "bold"))
        )
    return Group(*parts)
