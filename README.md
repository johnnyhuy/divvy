# divvy

divvy is a local Australian tax tracker for investment holdings. It records trades, matches parcels, and produces capital-gains figures and EOFY labels such as 18A, 18H and 18V.

The purpose is general tax tracking, similar to Sharesight. Reporting concepts are reimplemented clean-room from public descriptions and ATO rules. This project does not copy Sharesight code, text, branding or proprietary data.

**Not tax advice.** Reconcile figures against broker statements, AMMA statements and current ATO guidance. Use a registered tax agent for lodgement decisions.

The repository holds calculator code and synthetic fixtures only. Keep real trade history, broker exports and loss-carry-forward files in private storage outside git.

## Run

Python 3.10 or newer. From the repository root:

```
python3 cgt.py trades.csv --fy 2027
python3 cgt.py trades.csv --holdings
python3 cgt.py trades.csv --fy 2027 --compare
python3 cgt.py trades.csv --fy 2027 --method lifo
```

EOFY labels:

- **18H** total current-year capital gains
- **18A** net capital gain
- **18V** net capital losses carried forward

Parcel matching defaults to FIFO. Other methods are `lifo`, `min_cgt`, `max_discount` and `specific`. `--compare` prints 18H, 18A and 18V for each automatic method so a method can be chosen before it is locked for the financial year. Specific-parcel sales name a parcel with an optional CSV `parcel_id` column, or with `--parcel-picks` (`code,market,sale_date,parcel_id,qty`). `--holdings` lists open parcel IDs.

To chain 18V across years:

```
python3 cgt.py trades.csv --from-fy 2024 --to-fy 2026 \
    --loss-state local-data/loss-carryforward.json
```

`--loss-state` writes a private JSON file. Keep it with your trades file. Do not commit it.

Losses offset short-term gains first, then long-term gains. The default CGT discount is 50% for parcels held more than 12 months (individual or trust beneficiary). Use `--discount 0.3333` for super or `--discount 0` for a company.

### Local UI

The UI has two parts. **Tasks** (Inbox, Today, Upcoming and projects) are a
personal to-do list kept in this browser's storage for the address you use, so a
different port or browser starts empty. **Portfolio** holds the holdings, CGT,
historical cost and EOFY views. Imported trades stay in memory and are not saved,
unless you opt in to saved portfolios with a private database outside Git:

```sh
python -m divvy_ui --portfolio-db ~/.local/share/divvy/portfolios.sqlite3
```

The folder must already exist. Divvy makes the file readable only by your
account. The database is unencrypted. Create or open a portfolio before
importing broker CSVs or mapped trade and income workbooks. Review the
reconciliation and resolve ambiguous rows before committing. Undo is limited
to the latest eligible import and is blocked by intervening changes.

The review queue, settlement ledger and uploaded performance prices belong
to the selected portfolio. A cash reversal adds a referenced entry and cannot
be undone. Calculations use local data and require the server to be running.
Stop the server before copying the database for backup or restore.

The default Compose service mounts /data but does not pass --portfolio-db.
It therefore does not persist portfolios across restarts. Use the loopback
command above for saved portfolios. Keep the service private.

- Quick add (`Q`) reads dates, times, `p1`–`p3`, `#project` and reminders such as
  `!30m` from the task name. `Cmd/Ctrl+K` searches, and `?` lists shortcuts.
- Reminders only fire while the page is open and the computer is awake. Desktop
  notifications are off until you turn them on in Settings; otherwise reminders
  show inside the page.
