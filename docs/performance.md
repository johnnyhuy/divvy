# Performance, currency contribution and AUD benchmark

`divvy_ui.performance` computes annualised portfolio and per-holding returns
over any inclusive date range (`start_date <= end_date`) in AUD using exact
`Decimal` maths and injectable offline historical market data.

No network calls are made, and missing prices, FX rates, or benchmark levels
fail closed (`MarketDataError`) rather than being fabricated.

## Return attribution (AUD)

Opening holdings are positions held after `opening_as_of = start_date - 1 day`,
marked to market at `opening_as_of`. Closing holdings are positions held after
`end_date`, marked to market at `end_date`.

For each holding and for the overall portfolio:

```text
net_return_aud = capital_gain_aud + income_aud + currency_gain_aud - fees_aud
```

- **Capital gain (`capital_gain_aud`)**: local-currency price change converted
  to AUD at the disposal FX rate (for units sold within the period) or closing
  FX rate (for units still held at `end_date`).
- **Currency contribution (`currency_gain_aud`)**: FX impact on invested
  local-currency principal, `local_entry * (1 / fx_exit - 1 / fx_entry)`, where
  FX rates follow `cgt.py` (`foreign currency per 1 AUD`). Always `0` for AUD
  holdings and AUD-quoted crypto.
- **Income (`income_aud`)**: period dividends and distributions in AUD.
  Franking credits are tracked separately in `franking_credits_aud` and
  excluded from `income_aud` unless `include_franking_credits=True` (or
  `--include-franking-credits`).
- **Fees (`fees_aud`)**: period buy/sell brokerage and explicit income fees in
  AUD.

## Period and annualised returns

Daily invested capital starts at opening AUD market value, increases at the
start of each buy day by total buy outlay (`principal + brokerage`), and
decreases after each sell day by the disposed lot's period capital basis (so
invested capital remains non-negative even when large gains are realised early).

- `average_capital_aud` = time-weighted average invested capital across
  `active_days` (days in the period with positive invested capital).
- `total_return_pct = net_return_aud / average_capital_aud`
- `annualised_return_pct = (1 + total_return_pct) ** (365 / active_days) - 1`
- Annualised component percentages scale proportionally (`annualised_return_pct
  / total_return_pct`, or `365 / active_days` when `total_return_pct == 0`) so
  `annualised_capital + annualised_income + annualised_currency -
  annualised_fees == annualised_return_pct`.

## AUD benchmark

Pass `benchmark="SYN_ASX200"` (or `--benchmark SYN_ASX200`) to compare
portfolio performance against an AUD benchmark level queried at
`opening_as_of` and `end_date`:

- `benchmark.total_return_pct = (B_end - B_open) / B_open`
- `benchmark.annualised_return_pct = (1 + benchmark.total_return_pct) ** (365 / period_days) - 1`
- `excess_total_return_pct` and `excess_annualised_return_pct` report portfolio
  minus benchmark.

## Injectable offline market data

Inject any object satisfying `MarketDataProvider` (`get_price`, `get_fx_rate`,
`get_benchmark_price`), or use `InMemoryMarketData` / `CallableMarketData`:

```python
from divvy_ui.performance import InMemoryMarketData, calculate_performance

market_data = InMemoryMarketData(
    prices={
        ("ASX", "SYNA"): {"2025-06-30": "12.00", "2026-06-30": "15.00"},
        ("NASDAQ", "SYNC"): {"2026-06-30": "80.00"},
    },
    fx_rates={"USD": {"2026-06-30": "0.60"}},
    benchmarks={"SYN_ASX200": {"2025-06-30": "100.00", "2026-06-30": "110.00"}},
)
```

`max_staleness_days` defaults to `0` (exact date required). Pass a positive
integer explicitly to allow prior-close lookups across weekends/holidays.

## CLI

Run offline on the labelled synthetic demo sample:

```sh
python3 -m divvy_ui.performance --demo
python3 -m divvy_ui.performance --demo --format json
python3 -m divvy_ui.performance --demo --format csv
```

Run on local private files (kept outside git):

```sh
python3 -m divvy_ui.performance ~/private/trades.csv \
    --market-data ~/private/market-data.json \
    --income ~/private/income.csv \
    --fy 2026 \
    --benchmark SYN_ASX200
```

Use `--start YYYY-MM-DD --end YYYY-MM-DD` instead of `--fy` for any custom
period.
