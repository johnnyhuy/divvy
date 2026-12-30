# divvy roadmap

divvy is a local-first Australian tax tracker for investment holdings. The intended scope is general tax tracking: holdings, capital gains, income, EOFY labels and related reports.

Reporting concepts may be studied from public product descriptions. Implementation is clean-room from ATO rules and this repository's own behaviour. Do not copy third-party code, schemas, text, branding or proprietary data.

CSV and manual entry stay the source of truth. Real trade history, credentials and financial exports stay out of git. Tests and samples use synthetic data only.

## Current capabilities

- Parcel matching by FIFO (default), LIFO, min-CGT, max-discount or specific parcel, with a side-by-side method comparison
- Brokerage in cost base and deducted from proceeds
- Per-trade FX, including crypto quoted in AUD
- Splits and AMIT-style cost-base adjustments
- 50% CGT discount for parcels held more than 12 months, with configurable discount rates
- Loss offset against short-term gains first, then long-term gains
- EOFY labels 18H, 18A and 18V, including persisted multi-year loss carry-forward
- CLI calculator and a localhost-only UI for holdings, CGT summary and EOFY labels
- Decimal money maths with a documented rounding policy
- Income register for dividends and distributions (franked/unfranked, franking credits, foreign income + FITO, TFN withholding)
- Stake AUS and Wall St Investment Activity XLSX importer (preview, commit, undo)
- Financial-year historical cost reconciliation and local CSV export
- Opt-in cached Yahoo/CoinGecko prices and FX with manual overrides, valuing current holdings in AUD
- Shared core API v1 contract and local-first sync design (`docs/shared-core.md`)

## Planned work

Track implementation in [GitHub issues](https://github.com/johnnyhuy/divvy/issues). Acceptance for each item is a synthetic fixture test, with the FY2026 fixture totals kept exact.

### Tax core

- AMMA/AMIT, DRP and corporate actions ([#1](https://github.com/johnnyhuy/divvy/issues/1))
- EOFY tax pack and related reports ([#2](https://github.com/johnnyhuy/divvy/issues/2), [#9](https://github.com/johnnyhuy/divvy/issues/9))

### Import

File-first importers, with no stored broker credentials:

- Broker and Sharesight file importers ([#3](https://github.com/johnnyhuy/divvy/issues/3))
- IBKR Flex Query ([#12](https://github.com/johnnyhuy/divvy/issues/12))
- CommSec, SelfWealth, Pearler and generic CSV ([#13](https://github.com/johnnyhuy/divvy/issues/13))

### Optional providers

Connectors stay optional, off by default, and local-first. Evaluate them only with explicit user consent. Credentials never belong in git.

- Optional provider connectors ([#4](https://github.com/johnnyhuy/divvy/issues/4))
- SnapTrade spike for Stake AU ([#14](https://github.com/johnnyhuy/divvy/issues/14))
- Basiq/CDR spike for banks ([#15](https://github.com/johnnyhuy/divvy/issues/15))
- Crypto read-only connectors ([#16](https://github.com/johnnyhuy/divvy/issues/16))

Bank data can help reconcile cash and dividends. Parcel CGT still comes from trade history.

### Portfolio, apps and deploy

- Prices, holdings, unrealised CGT, what-if and performance ([#5](https://github.com/johnnyhuy/divvy/issues/5), [#10](https://github.com/johnnyhuy/divvy/issues/10), [#11](https://github.com/johnnyhuy/divvy/issues/11), [#18](https://github.com/johnnyhuy/divvy/issues/18))
- Web app and PWA ([#6](https://github.com/johnnyhuy/divvy/issues/6), [#17](https://github.com/johnnyhuy/divvy/issues/17))
- iOS and desktop apps ([#7](https://github.com/johnnyhuy/divvy/issues/7), [#8](https://github.com/johnnyhuy/divvy/issues/8))
- Self-host and deploy docs ([#19](https://github.com/johnnyhuy/divvy/issues/19), [#20](https://github.com/johnnyhuy/divvy/issues/20), [#21](https://github.com/johnnyhuy/divvy/issues/21), [#22](https://github.com/johnnyhuy/divvy/issues/22))

## Non-goals

Double-entry bookkeeping, invoicing, rental schedules, SMSF or company tax returns, BAS, silent fabrication of missing FX or prices, and committing real financial data.
