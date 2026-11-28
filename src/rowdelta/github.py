"""Post a report as a pull request comment, and update that same comment on later runs.

Used by the GitHub Action (`comment: true`); also runnable on its own inside a workflow:

    python -m rowdelta.github report.md --marker customers

Needs GITHUB_TOKEN (with pull-requests: write), GITHUB_REPOSITORY and GITHUB_EVENT_PATH, which GitHub
Actions provides. Uses only the standard library.
"""

from __future__ import annotations

import argparse
import json
import os
import sys
import urllib.error
import urllib.request
from collections.abc import Callable
from pathlib import Path
from typing import Any

LIMIT = 65_000  # GitHub's comment limit is 65,536 characters
MARKER = "<!-- rowdelta:{} -->"

Opener = Callable[..., Any]


def marker(name: str) -> str:
    safe = "".join(ch for ch in name if ch.isalnum() or ch in "-_.") or "default"
    return MARKER.format(safe)


def truncate(text: str, limit: int = LIMIT) -> str:
    """Fit a report into one comment, closing any <details> block the cut leaves open."""
    if len(text) <= limit:
        return text
    cut = text[: limit - 300]
    cut = cut[: cut.rfind("\n")] if "\n" in cut else cut
    open_blocks = cut.count("<details>") - cut.count("</details>")
    tail = "\n\n</details>" * max(0, open_blocks)
    return cut + tail + "\n\n_The report was too long for one comment; the job summary has all of it._\n"


def pr_number(event_path: str | None) -> int | None:
    """The pull request number from the workflow event, or None when the run is not for a pull request."""
    if not event_path or not Path(event_path).is_file():
        return None
    event = json.loads(Path(event_path).read_text(encoding="utf-8"))
    if isinstance(event.get("pull_request"), dict):
        return int(event["pull_request"]["number"])
    issue = event.get("issue")
    if isinstance(issue, dict) and issue.get("pull_request"):
        return int(issue["number"])
    return None


class GitHub:
    def __init__(
        self, token: str, api: str = "https://api.github.com", opener: Opener = urllib.request.urlopen
    ):
        self.token = token
        self.api = api.rstrip("/")
        self.opener = opener

    def call(self, method: str, path: str, body: dict[str, Any] | None = None) -> Any:
        req = urllib.request.Request(
            self.api + path,
            data=None if body is None else json.dumps(body).encode(),
            method=method,
            headers={
                "Authorization": f"Bearer {self.token}",
                "Accept": "application/vnd.github+json",
                "X-GitHub-Api-Version": "2022-11-28",
                "User-Agent": "rowdelta",
                "Content-Type": "application/json",
            },
        )
        with self.opener(req, timeout=30) as resp:
            raw = resp.read()
        return json.loads(raw) if raw else None

    def find(self, repo: str, number: int, tag: str) -> int | None:
        page = 1
        while True:
            items = self.call("GET", f"/repos/{repo}/issues/{number}/comments?per_page=100&page={page}")
            if not items:
                return None
            for c in items:
                if str(c.get("body", "")).startswith(tag):
                    return int(c["id"])
            if len(items) < 100:
                return None
            page += 1

    def upsert(self, repo: str, number: int, report: str, name: str = "default") -> tuple[str, int]:
        """Create the comment, or update the one this marker made before. Returns (action, comment id)."""
        tag = marker(name)
        body = f"{tag}\n{truncate(report)}"
        existing = self.find(repo, number, tag)
        if existing is not None:
            self.call("PATCH", f"/repos/{repo}/issues/comments/{existing}", {"body": body})
            return "updated", existing
        created = self.call("POST", f"/repos/{repo}/issues/{number}/comments", {"body": body})
        return "created", int(created["id"])


def main(
    argv: list[str] | None = None, env: dict[str, str] | None = None, opener: Opener | None = None
) -> int:
    p = argparse.ArgumentParser(prog="python -m rowdelta.github", description=__doc__.splitlines()[0])
    p.add_argument("report", help="Markdown file to post")
    p.add_argument(
        "--marker", default="default", help="name that tells this report's comment apart from others"
    )
    args = p.parse_args(argv)
    env = dict(os.environ) if env is None else env

    number = pr_number(env.get("GITHUB_EVENT_PATH"))
    if number is None:
        print("rowdelta: not a pull request run, so no comment was posted")
        return 0
    token, repo = env.get("GITHUB_TOKEN"), env.get("GITHUB_REPOSITORY")
    if not token or not repo:
        print("::warning title=rowdelta::GITHUB_TOKEN and GITHUB_REPOSITORY are needed to comment")
        return 0
    gh = GitHub(token, env.get("GITHUB_API_URL", "https://api.github.com"), opener or urllib.request.urlopen)
    try:
        action, cid = gh.upsert(repo, number, Path(args.report).read_text(encoding="utf-8"), args.marker)
    except urllib.error.HTTPError as e:
        hint = (
            (
                " The token cannot write here: add `permissions: pull-requests: write` to the job. "
                "Pull requests from forks get a read-only token."
            )
            if e.code in (403, 404)
            else ""
        )
        print(f"::warning title=rowdelta::could not comment on pull request #{number} (HTTP {e.code}).{hint}")
        return 0
    print(f"rowdelta: {action} comment {cid} on pull request #{number}")
    return 0


if __name__ == "__main__":  # pragma: no cover
    sys.exit(main())