- Optional local AI can rewrite a task or suggest subtasks. Run
  [Ollama](https://ollama.com) (`ollama pull llama3.2`) or LM Studio's local
  server, then choose it in Settings. Only that task's name and notes are sent,
  to `127.0.0.1`. Ollama's hosted "cloud" models are refused.

The UI binds to `127.0.0.1` only. The browser reads a CSV and posts it to the local server. Files are not uploaded to an external service and are not written into the repo.

```
python3 -m divvy_ui
```

Open http://127.0.0.1:8765/

- **Load synthetic demo** uses labelled fictional `SYNA` / `SYNB` / `SYNC` / `SYND` rows.
- **Choose CSV** loads a local trades file. Invalid rows are listed with line number, field and reason.
- Switch **Holdings**, **CGT summary**, **Historical cost**, and **EOFY 18A / 18H / 18V**.
- Historical cost shows opening (prior 30 June) and closing (selected 30 June) quantities and AUD cost bases, net additions/adjustments, and disposed cost. Download the local CSV for reconciliation. Future trades are excluded and fully sold holdings remain visible. No live prices or inferred missing trade history; resolve engine warnings before export. Keep the CSV outside git.

The UI reuses the calculator engine. It does not reimplement FIFO, discount or loss-offset maths.

### Docker Compose (self-host)

Run the UI and CLI in a hardened local container with a persistent `/data` volume, built-in healthcheck, and localhost-only port binding (`127.0.0.1:8765`):

```sh
cp .env.example .env   # optional local overrides (.env is gitignored)
docker compose up -d --build
curl -fsS http://127.0.0.1:8765/api/health
```

See [`docs/docker-compose.md`](docs/docker-compose.md) for persistent volume usage, secrets hygiene, and tested backup/restore commands.

## Stake Investment Activity XLSX

Run locally with a private CSV path. Preview reads both files without writing.
Commit repeats validation and appends new trades. Open the CSV in the UI or
use it with the calculator.

```sh
python -m divvy_ui.stake preview ~/trades.csv ~/activity.xlsx
python -m divvy_ui.stake commit ~/trades.csv ~/activity.xlsx
python -m divvy_ui.stake undo ~/trades.csv
```

Use one trade table per sheet with date, symbol, side (Buy/Sell), quantity,
unit price and brokerage or total fees. Check skipped sheets and activities
in the preview. AUS defaults to ASX/AUD and Wall St to US/USD. Fee currency
defaults to trade currency unless specified in a column or header. Supply
explicit fees (including zero) and a positive FX rate in USD per AUD for
USD trades or non-zero USD fees. Missing required values block the batch.
Use ISO dates, day/month/year or Excel 1900-system dates.

Review duplicates before committing. Matching market, symbol, day, side,
quantity, price and currency count as one trade, even for identical separate
fills. Conflicting fees or FX block import. Keep the adjacent
`.csv.stake-undo` receipt private. Undo restores the last non-empty commit's
starting state, removing a newly created CSV. It refuses subsequent edits.
Use a single writer and keep backups for older batches.

## Broker CSV import

File-first import for CommSec confirmations, SelfWealth movements,
Pearler historical trades, and generic header-mapped CSVs. Preview
reads without writing. Commit repeats validation and appends new
trades. Missing brokerage or FX is refused rather than guessed.

```sh
python -m divvy_ui.broker_csv preview ~/trades.csv ~/confirmations.csv
python -m divvy_ui.broker_csv commit ~/trades.csv ~/confirmations.csv
python -m divvy_ui.broker_csv undo ~/trades.csv
```

`--format` is `auto` by default (`commsec`, `selfwealth`, `pearler`,
`generic` or `divvy`). Generic files need `--map` with
`date`, `code`, `type`, `qty`, `price` and `brokerage`. Slash dates
are day/month/year and need a four-digit year. Buy and sell rows are
imported; transfers and other cash movements are skipped. Non-AUD rows
need an FX column or `--fx` (foreign currency per AUD).

The whole batch is refused when a row is ambiguous: a blank buy/sell
side, a column count that differs from the header, or two identical
trades that nothing tells apart. Identical fills are kept when each has
its own confirmation number or reference (or `--map reference=Column`).
A line repeated exactly is imported once. `US`, `NASDAQ` and `NYSE` are
one market when matching, and new rows take the label the ledger
already uses for that code. Split rows are accepted only from a
`divvy` ledger.

A row is neither booked nor dropped until you answer it in two cases:

- its reference is new but the ledger already holds the same trade. It may
  be that trade under a second reference scheme, one you entered by hand, or
  a second execution. Answer `--decide ROW=same` or `--decide ROW=new`.
- a short integer is followed by exactly three digits, which is how an
  unquoted `1,250.00` with a missing last field looks. Answer
  `--decide ROW=separate` or `--decide ROW=reject`.

A row without a reference that matches a held trade is still skipped as a
duplicate, so give each fill a reference if you can have identical fills.
Broker presets are built from synthetic samples and are not verified against
current broker exports: check the preview. Undo reverses only the last
commit, and only while the ledger is unchanged.

Keep the adjacent `.csv.broker-undo` receipt and `.csv.broker-refs`
file private. The second records which references are already in the
ledger, so keep it next to the ledger: without it every matching row has to
be answered again.

## CSV input

```
code,market,name,date,type,qty,price,currency,brokerage,brokerage_currency,fx_rate
SYNA,ASX,SYNTHETIC Demo Aussie Fund,2025-10-01,Sell,-40,14.00,AUD,10,AUD,1
SYNC,NASDAQ,SYNTHETIC Demo Chip Co,2026-03-15,Sell,-4,70.00,USD,5,USD,0.65
SYND,CRYPTO,SYNTHETIC Demo Coin,2025-11-01,Buy,0.5,1,SYND,2,AUD,80000
```

- `type`: `Buy`, `Sell`, `Split` or `Adjustment`
- Sell quantities may be negative or unsigned
- `fx_rate` is foreign currency per AUD (`1` for AUD). For crypto, `price` is `1`, `currency` is the coin code, and `fx_rate` is the AUD price per coin
- Brokerage is added to buy cost base and deducted from sell proceeds
- `Split`: `qty` is additional units issued
- `Adjustment`: `qty` is `0`; `price` is the total AUD cost-base change, applied pro-rata to parcels held that date
- Optional `parcel_id` on a Sell row selects that parcel when `--method specific` is used

A labelled synthetic sample is in [`samples/demo-trades.synthetic.csv`](samples/demo-trades.synthetic.csv). See [`samples/README.md`](samples/README.md).

`.gitignore` ignores `trades.csv`, other CSVs, spreadsheets and local import folders. The only tracked CSV is the synthetic demo sample.

## Tests

```
python3 -m pip install -e ".[dev]"
ruff check .
python tests/test_cgt.py
python -m pytest
```

The FY2026 fixture uses synthetic aggregate disposals. Keep those totals exact.

The installable package name is `divvyau`.

## Contributing

Broker file importers, optional provider connectors, and other planned work live in [GitHub issues](https://github.com/johnnyhuy/divvy/issues).

See [CONTRIBUTING.md](CONTRIBUTING.md) for setup, lint, tests and releases.

## Investment income register

Run `python -m income ~/private/income.csv --fy 2026` for 1 July 2025
through 30 June 2026. Keep personal files outside the checkout. This CSV
report is separate from the older `cgt --income` workbook importer, which
filters all sections by payment date.

Use this exact UTF-8 header and ISO dates. These synthetic rows illustrate
two July payments with different tax years.

```csv
code,kind,ex_date,pay_date,statement_fy,franked,unfranked,franking_credit,foreign_income,other_income,fito,tfn_withheld
SYN1,dividend,2026-06-25,2026-07-01,,70,10,30,,,,2
SYN2,distribution,2026-06-30,2026-07-10,2026,7,1,3,50,4,5,1
```

For Australian resident individuals, optional ex-date records the trading
event only. It does not select the tax year.

- For a dividend, enter the date paid or credited (including reinvestment)
  in `pay_date` and leave `statement_fy` blank. SYN1 belongs to FY2026/27
  despite going ex in June. See the [ATO dividend timing FAQ](https://www.ato.gov.au/forms-and-instructions/refund-of-franking-credits-for-individuals-2022-application-and-instructions/frequently-asked-questions).
- For a trust distribution, enter the ending year from the annual tax
  statement in `statement_fy`. Payment date is optional. A June entitlement
  can be paid in July and still belong to the earlier year, as for SYN2.
  For an AMIT use the amounts attributed on the AMMA statement, even
  without cash. See [ATO trust instructions](https://www.ato.gov.au/api/public/content/0-3c0244a7-f1cc-42d3-b7cf-8c80cab1973b#page=6)
  and [ATO attribution guidance](https://www.ato.gov.au/businesses-and-organisations/trusts/in-detail/managed-investment-trusts/managed-investment-trusts-overview/attribution-managed-investment-trusts/attribution-method-for-managed-investment-trusts/attributing-amounts-to-members).
  Count each component once. Avoid entering both annual and interim amounts.

Enter your share in non-negative AUD, blank for zero. Each component rounds
to cents half up per row. The register's `taxable_income` subtotal adds
franked amounts excluding credits, unfranked amounts before TFN withholding,
eligible franking credits, gross assessable foreign income before foreign tax
and other assessable ordinary trust income. Exclude capital gains and
non-assessable amounts. SYN2 contributes $65.00 for FY2025/26.

TFN withholding and foreign income tax offsets (FITO) appear separately.
Neither reduces income. Supply eligible amounts from your records. The report
does not assess [franking eligibility](https://www.ato.gov.au/TH_myTaxDividends),
apply the [FITO limit](https://www.ato.gov.au/individuals-and-families/income-deductions-offsets-and-records/tax-offsets/tax-offsets-a-m/claiming-a-foreign-income-tax-offset),
calculate deductions or determine whole-return taxable income.

### Portfolio analysis

Open Holdings and load the synthetic demo to try a cost allocation chart and
holding history. Supply a separate CSV with columns
`market,code,sector,country,group,price_aud` to classify open holdings.
Only the first two columns are required. Missing prices leave the complete
market value unavailable. The selection resets when you change ledgers.
The default demo can reload offline after the service worker installs.
Only the application shell and bundled synthetic data are cached.

Reports separates financial-year sales and realised gains from current
open positions. Compare saved costs adds independently calculated open costs
across owners without combining parcel histories, taxes or income.
Online quote refresh is manual. Symbols and currency pairs can go to Yahoo
Finance or CoinGecko. Results are indicative and cached on the server.

### Local CLI tools

- Preview an IBKR Flex export with
  `python -m divvy_ui.ibkr preview ledger.csv flex.xml`. Review before using
  `commit` in place of `preview`. Use `undo ledger.csv` to reverse that import.
- The CGT engine supports corporate actions including AMIT and DRP through
  the CLI. The browser trade validator supports Buy, Sell, Split and Adjustment.
- Run `cgt-export samples/demo-trades.synthetic.csv summary.pdf --fy 2026`
  or choose a .csv destination. See `cgt-export --help` for disposal simulations.
  Keep exports and import receipts private and outside the repository.

### Optional analysis data

In Reports, choose Local analysis inputs after loading trades. Each JSON
section is optional. Supply decimal strings, ISO dates, index levels adjusted
for external flows, and same-date local values with currency units per AUD.
A single level of fund weights is accepted. The snapshot is independent of
the holding details CSV. Calendar amounts are AUD estimates. For example:

```json
{
  "levels": {"2025-07-01": "100", "2025-12-31": "92"},
  "holdings": {"FUND": ["100", "AUD"], "STOCK": ["60", "USD"]},
  "fx": {"USD": "0.60"},
  "weights": {"FUND": {"STOCK": "0.25", "OTHER": "0.75"}},
  "calendar": {
    "as_of": "2026-06-30", "through": "2026-09-30",
    "dividends": [{"code": "FUND", "units": "60", "amount_per_unit": "0.45",
                   "ex_date": "2026-07-10", "pay_date": "2026-07-24"}]
  }
}
```

Add a `market` object using the [performance format](docs/performance.md)
and optional `income` events for FY and January-June returns. Supply prices
and FX for both windows. The demo uses separate illustrative historical
quotes and snapshot prices. Download realised CGT CSV or PDF from CGT summary
after calculating the selected year. Review warnings before exporting.

The optional `register` array uses the income CSV field names in `income.py`.
For example, add `"register": [{"code":"FUND","kind":"dividend","pay_date":"2026-06-01","franked":"45","franking_credit":"19.29"}]`.
This analysis register is separate from the saved income shown in EOFY.
Unrealised CGT applies supplied 30 June prices to a hypothetical disposal of
the parcels open at that date. It excludes actual sales from the scenario totals.
