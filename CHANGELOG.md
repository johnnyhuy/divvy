# Changelog

All notable changes to this project are documented in this file.

The format follows [Keep a Changelog](https://keepachangelog.com/en/1.1.0/),
and this project uses [Semantic Versioning](https://semver.org/).

## [0.1.1](https://github.com/johnnyhuy/divvy/compare/v0.1.0...v0.1.1) (2026-12-30)


### Features

* add annualised performance and currency contribution engine ([#41](https://github.com/johnnyhuy/divvy/issues/41)) ([df77584](https://github.com/johnnyhuy/divvy/commit/df775841c72f805b16b5f5ac21c629147ba499ff))
* add CommSec, SelfWealth, Pearler and generic CSV import ([#29](https://github.com/johnnyhuy/divvy/issues/29)) ([b05adf5](https://github.com/johnnyhuy/divvy/commit/b05adf5e3b76eb83d5e1bc1f18132a6d6f2ab724)), refs [#13](https://github.com/johnnyhuy/divvy/issues/13) [#33](https://github.com/johnnyhuy/divvy/issues/33)
* add Docker Compose self-hosting with persistent volume and healthcheck ([#32](https://github.com/johnnyhuy/divvy/issues/32)) ([da4afb0](https://github.com/johnnyhuy/divvy/commit/da4afb058c917518c47f24919ee8e48d85b3b9c9))
* add installable Web/PWA shell with offline synthetic demo ([#26](https://github.com/johnnyhuy/divvy/issues/26)) ([d4d1a86](https://github.com/johnnyhuy/divvy/commit/d4d1a86113e8008586c312a0c75432c5363891fe))
* isolate local portfolios and tax inputs by owner ([#40](https://github.com/johnnyhuy/divvy/issues/40)) ([4b7dcce](https://github.com/johnnyhuy/divvy/commit/4b7dcce483d292ce847a701deaa62cfb9f53c358))


### Documentation

* require direct PR visuals and a report for the tested commit ([#47](https://github.com/johnnyhuy/divvy/issues/47)) ([d278ffb](https://github.com/johnnyhuy/divvy/commit/d278ffb830785fc93162dc0a2a598b56b274a992))
* require direct PR visuals and a tested commit report ([d278ffb](https://github.com/johnnyhuy/divvy/commit/d278ffb830785fc93162dc0a2a598b56b274a992))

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
