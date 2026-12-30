# User-mapped trade and taxable income XLSX migration

`divvy_ui.sharesight` is a local, file-first importer and CLI for migrating
Sharesight-style trade and taxable income workbooks (`.xlsx`) into Divvy's
trades CSV and investment income register CSV.

- Clean-room implementation using public tax and reporting concepts only.
- Never asks for account access, credentials, or network access.
- Supports custom user column, sheet, and section mappings (`--map`, `--sheet`,
  `--col`, `--section`) as well as sensible generic header defaults.
- Validates currencies, FX rates, fees, and ATO income attribution rules before
  writing anything. Missing required values block the batch instead of being
  silently fabricated.
- Reconciles row counts and AUD/currency amounts (including optional workbook
  `Total` row cross-checks) and verifies the resulting CSV through `cgt.py` or
  `income.py`.
- Supports atomic commit and hash-guarded undo via a private adjacent
  `*.sharesight-undo` receipt (gitignored).

## Quick start

Keep real workbooks, destination CSVs, and undo receipts outside git.

### 1. Inspect a workbook and generate a starter mapping

```sh
python -m divvy_ui.sharesight inspect ~/private/trades.xlsx --json
```

### 2. Migrate trades into a Divvy trades CSV

```sh
python -m divvy_ui.sharesight trades preview ~/private/trades.csv ~/private/trades.xlsx --map ~/private/trades-map.json
python -m divvy_ui.sharesight trades commit  ~/private/trades.csv ~/private/trades.xlsx --map ~/private/trades-map.json
python -m divvy_ui.sharesight trades undo    ~/private/trades.csv
```

Inline column and sheet overrides work without a JSON file:

```sh
python -m divvy_ui.sharesight trades preview ~/private/trades.csv ~/private/trades.xlsx \
  --sheet "All Trades" \
  --col code="Security Code" \
  --col brokerage="Commission"
```

### 3. Migrate taxable income into a Divvy income register CSV

```sh
python -m divvy_ui.sharesight income preview ~/private/income.csv ~/private/taxable-income.xlsx --map ~/private/income-map.json
python -m divvy_ui.sharesight income commit  ~/private/income.csv ~/private/taxable-income.xlsx --map ~/private/income-map.json
python -m divvy_ui.sharesight income undo    ~/private/income.csv
```

For trust distribution workbooks covering a single financial year without a
per-row `statement_fy` column, pass `--statement-fy 2026` explicitly (Divvy
never guesses trust attribution years from payment dates).

## User mapping JSON format

### Trades mapping example

```json
{
  "kind": "trades",
  "sheet": "All Trades",
  "columns": {
    "code": "Security Code",
    "market": "Exchange",
    "name": "Company",
    "date": "Trade Date",
    "type": "Action",
    "qty": "Units",
    "price": "Unit Price",
    "currency": "Currency",
    "brokerage": "Brokerage",
    "brokerage_currency": "Fee Currency",
    "fx_rate": "Exchange Rate"
  },
  "defaults": {
    "market": "ASX",
    "currency": "AUD"
  },
  "type_map": {
    "Bought": "Buy",
    "Sold": "Sell"
  },
  "skip_types": ["Cash Deposit"],
  "fx_convention": "foreign_per_aud"
}
```

### Income mapping example

```json
{
  "kind": "income",
  "sheet": "Taxable Income",
  "columns": {
    "code": "Holding",
    "ex_date": "Ex Date",
    "pay_date": "Date Paid",
    "statement_fy": "Tax Year",
    "franked": "Franked Amount",
    "unfranked": "Unfranked Amount",
    "franking_credit": "Franking Credit",
    "foreign_income": "Foreign Income",
    "other_income": "Other Income",
    "fito": "Foreign Tax Paid",
    "tfn_withheld": "TFN Withheld",
    "currency": "Currency",
    "fx_rate": "Exchange Rate"
  },
  "sections": {
    "Local Dividends": "dividend",
    "Managed Fund Distributions": "distribution",
    "Foreign Dividends": "dividend"
  },
  "fx_convention": "foreign_per_aud"
}
```

## Validation and reconciliation guarantees

- **Trades**: requires explicit non-negative fees on Buy/Sell (enter `0` for
  zero fees), validates currency/market consistency (AUD, USD, or CRYPTO),
  requires positive `fx_rate` for non-AUD trades or non-zero USD fees, blocks
  conflicting duplicates, and verifies the resulting CSV with `cgt.load_trades`.
- **Income**: enforces ATO dividend (`pay_date`, blank `statement_fy`) and
  distribution (four-digit `statement_fy`) attribution rules, requires positive
  `fx_rate` for non-AUD amounts (converted to AUD cents with `ROUND_HALF_UP`),
  blocks conflicting duplicates, and verifies every FY with `income.income_report`.
- **Reconciliation**: checks exact row-count accounting
  (`total_data_rows == new + duplicates + skipped + errors`), AUD and
  per-currency amount deltas (`existing + new == resulting`), and optional
  workbook `Total` row checks (`--verify-totals`).
- **Undo**: stores SHA-256 digests and prior byte length in
  `<dest>.csv.sharesight-undo`. Refuses undo if the CSV was edited after commit.
