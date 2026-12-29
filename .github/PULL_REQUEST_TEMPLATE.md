## Changes

## Verification

- [ ] Run `ruff check .`, `python tests/test_cgt.py`, `python -m pytest` and `node --check divvy_ui/static/app.js`. Record results.
- [ ] Run `DIVVY_UI_SMOKE=1 python -m pytest tests/test_ui_smoke.py` for UI changes.
- [ ] Preserve exact FY2025/26 totals and use synthetic data only.
- [ ] Attach the report and applicable synthetic captures with `gh pr-artifact publish`. Verify Actions artifacts.
