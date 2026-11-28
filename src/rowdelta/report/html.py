"""A single self-contained HTML report. Every value is escaped."""

from __future__ import annotations

from html import escape

from rowdelta import __version__
from rowdelta.model import DiffResult
from rowdelta.report import key_text, pct, show

CSS = """
:root{--bg:#fafaf8;--fg:#121316;--mut:#5b5f68;--rule:#dcdcd6;--add:#0b7a43;--del:#b42318;--chg:#9a6700;
--addbg:#e7f5ec;--delbg:#fdecea;--chgbg:#fff5d6;font-family:ui-sans-serif,system-ui,-apple-system,"Segoe UI",sans-serif}
@media (prefers-color-scheme:dark){:root{--bg:#0f1012;--fg:#ecedef;--mut:#a3a7b0;--rule:#2a2d33;--add:#4ad08a;
--del:#ff7b72;--chg:#e3b341;--addbg:#10261b;--delbg:#2c1414;--chgbg:#2a220c}}
*{box-sizing:border-box}body{margin:0;background:var(--bg);color:var(--fg);line-height:1.5}
main{max-width:1100px;margin:0 auto;padding:32px 20px 64px}
h1{font-size:1.6rem;margin:0 0 4px;letter-spacing:-.01em}h2{font-size:.78rem;text-transform:uppercase;
letter-spacing:.08em;color:var(--mut);margin:36px 0 10px;padding-bottom:8px;border-bottom:1px solid var(--fg)}
.meta{color:var(--mut);font-size:.92rem}code,.mono{font-family:ui-monospace,SFMono-Regular,Menlo,monospace;font-size:.86em}
.cards{display:grid;grid-template-columns:repeat(auto-fit,minmax(170px,1fr));gap:12px;margin-top:24px}
.card{border:1px solid var(--rule);padding:14px 16px}.card b{display:block;font-size:1.9rem;line-height:1.1}
.card span{color:var(--mut);font-size:.85rem}.add b{color:var(--add)}.del b{color:var(--del)}.chg b{color:var(--chg)}
.verdict{margin-top:20px;padding:10px 14px;font-weight:600;border-left:4px solid var(--del);background:var(--delbg)}
.verdict.ok{border-color:var(--add);background:var(--addbg)}
.warn{padding:10px 14px;border-left:4px solid var(--chg);background:var(--chgbg);margin:8px 0}
.scroll{overflow-x:auto}table{border-collapse:collapse;width:100%;font-size:.9rem}
th{text-align:left;font-weight:600;color:var(--mut);border-bottom:1px solid var(--fg);padding:6px 12px 6px 0}
td{border-bottom:1px solid var(--rule);padding:6px 12px 6px 0;vertical-align:top}
td.before{color:var(--del)}td.after{color:var(--add)}.bar{height:8px;background:var(--chg);min-width:2px}
.n{text-align:right;font-variant-numeric:tabular-nums}footer{margin-top:48px;color:var(--mut);font-size:.8rem}
"""


def _e(v: object) -> str:
    """Escape a data value; NULLs and edge spaces stay visible."""
    return escape(show(v))


