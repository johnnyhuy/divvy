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

Also run `ruff check .`, `node --check divvy_ui/static/app.js` (and each file in
`divvy_ui/static/js/`) and `node --test tests/js/*.test.mjs`. Follow
[AGENTS.md](AGENTS.md). For UI changes, install Playwright and capture the demo.

```bash
python -m pip install playwright
python -m playwright install chromium
proof=$(mktemp -d)
DIVVY_UI_SMOKE=1 DIVVY_UI_SMOKE_DIR="$proof" python -m pytest tests/test_ui_smoke.py tests/test_ui_tasks.py
```

## PR evidence

Every PR needs both items below. Capture the synthetic UI for UI changes or
render a clean docs, CLI or workflow check otherwise. Keep reports and captures
outside Git. Never host proof on releases or expose private data, credentials
or personal paths. Fence and redact log excerpts.

1. Attach a visual directly with `gh pr edit <pr> --attach 'proof.png#Description'`.
   For generated bodies use `gh pr comment <pr> --attach 'proof.png#Description'`.
2. Record commands and results in Markdown and reference the capture with
   `![Description](./proof.png)`. Compare the full tested SHA with
   `gh pr view <pr> --json headRefOid`. Retest if the head changed. From the
   evidence directory, publish once or edit the existing report after updates.

   ```sh
   gh pr-artifact publish <pr> report.md --commit <sha> --attach ./proof.png
   gh pr-artifact edit <pr> <id> --body-file report.md --commit <sha> --attach ./proof.png
   ```

Check each command's `--help` for attachment support. Even on error, read back
the body or comment (`gh pr view <pr> --json body,comments`) and report
(`gh pr-artifact list <pr>` and `gh pr-artifact view <pr> <id>`). Confirm the
tested commit and each visual loads once per destination. Preserve successful
links and retry only missing files on the existing post or report.

Verify the Actions JUnit, coverage and synthetic screenshot artifacts.
Wait for the required **Test and lint** check. Use only squash merges into `main`.

## Releases

Releases are automated with [Release Please](https://github.com/googleapis/release-please)
via `.github/workflows/release-please.yml`, configured by
`release-please-config.json` and `.release-please-manifest.json`.

Use Conventional Commit PR titles because PRs are squash-merged into `main`
and Release Please derives version bumps and `CHANGELOG.md` entries from the
commit history:

- `feat:` new user-facing capability
- `fix:` bug fix
- `chore:`, `docs:`, `ci:` maintenance, documentation, or workflow changes
- `feat!:` (or a `BREAKING CHANGE:` footer) breaking change

While the package is pre-1.0 (`bump-minor-pre-major` and
`bump-patch-for-minor-pre-major` enabled), `feat:` bumps the patch version and
breaking changes bump the minor version.

When releasable commits land on `main`, Release Please opens or updates a
release PR that bumps `[project].version` in `pyproject.toml`, updates
`.release-please-manifest.json`, and updates `CHANGELOG.md`. Merging that
release PR creates the `vX.Y.Z` tag and GitHub Release, then automatically
runs the `build-and-attach` job to verify `pyproject.toml`, run Ruff and the
test suite, build the sdist and wheel, and attach them to the GitHub Release.

The workflow uses the default `GITHUB_TOKEN` with `permissions: {}` at the top
level. `release-please` requests only `contents: write` and
`pull-requests: write`, and `build-and-attach` requests only `contents: write`.
