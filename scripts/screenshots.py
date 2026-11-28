"""Regenerate the README images from the example data: python scripts/screenshots.py"""

from __future__ import annotations

from pathlib import Path

from rich.console import Console
from rich.terminal_theme import MONOKAI

import rowdelta
from rowdelta.report import terminal

ROOT = Path(__file__).resolve().parent.parent
EX = ROOT / "examples"


def main() -> None:
    (ROOT / "docs").mkdir(exist_ok=True)
    with rowdelta.compare(
        EX / "customers_2026-10.csv",
        EX / "customers_2026-11.csv",
        key="customer_id",
        a_label="customers_2026-10.csv",
        b_label="customers_2026-11.csv",
    ) as d:
        con = Console(record=True, width=96, force_terminal=True, color_system="truecolor")
        terminal.render(d.result, con)
        con.save_svg(
            str(ROOT / "docs" / "terminal.svg"),
            title="rowdelta customers_2026-10.csv customers_2026-11.csv --key customer_id",
            theme=MONOKAI,
        )
    print("wrote docs/terminal.svg")


if __name__ == "__main__":
    main()
