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

## Roadmap and contributing

Broker file importers, optional provider connectors, and other planned work live in [ROADMAP.md](ROADMAP.md) and [GitHub issues](https://github.com/johnnyhuy/divvy/issues).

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

### Fund events and corporate actions

Use the standard trades CSV with the Python CLI or pass rows to `cgt.run`.
Use AUD, zero brokerage and zero for unused quantities and prices. Append
the named columns as needed. Use the event date for tax attribution, including
a date in the statement FY for distributions.

- `E4` and `ReturnOfCapital` take a positive total reduction in price.
  `AMIT` takes a signed total adjustment (negative reduces cost). Each
  parcel stops at zero and records any excess as E4, G1 or E10 respectively.
  Ordinary `Adjustment` still rejects negative cost. For late statements set
  date to receipt and effective_date to the earlier ISO entitlement date
  (a date object in Python). Rerun the full history including affected loss
  years. Replay places same-day sales last. Supply amounts allocated to units
  held on that date.
- `Distribution` takes discounted (after a 50% fund discount, doubled for
  gross gains) and non_discounted amounts. Enter zero for absent components.
  These feed 18H and 18A through the usual loss and discount calculation.
- `DRP` takes issued qty, unit price, assessable amount and closing residual
  cash. Supply both amounts from the statement, including zero-unit periods.
  Only issued units create parcels. `divvy_actions.drp_register(rows)` returns
  the issues and balances.
- `Split` retains its additional-unit quantity. `Consolidation` takes a
  new-to-old ratio in qty (0.5 halves units). `Rename` takes new_code.
  `Scrip` and `Demerger` take new_code and a new-to-old ratio in qty.
  Demergers allocate cost_percent (0 to 100) to the child. These model
  same-market full rollover with original dates and exact fractional units.
  Cash components and eligibility decisions are outside this model.
- `WriteOff` closes all parcels for nil proceeds. Enter only a confirmed
  write-off, never infer one from delisting alone.

Compare recorded events with independent annual statement totals in Python.
Variance is actual minus expected in AUD. Any non-zero cent difference flags
the report. Codes are matched as recorded on each event.

```python
from divvy_actions import reconcile

report = reconcile(rows, "ASX", "SYN", 2026, {
    "discounted": "10.25", "non_discounted": "5.00",
    "amit": "-3.00", "assessable": "11.00",
})
print(report["variance"], report["flagged"])
```