def render(r: DiffResult, title: str | None = None) -> str:
    base = max(r.a.rows, r.b.rows)
    h: list[str] = []
    h.append("<!doctype html><html lang='en'><head><meta charset='utf-8'>")
    h.append("<meta name='viewport' content='width=device-width,initial-scale=1'>")
    h.append(f"<title>{escape(title or 'rowdelta report')}</title><style>{CSS}</style></head><body><main>")
    h.append(f"<h1>{escape(title or 'rowdelta report')}</h1>")
    key = ", ".join(r.key) if r.key else "none (whole rows)"
    h.append(
        f"<p class='meta'><code>{escape(r.a.label)}</code> → <code>{escape(r.b.label)}</code> · key "
        f"<b>{escape(key)}</b> · {r.a.rows:,} → {r.b.rows:,} rows · "
        f"{len(r.compared_columns)} columns compared · {r.elapsed:.2f}s</p>"
    )

    cards = [("add", "added", r.added), ("del", "removed", r.removed)]
    if not r.keyless:
        cards.append(("chg", "changed", r.changed))
    cards.append(("", "unchanged", r.unchanged))
    h.append("<div class='cards'>")
    for cls, label, n in cards:
        h.append(f"<div class='card {cls}'><b>{n:,}</b><span>{label} · {pct(n, base)}</span></div>")
    h.append("</div>")
    if r.has_differences:
        h.append(
            f"<p class='verdict'>Differences found in {r.row_changes:,} rows"
            f"{' and the schema' if r.schema.changed else ''}.</p>"
        )
    else:
        h.append(f"<p class='verdict ok'>No differences in {r.unchanged:,} matched rows.</p>")
    for p in r.problems:
        h.append(f"<p class='warn'>{escape(p)}</p>")

    if r.schema.changed:
        h.append(
            "<h2>Schema</h2><div class='scroll'><table><tr><th>Change</th><th>Column</th><th>Type</th></tr>"
        )
        for ct in r.schema.only_in_b:
            h.append(
                f"<tr><td>added</td><td class='mono'>{escape(ct.name)}</td><td>{escape(ct.type)}</td></tr>"
            )
        for ct in r.schema.only_in_a:
            h.append(
                f"<tr><td>removed</td><td class='mono'>{escape(ct.name)}</td><td>{escape(ct.type)}</td></tr>"
            )
        for tname, ta, tb in r.schema.type_changes:
            h.append(
                f"<tr><td>type changed</td><td class='mono'>{escape(tname)}</td>"
                f"<td>{escape(ta)} → {escape(tb)}</td></tr>"
            )
        h.append("</table></div>")

    if r.column_changes:
        top = max(r.column_changes.values())
        h.append(
            "<h2>Changed columns</h2><div class='scroll'><table>"
            "<tr><th>Column</th><th class='n'>Rows</th><th class='n'>Share</th><th style='width:40%'></th></tr>"
        )
        for c, n in r.column_changes.items():
            w = max(1, round(100 * n / top))
            h.append(
                f"<tr><td class='mono'>{escape(c)}</td><td class='n'>{n:,}</td>"
                f"<td class='n'>{pct(n, r.changed)}</td><td><div class='bar' style='width:{w}%'></div></td></tr>"
            )
        h.append("</table></div>")

    changed = r.samples.get("changed", ())
    if changed:
        h.append(
            f"<h2>Changed rows · first {len(changed)} of {r.changed:,}</h2><div class='scroll'><table>"
            "<tr><th>Key</th><th>Column</th><th>Before</th><th>After</th></tr>"
        )
        for s in changed:
            for i, (col, (before, after)) in enumerate(s.changes.items()):
                k = escape(key_text(s.key)) if i == 0 else ""
                h.append(
                    f"<tr><td class='mono'>{k}</td><td class='mono'>{escape(col)}</td>"
                    f"<td class='before mono'>{_e(before)}</td><td class='after mono'>{_e(after)}</td></tr>"
                )
        h.append("</table></div>")

    for status, label, total in (("added", "Added rows", r.added), ("removed", "Removed rows", r.removed)):
        rows = r.samples.get(status, ())
        if not rows:
            continue
        keys = list(rows[0].key)
        cols = list(rows[0].values)
        h.append(f"<h2>{label} · first {len(rows)} of {total:,}</h2><div class='scroll'><table><tr>")
        h.append("".join(f"<th>{escape(c)}</th>" for c in keys + cols) + "</tr>")
        for s in rows:
            vals = [s.key[k] for k in keys] + [s.values.get(c) for c in cols]
            h.append("<tr>" + "".join(f"<td class='mono'>{_e(v)}</td>" for v in vals) + "</tr>")
        h.append("</table></div>")

    h.append(
        f"<footer>Generated by <a href='https://github.com/Atharv1414/rowdelta'>rowdelta</a> "
        f"{escape(__version__)}</footer></main></body></html>"
    )
    return "\n".join(h)
