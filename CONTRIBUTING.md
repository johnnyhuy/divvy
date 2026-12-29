# Contributing

This repository holds calculator code and synthetic tests only. Never commit
`trades.csv`, broker exports, parcels files, or any real financial data.

The product name is **divvy**. The installable package name is `divvyau`
because the PyPI name `divvy` is already taken.

## Setup

```bash
python3 -m venv .venv
source .venv/bin/activate
python -m pip install -e ".[dev]"
```

Python 3.10 or newer is required. CI runs on Python 3.10, 3.12 and 3.13.

## Lint

Ruff is pinned in `pyproject.toml` (`ruff==0.17.8`). Configuration lives in
`[tool.ruff]` in that file and uses Ruff's default rule set.

```bash
ruff check .
```

Fix findings in code where the change is mechanical. If a rule is a poor fit
for this calculator, ignore it explicitly in `pyproject.toml` rather than
leaving CI red.

## Tests

The FY2026 fixture uses synthetic aggregate disposals, not personal trades.
Keep those totals exact: 18H `$10,000.00`, net 18A `$6,210.24`.

```bash
python tests/test_cgt.py
python -m pytest
```

Also run `ruff check .` and `node --check divvy_ui/static/app.js`. Follow
[AGENTS.md](AGENTS.md). For UI changes, install Playwright and capture the demo.

```bash
python -m pip install playwright
python -m playwright install chromium
proof=$(mktemp -d)
DIVVY_UI_SMOKE=1 DIVVY_UI_SMOKE_DIR="$proof" python -m pytest tests/test_ui_smoke.py
```

Keep evidence outside Git. Publish a Markdown report with commands and results
using `gh pr-artifact publish <pr> report.md --attach "$proof/holdings.png#Synthetic holdings"`.
Omit the attachment when there is no capture. Verify the published report and
the Actions JUnit, coverage and synthetic screenshot artifacts.
Wait for the required **Test and lint** check. Use only squash merges into `main`.

## Releases

Releases are cut from version tags. Do not create a tag until `main` is
ready.

1. Move the `[Unreleased]` notes in `CHANGELOG.md` into a new
   `## [X.Y.Z] - YYYY-MM-DD` section, and leave a fresh empty
   `[Unreleased]` heading.
2. Set the same `X.Y.Z` in `[project] version` in `pyproject.toml`.
3. Squash merge the release PR into `main` and update your local `main`.
4. Tag and push:

   ```bash
   git tag vX.Y.Z
   git push origin vX.Y.Z
   ```

The `Release` workflow runs on `v*.*.*` tags. It checks that the tag matches
`pyproject.toml`, builds the sdist and wheel, takes the matching
`CHANGELOG.md` section as the release notes, appends GitHub's generated
notes, and publishes a GitHub Release with the artefacts attached.

The workflow uses the default `GITHUB_TOKEN`. Only the publish job is
granted `contents: write`.
