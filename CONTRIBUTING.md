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
Wait for all five required checks (Test and lint, python (3.10), python (3.12), python (3.13) and ui-smoke). Use only squash merges into `main`.

## Releases

Use Conventional Commit PR titles because PRs are squash-merged into `main`
and Release Please builds `CHANGELOG.md` entries from the commit history:

- `feat:` new user-facing capability
- `fix:` bug fix
- `chore:`, `docs:`, `ci:` maintenance, documentation, or workflow changes
- `feat!:` (or a `BREAKING CHANGE:` footer) breaking change

### Stable CalVer releases (`vYYYY.M.PATCH`)

Stable releases are manual-only and use non-zero-padded PEP 440 / SemVer
CalVer (`YYYY.M.PATCH`, e.g. `2026.12.0`, `2027.1.0`) via
`.github/workflows/release-please.yml` and `scripts/calver.py`:

1. Go to **Actions → Release Please → Run workflow** on `main`.
2. Leave `version` blank to compute the next UTC `YYYY.M.PATCH` from existing
   `v*` tags (`YYYY.M.0` for the first release of the month, or
   `YYYY.M.(max_patch + 1)`), or supply an explicit non-zero-padded override.
3. Review and merge the generated `chore(main): release YYYY.M.PATCH` PR, which
   updates `[project].version` in `pyproject.toml` and `CHANGELOG.md`.
4. Merging that release PR creates the `vYYYY.M.PATCH` tag and GitHub Release
   (`skip-github-pull-request: true`), then runs `build-and-attach` to verify
   `pyproject.toml`, run Ruff and the test suite, build the sdist, wheel, and
   `SHA256SUMS.txt`, and attach them to the GitHub Release.

Normal PR merges into `main` never open release PRs or publish releases.

### Nightly GitHub prereleases (`nightly-YYYY.MM.DD`)

Nightly prereleases are automated via `.github/workflows/nightly.yml` on a
daily schedule (`0 16 * * *` UTC — 03:00 AEDT / 02:00 AEST) and can also be
triggered manually with `workflow_dispatch` (`force: true` by default):

- Scheduled runs skip cleanly when `main` has no new commits since the latest
  `nightly-*` tag.
- Lint (`ruff check .`), `python tests/test_cgt.py`, `python -m pytest`, and
  `node --check divvy_ui/static/app.js` run before any build or publish step.
- `scripts/calver.py next-nightly` computes a `nightly-YYYY.MM.DD` tag (adding
  `-2`, `-3`, ... on same-day reruns) and a canonical PEP 440 version
  `YYYY.M.D.devN`. The workflow patches `pyproject.toml` only inside the CI
  build environment (never committed back to `main`).
- Builds and attaches the sdist, wheel, and `SHA256SUMS.txt` to a GitHub
  prerelease (`--prerelease --latest=false`), keeping only the newest 14
  `nightly-*` prereleases and never modifying `v*` stable releases.

Both workflows use the default `GITHUB_TOKEN` with `permissions: {}` at the top
level and minimal per-job permissions (`contents: write`, plus
`pull-requests: write` for `release-please`).
