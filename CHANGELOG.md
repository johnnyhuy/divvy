# Changelog

All notable changes to this project are documented in this file.

The format follows [Keep a Changelog](https://keepachangelog.com/en/1.1.0/),
and this project uses [Semantic Versioning](https://semver.org/).

## [Unreleased]

### Changed

- Renamed the project to divvy. The installable package name is `divvyau`.
  The local UI module is `divvy_ui`.

### Added

- Input guards refuse oversells, missing or invalid FX on non-AUD trades,
  and negative quantities, prices, fees or parcels, with a clear error
  instead of a partial CGT report.
- Parcel matching methods beyond FIFO: LIFO, min-CGT, max-discount and
  specific-parcel, with `--compare` to show 18H/18A/18V side by side
  before a method is locked for the financial year.
- Persisted loss carry-forward: `--from-fy/--to-fy` multi-year runs chain
  18V automatically (including quiet years), and `--loss-state` persists
  per-FY brought-forward/carried-forward losses to a private JSON file so
  later single-year runs pick up the previous year's 18V without a manual
  `--prior-losses` flag (now a first-year seed only). Gaps, contradictions
  and stale downstream years are refused, never silently reset.
- Ruff lint configuration, GitHub Actions CI (tests + lint), and a tagged
  GitHub Release workflow that attaches the sdist and wheel.

## [0.1.0] - 2026-12-25

### Added

- Australian CGT calculator with synthetic FY2026 validation totals
  (18H $10,000.00, net 18A $6,210.24). No personal trade data is stored
  in this repository.
