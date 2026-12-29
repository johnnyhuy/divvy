# Divvy

- Work clean-room. Follow ROADMAP.md and .gitignore. Use only synthetic fixtures.
  Never commit real trades, broker exports or credentials.
- Use Decimal and round each parcel gain to cents with ROUND_HALF_UP before
  aggregation. Preserve the exact FY2025/26 totals in tests/fy2026_totals.json.
- Run `ruff check .`, `python tests/test_cgt.py`, `python -m pytest` and
  `node --check divvy_ui/static/app.js`. Run the Playwright smoke test for
  changes to divvy_ui/ (see CONTRIBUTING.md).
- Always capture screenshots or videos of completed work (synthetic data only:
  UI captures for UI changes; clean rendered verification/CLI/workflow captures
  for backend/CI changes) and keep temporary reports and captures out of Git.
  Publish PR evidence with
  `gh pr-artifact publish <pr> report.md --attach '<file>#<alt>'`.
  See `gh pr-artifact publish --help`, `CONTRIBUTING.md`, and verify the
  published evidence plus GitHub Actions artifacts from `.github/workflows/ci.yml`.
- Use Conventional Commit PR titles (`feat:`, `fix:`, `docs:`, `ci:`, `chore:`,
  `feat!:`) for Release Please changelogs. Stable CalVer releases are triggered
  manually via `.github/workflows/release-please.yml`, and nightly prereleases
  run via `.github/workflows/nightly.yml` (see CONTRIBUTING.md).
- Require the **Test and lint** check before merging into main. Squash merge only.
