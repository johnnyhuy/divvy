# Divvy

- Work clean-room. Follow ROADMAP.md and .gitignore. Use only synthetic fixtures.
  Never commit real trades, broker exports or credentials.
- Use Decimal and round each parcel gain to cents with ROUND_HALF_UP before
  aggregation. Preserve the exact FY2025/26 totals in tests/fy2026_totals.json.
- Run `ruff check .`, `python tests/test_cgt.py`, `python -m pytest` and
  `node --check divvy_ui/static/app.js`. Run the Playwright smoke test for
  changes to divvy_ui/ (see CONTRIBUTING.md).
- Keep temporary reports and captures out of Git. Publish verification reports
  and synthetic UI screenshots or videos with
  `gh pr-artifact publish <pr> report.md --attach '<file>#<alt>'`.
  See `gh pr-artifact publish --help`. Verify the published evidence and
  GitHub Actions artifacts from .github/workflows/ci.yml.
- Use Conventional Commit PR titles (`feat:`, `fix:`, `docs:`, `ci:`, `chore:`,
  `feat!:`) so Release Please can automate versioning and releases (see
  CONTRIBUTING.md).
- Require the **Test and lint** check before merging into main. Squash merge only.
