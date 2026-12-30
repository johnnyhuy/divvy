## Changes

## Verification

- [ ] Run `ruff check .`, `python tests/test_cgt.py`, `python -m pytest` and `node --check divvy_ui/static/app.js`. Record results.
- [ ] Run `DIVVY_UI_SMOKE=1 python -m pytest tests/test_ui_smoke.py` for UI changes.
- [ ] Preserve exact FY2025/26 totals and use synthetic data only.
- [ ] Attach a synthetic visual with `gh pr edit --attach` or `gh pr comment --attach` for generated bodies.
- [ ] Publish the commands and results report on the tested PR head with `gh pr-artifact publish --attach` or update it with `edit --attach`.
- [ ] Keep private data out and proof outside Git and releases. Verify both uploads, retry only missing files and check Actions artifacts and **Test and lint**.
