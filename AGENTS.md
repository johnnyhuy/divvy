# Divvy

- Work clean-room. Follow .gitignore. Use only synthetic fixtures.
  Never commit real trades, broker exports or credentials.
- Use Decimal and round each parcel gain to cents with ROUND_HALF_UP before
  aggregation. Preserve the exact FY2025/26 totals in tests/fy2026_totals.json.
- Run `ruff check .`, `python tests/test_cgt.py`, `python -m pytest` and
  `node --check divvy_ui/static/app.js`. Run the Playwright smoke test for
  changes to divvy_ui/ (see CONTRIBUTING.md).
- Every PR needs both a direct visual (`gh pr edit --attach` or
  `gh pr comment --attach` for generated bodies) and a commands/results report
  on the tested head (`gh pr-artifact publish --attach` or `edit --attach`).
  Follow CONTRIBUTING.md. Keep synthetic captures and reports out of Git and
  releases. Verify both posts and CI artifacts from .github/workflows/ci.yml.
  After partial uploads retry only missing files, never duplicate successes.
- Use Conventional Commit PR titles (`feat:`, `fix:`, `docs:`, `ci:`, `chore:`,
  `feat!:`) for Release Please changelogs. Stable CalVer releases are triggered
  manually via `.github/workflows/release-please.yml`, and nightly prereleases
  run via `.github/workflows/nightly.yml` (see CONTRIBUTING.md).
- Require all five checks before merging into main (Test and lint, python (3.10),
  python (3.12), python (3.13) and ui-smoke). Squash merge only.
