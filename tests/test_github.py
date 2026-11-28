"""The pull request comment code, against a small fake of the GitHub REST API."""

from __future__ import annotations

import json
import threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from typing import Any

import pytest

from rowdelta.github import GitHub, main, marker, pr_number, truncate


class FakeGitHub:
    def __init__(self, deny: int | None = None):
        self.comments: dict[int, dict[str, Any]] = {}
        self.next_id = 1000
        self.calls: list[tuple[str, str]] = []
        self.auth: set[str] = set()
        self.deny = deny
        fake = self

        class Handler(BaseHTTPRequestHandler):
            def log_message(self, *a: Any) -> None:
                pass

            def _send(self, code: int, body: Any) -> None:
                data = json.dumps(body).encode()
                self.send_response(code)
                self.send_header("Content-Type", "application/json")
                self.send_header("Content-Length", str(len(data)))
                self.end_headers()
                self.wfile.write(data)

            def _body(self) -> dict[str, Any]:
                n = int(self.headers.get("Content-Length") or 0)
                return json.loads(self.rfile.read(n) or b"{}")

            def do_GET(self) -> None:
                fake.calls.append(("GET", self.path))
                fake.auth.add(self.headers.get("Authorization", ""))
                path, _, query = self.path.partition("?")
                page = int(dict(p.split("=") for p in query.split("&"))["page"])
                pr = int(path.split("/")[5])
                mine = [c for c in fake.comments.values() if c["pr"] == pr]
                self._send(200, mine[(page - 1) * 100 : page * 100])

            def do_POST(self) -> None:
                fake.calls.append(("POST", self.path))
                if fake.deny:
                    self._send(fake.deny, {"message": "Resource not accessible by integration"})
                    return
                pr = int(self.path.split("/")[5])
                fake.next_id += 1
                fake.comments[fake.next_id] = {"id": fake.next_id, "pr": pr, "body": self._body()["body"]}
                self._send(201, fake.comments[fake.next_id])

            def do_PATCH(self) -> None:
                fake.calls.append(("PATCH", self.path))
                cid = int(self.path.rsplit("/", 1)[1])
                fake.comments[cid]["body"] = self._body()["body"]
                self._send(200, fake.comments[cid])

        self.server = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
        self.url = f"http://127.0.0.1:{self.server.server_address[1]}"
        threading.Thread(target=self.server.serve_forever, daemon=True).start()


@pytest.fixture
def fake():
    f = FakeGitHub()
    yield f
    f.server.shutdown()


def event(tmp_path: Path, payload: dict[str, Any]) -> str:
    p = tmp_path / "event.json"
    p.write_text(json.dumps(payload))
    return str(p)


def test_create_then_update_the_same_comment(fake):
    gh = GitHub("t0ken", fake.url)
    assert gh.upsert("o/r", 7, "### first") == ("created", 1001)
    assert gh.upsert("o/r", 7, "### second") == ("updated", 1001)
    assert len(fake.comments) == 1
    assert fake.comments[1001]["body"] == f"{marker('default')}\n### second"
    assert fake.auth == {"Bearer t0ken"}


def test_markers_keep_reports_apart_and_other_comments_are_left_alone(fake):
    fake.comments[5] = {"id": 5, "pr": 7, "body": "LGTM, nice work"}
    gh = GitHub("t", fake.url)
    gh.upsert("o/r", 7, "customers", "customers")
    gh.upsert("o/r", 7, "orders", "orders")
    gh.upsert("o/r", 7, "customers v2", "customers")
    bodies = sorted(c["body"] for c in fake.comments.values())
    assert bodies == sorted(
        ["LGTM, nice work", f"{marker('customers')}\ncustomers v2", f"{marker('orders')}\norders"]
    )


def test_finds_comments_beyond_the_first_page(fake):
    for i in range(150):
        fake.comments[i] = {"id": i, "pr": 9, "body": f"chatter {i}"}
    fake.comments[999] = {"id": 999, "pr": 9, "body": f"{marker('default')}\nold"}
    assert GitHub("t", fake.url).upsert("o/r", 9, "new") == ("updated", 999)
    assert sum(1 for m, _ in fake.calls if m == "GET") == 2


def test_main_posts_on_pull_requests(fake, tmp_path: Path, capsys):
    report = tmp_path / "r.md"
    report.write_text("### rowdelta: differences found\n")
    env = {
        "GITHUB_TOKEN": "t",
        "GITHUB_REPOSITORY": "o/r",
        "GITHUB_API_URL": fake.url,
        "GITHUB_EVENT_PATH": event(tmp_path, {"pull_request": {"number": 3}}),
    }
    assert main([str(report)], env) == 0
    assert "created comment" in capsys.readouterr().out
    assert main([str(report)], env) == 0
    assert "updated comment" in capsys.readouterr().out
    assert len(fake.comments) == 1


def test_main_skips_quietly_outside_pull_requests(tmp_path: Path, capsys):
    report = tmp_path / "r.md"
    report.write_text("x")
    assert main([str(report)], {"GITHUB_EVENT_PATH": event(tmp_path, {"push": {}})}) == 0
    assert "not a pull request" in capsys.readouterr().out
    env = {"GITHUB_EVENT_PATH": event(tmp_path, {"pull_request": {"number": 1}})}
    assert main([str(report)], env) == 0
    assert "GITHUB_TOKEN" in capsys.readouterr().out


def test_read_only_tokens_warn_instead_of_failing(tmp_path: Path, capsys):
    f = FakeGitHub(deny=403)
    try:
        report = tmp_path / "r.md"
        report.write_text("x")
        env = {
            "GITHUB_TOKEN": "t",
            "GITHUB_REPOSITORY": "o/r",
            "GITHUB_API_URL": f.url,
            "GITHUB_EVENT_PATH": event(tmp_path, {"pull_request": {"number": 2}}),
        }
        assert main([str(report)], env) == 0
        out = capsys.readouterr().out
        assert "::warning" in out and "pull-requests: write" in out
    finally:
        f.server.shutdown()


def test_pr_number_from_events(tmp_path: Path):
    assert pr_number(event(tmp_path, {"pull_request": {"number": 12}})) == 12
    assert (
        pr_number(event(tmp_path, {"issue": {"number": 4, "pull_request": {}}})) is None
    )  # empty = not a PR
    assert pr_number(event(tmp_path, {"issue": {"number": 4, "pull_request": {"url": "x"}}})) == 4
    assert pr_number(event(tmp_path, {"issue": {"number": 4}})) is None
    assert pr_number(None) is None
    assert pr_number(str(tmp_path / "missing.json")) is None


def test_truncate_keeps_markdown_valid():
    short = "### ok\n"
    assert truncate(short) == short
    long = "### head\n\n<details><summary>rows</summary>\n\n" + "| a | b |\n" * 20_000
    out = truncate(long, limit=5_000)
    assert len(out) <= 5_000
    assert out.count("<details>") == out.count("</details>")
    assert out.endswith("has all of it._\n")


def test_marker_names_are_sanitised():
    assert marker("customers") == "<!-- rowdelta:customers -->"
    assert marker("a b --> <x>") == "<!-- rowdelta:ab--x -->"
    assert marker("") == "<!-- rowdelta:default -->"
