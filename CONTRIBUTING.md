# Contributing

Thanks for helping. Bug reports with a small example (two tiny CSVs and the command you ran) are the most
useful thing you can send.

## Set up

```bash
git clone https://github.com/Atharv1414/rowdelta && cd rowdelta
python -m venv .venv && source .venv/bin/activate
pip install -e ".[dev]"
```

## Checks

```bash
ruff check . && ruff format --check .
mypy src
pytest --cov
```

CI runs these on Linux (Python 3.10 to 3.13), macOS and Windows, and once more against the oldest
supported DuckDB (1.1). It also runs the GitHub Action against the example data.

## Where things are

| Path | What |
|---|---|
| `src/rowdelta/engine.py` | The diff: SQL generation, matching, samples, export |
| `src/rowdelta/sources.py` | Reading files, database tables, git revisions and DataFrames |
| `src/rowdelta/model.py` | Result data classes and `to_dict()` |
| `src/rowdelta/report/` | Terminal, Markdown, HTML and JSON output |
| `src/rowdelta/cli.py` | The command line |
| `action.yml` | The GitHub Action |
| `tests/test_property.py` | Hypothesis tests against a plain-Python reference diff |

## Guidelines

- Every behaviour change needs a test. If it touches matching or comparison, add a case to the property
  tests too.
- Keep the heavy work in SQL. Python should only build queries and read small results.
- Quote identifiers with `q()` and string literals with `lit()` from `sources.py`; never paste user input
  into SQL directly. (`--where` is the one deliberate exception: it is SQL by design.)
- Error messages should say what to do next, in plain words.
- Update `CHANGELOG.md` under "Unreleased".

## Releasing

1. Update the version in `src/rowdelta/__init__.py` and the changelog.
2. Tag `vX.Y.Z` and move the `v0` tag (used by the GitHub Action) to the same commit.
3. Create a GitHub release from the tag. The `publish` workflow then builds the package, checks that the
   tag matches the version, and uploads it to PyPI through trusted publishing (no token is stored).
