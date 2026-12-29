#!/usr/bin/env python3
"""Australian CGT calculator for divvy.

Parcel matching (FIFO by default; also LIFO, min-CGT, max-discount and
specific-parcel), brokerage in cost base / deducted from proceeds,
FX conversion (Sharesight Exch. Rate = foreign currency per AUD, so
AUD = foreign / rate), crypto (price=1, rate = AUD price per coin),
stock splits, 50% CGT discount for parcels held > 12 months
(individual / trust beneficiary), losses offset against short-term
gains first (Sharesight/ATO ordering), prior-year losses carried.

Rounding policy
---------------
All money and quantity maths use Decimal, never binary float.

1. Parse amounts from text (or Decimal/int). Reject float so values
   cannot pick up binary rounding before calculation.
2. Keep 28 digits of precision for intermediate AUD amounts, FX
   conversion, quantities, cost bases and proceeds.
3. When a whole is split into parts (partial parcel sale, sale
   proceeds across parcels, pro-rata AMIT adjustment, split units),
   allocate proportionally and give the last part the remainder.
   Parts therefore sum exactly to the original whole.
4. Each parcel gain is quantized to cents with ROUND_HALF_UP before
   FY bucketing, so short-term gains, long-term gains and losses are
   sums of cent amounts. This matches ATO "5 rounds up" rather than
   banker's rounding.
5. The CGT discount is applied to remaining long-term gains and
   quantized to cents. Net capital gain (18A) is remaining gains
   minus that discount. Display uses the same cent quantization.

Inputs
------
1. Sharesight All Trades Report .xlsx (Combined sheet), or
2. A trades CSV with columns:
   code,market,name,date,type,qty,price,currency,brokerage,brokerage_currency,fx_rate
   type = Buy | Sell | Split ; qty signed (Sell negative) or unsigned;
   fx_rate = foreign per AUD (1 for AUD; AUD price per coin for crypto,
   with price=1 and currency=coin code).
   Optional extra rows type=Adjustment with qty=0, price=AUD cost-base
   adjustment total (AMIT increase positive / decrease negative),
   applied pro-rata to parcels held on that date.

Usage
-----
  python3 cgt.py trades.xlsx --fy 2026          # FY ending 30 Jun 2026
  python3 cgt.py trades.csv  --from-fy 2024 --to-fy 2026 \
      --loss-state local-data/loss-carryforward.json
  python3 cgt.py trades.csv  --fy 2027 \
      --loss-state local-data/loss-carryforward.json
  python3 cgt.py trades.csv  --fy 2026 --method lifo
  python3 cgt.py trades.csv  --fy 2026 --compare
  python3 cgt.py trades.csv  --fy 2026 --method specific \
      --parcel-picks local-data/parcel-picks.csv
  python3 cgt.py trades.xlsx --fy 2026 --parcels parcels.csv
  python3 cgt.py trades.xlsx --holdings          # open parcels

Loss carry-forward (18V)
------------------------
A multi-FY run chains each year's net capital losses carried forward
(18V) into the next year automatically, including years with no
disposals. With --loss-state, each computed year is persisted to a
JSON file (amounts as decimal strings) so a later single-FY run picks
up the previous year's 18V without a manual --prior-losses flag.
--prior-losses only seeds losses from before the first computed year.
The state file holds financial aggregates: keep it with trades.csv in
private storage, never in git (loss-carryforward.json is gitignored).

Taxable income: python3 cgt.py --income taxable_income.xlsx --fy 2026
"""
import argparse
import csv
import json
import re
import sys
import xml.etree.ElementTree as ET
import zipfile
from collections import defaultdict
from datetime import date, timedelta
from decimal import ROUND_HALF_UP, Decimal, InvalidOperation, getcontext
from pathlib import Path

getcontext().prec = 28
getcontext().rounding = ROUND_HALF_UP
CENTS = Decimal('0.01')
DEFAULT_PRIOR_LOSSES = Decimal(0)
DEFAULT_DISCOUNT = Decimal('0.5')
LOSS_STATE_VERSION = 1
DEFAULT_METHOD = 'fifo'
PARCEL_METHODS = ('fifo', 'lifo', 'min_cgt', 'max_discount', 'specific')
COMPARE_METHODS = ('fifo', 'lifo', 'min_cgt', 'max_discount')
NS = {'m': 'http://schemas.openxmlformats.org/spreadsheetml/2006/main'}


class AmountError(TypeError):
    """Raised when a money or quantity value cannot be used exactly."""


class TradeError(ValueError):
    """Raised when a trade or parcel cannot be processed safely."""


class LossStateError(ValueError):
    """Raised when persisted loss carry-forward state is unusable."""


class MethodError(ValueError):
    """Raised when a parcel-matching method or specific pick is unusable."""


VALID_TRADE_TYPES = ('Buy', 'Sell', 'Split', 'Adjustment')


def D(value=0):
    """Parse a money/quantity value as Decimal. Floats are rejected."""
    if value is None or value == '':
        return Decimal(0)
    if isinstance(value, Decimal):
        return value
    if isinstance(value, (bool, float)):
        raise AmountError(
            f'float/bool amounts are not allowed; pass str, int or Decimal, got {type(value).__name__}'
        )
    try:
        return Decimal(str(value))
    except (InvalidOperation, ValueError) as exc:
        raise AmountError(f'cannot parse amount {value!r}') from exc


def money_round(value):
    """Quantize an AUD amount to cents using ROUND_HALF_UP."""
    return D(value).quantize(CENTS, rounding=ROUND_HALF_UP)


def dsum(values):
    """Sum Decimal values, returning Decimal 0 for an empty iterable."""
    total = Decimal(0)
    for value in values:
        total += D(value)
    return total


def read_xlsx(path):
    """Minimal xlsx reader (openpyxl chokes on Sharesight table styles)."""
    z = zipfile.ZipFile(path)
    shared = []
    if 'xl/sharedStrings.xml' in z.namelist():
        root = ET.fromstring(z.read('xl/sharedStrings.xml'))
        for si in root.findall('m:si', NS):
            shared.append(''.join(t.text or '' for t in
                          si.iter('{http://schemas.openxmlformats.org/spreadsheetml/2006/main}t')))
    wb = ET.fromstring(z.read('xl/workbook.xml'))
    rels = ET.fromstring(z.read('xl/_rels/workbook.xml.rels'))
    relmap = {r.get('Id'): r.get('Target') for r in rels}
    sheets = {}
    for sh in wb.find('m:sheets', NS):
        target = relmap[sh.get('{http://schemas.openxmlformats.org/officeDocument/2006/relationships}id')]
        target = target.lstrip('/')
        if not target.startswith('xl/'):
            target = 'xl/' + target.lstrip('/')
        root = ET.fromstring(z.read(target))
        rows = []
        for row in root.iter('{http://schemas.openxmlformats.org/spreadsheetml/2006/main}row'):
            cells = {}
            for c in row.findall('m:c', NS):
                m = re.match(r'([A-Z]+)', c.get('r')); n = 0
                for ch in m.group(1):
                    n = n * 26 + ord(ch) - 64
                v, isv, t = c.find('m:v', NS), c.find('m:is', NS), c.get('t')
                if t == 's' and v is not None:
                    val = shared[int(v.text)]
                elif isv is not None:
                    val = ''.join(x.text or '' for x in
                                  isv.iter('{http://schemas.openxmlformats.org/spreadsheetml/2006/main}t'))
                elif v is not None:
                    val = v.text
                else:
                    val = None
                cells[n - 1] = val
            if cells:
                rows.append([cells.get(i) for i in range(max(cells) + 1)])
        sheets[sh.get('name')] = rows
    return sheets


def _finite_amount(value, label):
    """Parse ``value`` as a finite Decimal, or raise TradeError."""
    try:
        amount = D(value)
    except AmountError as exc:
        raise TradeError(f'{label} is not a valid amount: {value!r}') from exc
    if not amount.is_finite():
        raise TradeError(f'{label} must be a finite number, got {value!r}')
    return amount


def _require_fx(fx, context):
    """Return a positive finite FX rate, or raise TradeError."""
    if fx is None or fx == '':
        raise TradeError(f'missing FX rate for {context}')
    rate = _finite_amount(fx, f'FX rate for {context}')
    if rate <= 0:
        raise TradeError(
            f'FX rate for {context} must be positive, got {fx!r}'
        )
    return rate


def _needs_fx(currency, brokerage, brokerage_currency):
    """AUD principal does not need FX; USD brokerage still does."""
    if currency != 'AUD':
        return True
    return D(brokerage or 0) != 0 and brokerage_currency == 'USD'


def aud_amount(qty, price, currency, brokerage, brokerage_currency, fx, is_buy):
    """Total AUD cost (buy) or net AUD proceeds (sell), brokerage included."""
    qty = abs(_finite_amount(qty, 'quantity'))
    price = _finite_amount(price if price is not None else 0, 'price')
    brokerage = _finite_amount(brokerage or 0, 'brokerage')
    if qty <= 0:
        raise TradeError(f'quantity must be positive, got {qty}')
    if price < 0:
        raise TradeError(f'price cannot be negative, got {price}')
    if brokerage < 0:
        raise TradeError(f'brokerage cannot be negative, got {brokerage}')
    if _needs_fx(currency, brokerage, brokerage_currency):
        fx = _require_fx(fx, f'{currency} trade')
    elif currency == 'AUD':
        fx = D(1)
    if currency == 'AUD':
        principal = qty * price
    elif currency == 'USD':
        principal = qty * price / fx
    else:  # crypto: price=1, fx = AUD per coin
        principal = qty * fx
    brok_aud = brokerage / fx if brokerage_currency == 'USD' else brokerage
    return principal + brok_aud if is_buy else principal - brok_aud


def validate_trade(trade):
    """Reject trades that would make CGT figures silently wrong."""
    code = trade.get('code') or '?'
    day = trade.get('date')
    typ = trade.get('type')
    label = f'{code} on {day}'
    import divvy_actions
    if typ in divvy_actions.EVENTS:
        divvy_actions.validate(trade)
        return
    if typ not in VALID_TRADE_TYPES:
        raise TradeError(
            f'unknown trade type {typ!r} for {label}; '
            f'expected {", ".join(VALID_TRADE_TYPES)}'
        )
    qty = _finite_amount(trade.get('qty'), f'quantity for {label}')
    brokerage = _finite_amount(trade.get('brokerage') or 0, f'brokerage for {label}')
    if brokerage < 0:
        raise TradeError(f'brokerage cannot be negative for {label}, got {brokerage}')

    if typ == 'Adjustment':
        if qty != 0:
            raise TradeError(f'Adjustment quantity must be 0 for {label}, got {qty}')
        price = trade.get('price')
        if price is None or price == '':
            raise TradeError(f'Adjustment price is required for {label}')
        _finite_amount(price, f'Adjustment price for {label}')
        return

    if typ == 'Split':
        if qty <= 0:
            raise TradeError(
                f'Split quantity must be positive for {label}, got {qty}'
            )
        return

    # Buy quantities are unsigned. Sell quantities may be negative by convention.
    if typ == 'Buy' and qty <= 0:
        raise TradeError(f'Buy quantity must be positive for {label}, got {qty}')
    if typ == 'Sell' and qty == 0:
        raise TradeError(f'Sell quantity must be non-zero for {label}')

    price = trade.get('price')
    if price is None or price == '':
        raise TradeError(f'price is required for {typ} {label}')
    price = _finite_amount(price, f'price for {label}')
    if price < 0:
        raise TradeError(f'price cannot be negative for {label}, got {price}')

    currency = trade.get('currency') or ''
    if not currency:
        raise TradeError(f'currency is required for {label}')
    brokerage_currency = trade.get('brokerage_currency') or 'AUD'
    if _needs_fx(currency, brokerage, brokerage_currency):
        _require_fx(trade.get('fx'), f'{typ} {label} ({currency})')


def _assert_parcels_non_negative(parcels, trade):
    """Refuse a holding whose quantity or cost base has gone negative."""
    key = (trade['market'], trade['code'])
    for parcel in parcels[key]:
        if parcel[1] < 0:
            raise TradeError(
                f'negative parcel quantity for {trade["code"]} on {trade["date"]}: '
                f'{parcel[1]}'
            )
        if parcel[2] < 0:
            raise TradeError(
                f'negative parcel cost base for {trade["code"]} on {trade["date"]}: '
                f'{parcel[2]}'
            )


def load_trades(path):
    trades = []
    if path.lower().endswith('.xlsx'):
        rows = read_xlsx(path)['Combined']
        hdr = next(i for i, r in enumerate(rows) if r and r[0] == 'Code')
        for r in rows[hdr + 1:]:
            if not r or not r[0] or r[0] == 'Total' or len(r) < 13 or not r[4]:
                continue
            trades.append({'code': r[0], 'market': r[1], 'name': r[2],
                           'date': date.fromisoformat(r[3][:10]), 'type': r[4],
                           'qty': D(r[5]), 'price': D(r[6]) if r[6] else None,
                           'currency': r[7], 'brokerage': D(r[9]) if r[9] else D(0),
                           'brokerage_currency': r[10],
                           'fx': D(r[11]) if r[11] else None})
    else:
        with open(path, newline='') as f:
            for r in csv.DictReader(f):
                trade = {'code': r['code'], 'market': r['market'], 'name': r.get('name', ''),
                         'date': date.fromisoformat(r['date']), 'type': r['type'],
                         'qty': D(r['qty']), 'price': D(r['price']) if r['price'] else None,
                         'currency': r['currency'],
                         'brokerage': D(r['brokerage'] or 0),
                         'brokerage_currency': r['brokerage_currency'],
                         'fx': D(r['fx_rate']) if r['fx_rate'] else None}
                from divvy_actions import FIELDS
                trade.update({k: r[k] for k in FIELDS if r.get(k)})
                if trade.get('effective_date'):
                    try:
                        trade['effective_date'] = date.fromisoformat(r['effective_date'])
                    except ValueError as exc:
                        raise TradeError('invalid effective_date') from exc
                parcel_id = _optional_parcel_id(r.get('parcel_id'))
                if parcel_id is not None:
                    trade['parcel_id'] = parcel_id
                trades.append(trade)
    trades.sort(key=lambda t: t['date'])
    return trades


def _optional_parcel_id(value):
    if value is None or value == '':
        return None
    try:
        parcel_id = int(str(value).strip())
    except (TypeError, ValueError) as exc:
        raise MethodError(f'parcel_id must be an integer, got {value!r}') from exc
    if parcel_id < 1:
        raise MethodError(f'parcel_id must be a positive integer, got {parcel_id}')
    return parcel_id


def held_long_term(acquired, sold):
    """True when the parcel qualifies for the CGT discount.

    The acquisition day is excluded and the disposal day is included, so
    the holding must be more than 12 months. Leap-day acquisitions use
    the day-count fallback already used by the calculator.
    """
    if acquired.month == 2 and acquired.day == 29:
        return (sold - acquired).days > 365
    return (sold > acquired + timedelta(days=365)
            and (sold - acquired).days > 365
            and sold >= date(acquired.year + 1, acquired.month, acquired.day)
            + timedelta(days=1))


def normalise_method(method):
    if method is None or method == '':
        return DEFAULT_METHOD
    name = str(method).strip().lower().replace('-', '_')
    if name not in PARCEL_METHODS:
        raise MethodError(
            f'parcel method must be one of {", ".join(PARCEL_METHODS)}, got {method!r}')
    return name


def load_parcel_picks(path):
    """Load specific-parcel selections from CSV.

    Columns: code, market, sale_date, parcel_id, qty.
    """
    picks = []
    with open(path, newline='') as handle:
        reader = csv.DictReader(handle)
        if reader.fieldnames is None:
            raise MethodError(f'parcel picks {path} have no header row')
        required = ('code', 'market', 'sale_date', 'parcel_id', 'qty')
        missing = [col for col in required if col not in reader.fieldnames]
        if missing:
            raise MethodError(
                f'parcel picks {path} missing columns: {", ".join(missing)}')
        for line, row in enumerate(reader, start=2):
            if not any((row.get(col) or '').strip() for col in required):
                continue
            try:
                sale_date = date.fromisoformat((row.get('sale_date') or '').strip())
            except ValueError as exc:
                raise MethodError(
                    f'parcel picks {path} line {line}: sale_date must be YYYY-MM-DD'
                ) from exc
            qty = D(row.get('qty'))
            if qty <= 0:
                raise MethodError(
                    f'parcel picks {path} line {line}: qty must be positive')
            picks.append({
                'code': (row.get('code') or '').strip(),
                'market': (row.get('market') or '').strip(),
                'sale_date': sale_date,
                'parcel_id': _optional_parcel_id(row.get('parcel_id')),
                'qty': qty,
            })
            if not picks[-1]['code'] or not picks[-1]['market']:
                raise MethodError(
                    f'parcel picks {path} line {line}: code and market are required')
            if picks[-1]['parcel_id'] is None:
                raise MethodError(
                    f'parcel picks {path} line {line}: parcel_id is required')
    return picks


def _picks_for_sale(picks, trade):
    return [pick for pick in picks
            if pick['code'] == trade['code']
            and pick['market'] == trade['market']
            and pick['sale_date'] == trade['date']]


def _parcel_index_by_id(held, parcel_id):
    for index, parcel in enumerate(held):
        if parcel[3] == parcel_id:
            return index
    return None


def _ordered_parcel_indices(held, method, sale_date, unit_proceeds, discount):
    indexed = list(enumerate(held))
    if method == 'fifo':
        return [index for index, _ in indexed]
    if method == 'lifo':
        return [index for index, _ in reversed(indexed)]
    if method == 'max_discount':
        long_term = [index for index, parcel in indexed
                     if held_long_term(parcel[0], sale_date)]
        short_term = [index for index, parcel in indexed
                      if not held_long_term(parcel[0], sale_date)]
        return long_term + short_term
    if method == 'min_cgt':
        def score(item):
            index, parcel = item
            unit_cost = parcel[2] / parcel[1]
            unit_gain = unit_proceeds - unit_cost
            if unit_gain < 0:
                tax = unit_gain
            elif held_long_term(parcel[0], sale_date):
                tax = unit_gain * (1 - discount)
            else:
                tax = unit_gain
            return (tax, parcel[3], index)
        return [index for index, _ in sorted(indexed, key=score)]
    raise MethodError(f'cannot order parcels for method {method!r}')


def _record_disposal(disposals, trade, parcel, take, cost, proceeds):
    disposals.append({
        'code': trade['code'], 'market': trade['market'], 'name': trade['name'],
        'purchase_date': parcel[0], 'sale_date': trade['date'], 'qty': take,
        'cost_base': cost, 'proceeds': proceeds,
        'gain': proceeds - cost,
        'long_term': bool(held_long_term(parcel[0], trade['date'])),
        'parcel_id': parcel[3],
    })


def _consume_parcel(held_parcels, index, take, cost):
    parcel = held_parcels[index]
    parcel[1] -= take
    parcel[2] -= cost
    if parcel[1] == 0:
        del held_parcels[index]


def run(trades, method=DEFAULT_METHOD, parcel_picks=None, discount=DEFAULT_DISCOUNT):
    """Returns (disposals, open_parcels, warnings). Disposal = per-parcel gain/loss.

    Open parcels are lists of [acquired, qty, cost_aud, parcel_id]. Parcel
    IDs are assigned in buy order, starting at 1, and stay with the parcel
    through splits and partial sales.
    """
    method = normalise_method(method)
    discount = D(discount)
    picks = [dict(pick) for pick in (parcel_picks or [])]
    unused_picks = picks
    parcels = defaultdict(list)   # (market,code) -> [[date, qty, cost_aud, parcel_id], ...]
    disposals, warnings = [], []
    next_parcel_id = 1
    import divvy_actions
    for t in divvy_actions.replay(trades):
        validate_trade(t)
        key = (t['market'], t['code'])
        if t['type'] in divvy_actions.EVENTS:
            next_parcel_id = divvy_actions.apply(t, parcels, disposals, next_parcel_id)
        elif t['type'] == 'Buy':
            cost = aud_amount(t['qty'], t['price'], t['currency'], t['brokerage'],
                              t['brokerage_currency'], t['fx'], True)
            parcels[key].append([t['date'], abs(D(t['qty'])), cost, next_parcel_id])
            next_parcel_id += 1
        elif t['type'] == 'Split':
            # Split qty = additional units issued (2:1 => qty = held)
            held = dsum(p[1] for p in parcels[key])
            if held == 0:
                warnings.append(f"Split with no holding: {t['code']} {t['date']}")
                continue
            new_held = held + abs(D(t['qty']))
            allocated = D(0)
            held_parcels = list(parcels[key])
            for i, p in enumerate(held_parcels):
                if i == len(held_parcels) - 1:
                    p[1] = new_held - allocated
                else:
                    p[1] = p[1] * new_held / held
                    allocated += p[1]
        elif t['type'] == 'Adjustment':
            held = dsum(p[1] for p in parcels[key])
            if held:
                allocated = D(0)
                adjustment = D(t['price'])
                held_parcels = list(parcels[key])
                for i, p in enumerate(held_parcels):
                    if i == len(held_parcels) - 1:
                        delta = adjustment - allocated
                    else:
                        delta = adjustment * p[1] / held
                        allocated += delta
                    p[2] += delta
        elif t['type'] == 'Sell':
            held = dsum(p[1] for p in parcels[key])
            sell_qty = abs(D(t['qty']))
            if sell_qty > held:
                raise TradeError(
                    f'Oversell {t["code"]} on {t["date"]}: sold {sell_qty}, held {held}'
                )
            proceeds_total = aud_amount(t['qty'], t['price'], t['currency'],
                                        t['brokerage'], t['brokerage_currency'],
                                        t['fx'], False)
            remaining = sell_qty
            proceeds_left = proceeds_total
            sale_picks = []
            if method == 'specific':
                sale_picks = _specific_sale_picks(t, unused_picks, sell_qty)
            while remaining > 0:
                held_parcels = parcels[key]
                if method == 'specific':
                    if not sale_picks:
                        raise MethodError(
                            f"specific parcel picks for {t['code']} {t['date']} "
                            f"do not cover the sale quantity")
                    pick = sale_picks[0]
                    index = _parcel_index_by_id(held_parcels, pick['parcel_id'])
                    if index is None:
                        raise MethodError(
                            f"parcel {pick['parcel_id']} is not held for "
                            f"{t['code']}.{t['market']} on {t['date']}")
                    p = held_parcels[index]
                    if pick['qty'] > p[1]:
                        raise MethodError(
                            f"parcel {pick['parcel_id']} holds {p[1]} but pick "
                            f"qty is {pick['qty']}")
                    take = pick['qty']
                    if take > remaining:
                        raise MethodError(
                            f"specific picks for {t['code']} {t['date']} exceed "
                            f"the sale quantity")
                    sale_picks[0] = dict(pick, qty=pick['qty'] - take)
                    if sale_picks[0]['qty'] == 0:
                        sale_picks.pop(0)
                else:
                    if not held_parcels:
                        raise TradeError(
                            f'Oversell {t["code"]} on {t["date"]}: '
                            f'sold {sell_qty}, held {held}'
                        )
                    unit_proceeds = proceeds_total / sell_qty
                    index = _ordered_parcel_indices(
                        held_parcels, method, t['date'], unit_proceeds, discount)[0]
                    p = held_parcels[index]
                    take = min(p[1], remaining)
                # Last slice of a parcel or sale takes the remainder so parts
                # reconstruct the original cost base / net proceeds exactly.
                cost = p[2] if take == p[1] else p[2] * take / p[1]
                proceeds = proceeds_left if take == remaining else proceeds_total * take / sell_qty
                _record_disposal(disposals, t, p, take, cost, proceeds)
                _consume_parcel(held_parcels, index, take, cost)
                remaining -= take
                proceeds_left -= proceeds
        _assert_parcels_non_negative(parcels, t)
    if method == 'specific' and unused_picks:
        leftover = unused_picks[0]
        raise MethodError(
            f"parcel pick for {leftover['code']} {leftover['sale_date']} "
            f"does not match a sale")
    return disposals, parcels, warnings


def _specific_sale_picks(trade, unused_picks, sell_qty):
    trade_parcel_id = trade.get('parcel_id')
    file_picks = _picks_for_sale(unused_picks, trade)
    if trade_parcel_id is not None and file_picks:
        raise MethodError(
            f"sale {trade['code']} {trade['date']} has both a parcel_id and "
            "parcel-picks rows; use one source")
    if trade_parcel_id is not None:
        return [{
            'code': trade['code'], 'market': trade['market'],
            'sale_date': trade['date'], 'parcel_id': trade_parcel_id,
            'qty': sell_qty,
        }]
    if not file_picks:
        raise MethodError(
            f"specific method needs parcel picks for {trade['code']} "
            f"{trade['date']}")
    matched = []
    remaining = sell_qty
    index = 0
    while index < len(unused_picks) and remaining > 0:
        pick = unused_picks[index]
        if (pick['code'] == trade['code'] and pick['market'] == trade['market']
                and pick['sale_date'] == trade['date']):
            take = min(pick['qty'], remaining)
            matched.append(dict(pick, qty=take))
            pick['qty'] -= take
            remaining -= take
            if pick['qty'] == 0:
                unused_picks.pop(index)
                continue
        index += 1
    if remaining != 0:
        raise MethodError(
            f"specific picks for {trade['code']} {trade['date']} total "
            f"{sell_qty - remaining}, sale quantity is {sell_qty}")
    return matched


def compare_methods(trades, fy, prior_losses=DEFAULT_PRIOR_LOSSES,
                    discount=DEFAULT_DISCOUNT, parcel_picks=None):
    """Side-by-side FY summaries for each automatic parcel method.

    Specific-parcel is included only when picks are supplied. FIFO remains
    the default locked method until the caller chooses another.
    """
    methods = list(COMPARE_METHODS)
    if parcel_picks:
        methods.append('specific')
    rows = []
    for method in methods:
        disposals, _, warnings = run(
            trades, method=method, parcel_picks=parcel_picks, discount=discount)
        summary = fy_summary(disposals, fy, prior_losses, discount)
        rows.append({'method': method, 'summary': summary, 'warnings': warnings})
    return rows


def fy_summary(disposals, fy, prior_losses=DEFAULT_PRIOR_LOSSES, discount=DEFAULT_DISCOUNT):
    start, end = date(fy - 1, 7, 1), date(fy, 6, 30)
    prior_losses, discount = D(prior_losses), D(discount)
    if prior_losses < 0:
        raise AmountError('prior_losses cannot be negative')
    prior_losses = money_round(prior_losses) or Decimal('0.00')
    d = [x for x in disposals if start <= x['sale_date'] <= end]
    # Quantize each parcel gain to cents before bucketing so FY totals
    # are a sum of reported parcel amounts, not a rounded residual.
    gains = [(money_round(x['gain']), x['long_term']) for x in d]
    short = dsum(g for g, long_term in gains if g > 0 and not long_term)
    long_ = dsum(g for g, long_term in gains if g > 0 and long_term)
    losses = -dsum(g for g, _ in gains if g < 0)
    total_gains = short + long_
    # Losses (current then prior) offset short-term first, then long-term
    avail = losses + prior_losses
    off_short = min(avail, short); avail -= off_short
    off_long = min(avail, long_); avail -= off_long
    discount_amount = money_round((long_ - off_long) * discount)
    net = (short - off_short) + (long_ - off_long) - discount_amount
    return {'fy': fy, 'short': short, 'long': long_, 'losses': losses,
                'prior_losses': prior_losses,
                'total_gains': total_gains, 'losses_applied': losses + prior_losses - avail,
                'carried_forward': avail, 'discount_amount': discount_amount,
                'net': net, 'disposals': d}


def multi_fy_summaries(disposals, first_fy, last_fy,
                       prior_losses=DEFAULT_PRIOR_LOSSES,
                       discount=DEFAULT_DISCOUNT):
    """Summaries for consecutive FYs, chaining 18V into the next year.

    Every year from first_fy to last_fy inclusive is computed, including
    years with no disposals, so carried-forward losses are never dropped
    across a quiet year. prior_losses seeds only the first year (losses
    carried in from before the run); later years take the previous
    year's carried_forward automatically.
    """
    for fy in (first_fy, last_fy):
        if isinstance(fy, bool) or not isinstance(fy, int) or not 2 <= fy <= 9999:
            raise LossStateError(f'financial year must be an int, got {fy!r}')
    if last_fy < first_fy:
        raise LossStateError(
            f'last FY {last_fy} is before first FY {first_fy}')
    summaries = []
    carried = D(prior_losses)
    for fy in range(first_fy, last_fy + 1):
        summary = fy_summary(disposals, fy, carried, discount)
        summaries.append(summary)
        carried = summary['carried_forward']
    return summaries


_LOSS_STATE_FIELDS = {'prior_losses', 'carried_forward',
                      'total_gains_18h', 'net_capital_gain_18a'}


def _state_amount(value, fy, field):
    if not isinstance(value, str):
        raise LossStateError(
            f'loss state FY{fy} {field} must be a decimal string, '
            f'got {type(value).__name__}')
    try:
        amount = D(value)
    except AmountError as exc:
        raise LossStateError(
            f'loss state FY{fy} {field} is not a decimal: {value!r}') from exc
    if amount < 0:
        raise LossStateError(f'loss state FY{fy} {field} cannot be negative')
    return money_round(amount) or Decimal('0.00')


def load_loss_state(path):
    """Load persisted per-FY loss carry-forward; {} if the file is absent.

    Returns {fy: {'prior_losses': Decimal, 'carried_forward': Decimal,
    ...}} with any recorded 18H/18A audit totals. Malformed state raises
    LossStateError rather than silently resetting losses to zero.
    """
    state_path = Path(path)
    if not state_path.exists():
        return {}
    try:
        raw = json.loads(state_path.read_text(encoding='utf-8'))
    except (OSError, UnicodeDecodeError, json.JSONDecodeError) as exc:
        raise LossStateError(f'cannot read loss state {path}: {exc}') from exc
    if not isinstance(raw, dict) or raw.get('version') != LOSS_STATE_VERSION:
        raise LossStateError(
            f'loss state {path} must be a JSON object with '
            f'"version": {LOSS_STATE_VERSION}')
    years = raw.get('years')
    if not isinstance(years, dict) or set(raw) != {'version', 'years'}:
        raise LossStateError(f'loss state {path} must contain only '
                             '"version" and "years"')
    state = {}
    for key, entry in years.items():
        if not (isinstance(key, str) and len(key) == 4 and key.isdigit()):
            raise LossStateError(f'loss state year key must be YYYY, got {key!r}')
        fy = int(key)
        if not isinstance(entry, dict):
            raise LossStateError(f'loss state FY{fy} must be an object')
        unknown = set(entry) - _LOSS_STATE_FIELDS
        if unknown:
            raise LossStateError(
                f'loss state FY{fy} has unknown fields: {sorted(unknown)}')
        if 'prior_losses' not in entry or 'carried_forward' not in entry:
            raise LossStateError(
                f'loss state FY{fy} needs prior_losses and carried_forward')
        state[fy] = {field: _state_amount(value, fy, field)
                     for field, value in entry.items()}
    return state


def save_loss_state(path, state):
    """Persist loss state atomically (temp file in same dir, then replace)."""
    state_path = Path(path)
    years = {}
    for fy in sorted(state):
        entry = state[fy]
        years[str(fy)] = {
            field: str(money_round(entry[field]))
            for field in sorted(entry) if field in _LOSS_STATE_FIELDS
        }
    payload = {'version': LOSS_STATE_VERSION, 'years': years}
    state_path.parent.mkdir(parents=True, exist_ok=True)
    tmp = state_path.with_name(state_path.name + '.tmp')
    tmp.write_text(json.dumps(payload, indent=2) + '\n', encoding='utf-8')
    tmp.replace(state_path)


def opening_prior_losses(state, first_fy, explicit=None):
    """Losses carried into first_fy, from state or an explicit seed.

    An explicit seed is only for losses from before the recorded years:
    it must not contradict a recorded previous year, and a state with
    earlier years but no immediate predecessor is a gap that must be
    filled by a multi-FY run (or seeded explicitly), never guessed.
    """
    previous = state.get(first_fy - 1)
    if explicit is not None:
        if D(explicit) < 0:
            raise AmountError('prior_losses cannot be negative')
        explicit = money_round(D(explicit)) or Decimal('0.00')
        if previous is not None and previous['carried_forward'] != explicit:
            raise LossStateError(
                f'--prior-losses {explicit} contradicts recorded '
                f'FY{first_fy - 1} losses carried forward '
                f"{previous['carried_forward']}; omit --prior-losses to "
                'use the recorded 18V, or correct the loss state')
        return explicit
    if previous is not None:
        return previous['carried_forward']
    earlier = [fy for fy in state if fy < first_fy]
    if earlier:
        raise LossStateError(
            f'loss state records FY{max(earlier)} but not FY{first_fy - 1}; '
            f'run --from-fy {max(earlier) + 1} --to-fy {first_fy} to chain '
            '18V across the gap, or seed --prior-losses explicitly')
    return Decimal(0)


def record_loss_summaries(state, summaries):
    """Merge computed summaries into state, refusing stale downstream years.

    Recomputing a year whose 18V changes while the next year is already
    recorded (and not recomputed in the same batch) would leave that
    next year's brought-forward losses wrong, so it raises instead of
    persisting an inconsistent chain.
    """
    batch = {s['fy'] for s in summaries}
    merged = {fy: dict(entry) for fy, entry in state.items()}
    for summary in summaries:
        fy = summary['fy']
        following = merged.get(fy + 1)
        if (following is not None and fy + 1 not in batch
                and following['prior_losses'] != summary['carried_forward']):
            raise LossStateError(
                f'FY{fy} losses carried forward changed to '
                f"{summary['carried_forward']} but FY{fy + 1} was recorded "
                f"with prior losses {following['prior_losses']}; rerun "
                f'--from-fy {fy} --to-fy {fy + 1} so 18V re-chains')
        merged[fy] = {
            'prior_losses': money_round(summary['prior_losses']),
            'carried_forward': money_round(summary['carried_forward']),
            'total_gains_18h': money_round(summary['total_gains']),
            'net_capital_gain_18a': money_round(summary['net']),
        }
    return merged


def money(x):
    return f"${money_round(x):,.2f}"


def income_summary(path, fy):
    sheet_rows = list(read_xlsx(path).values())
    rows = sheet_rows[0]
    start, end = date(fy - 1, 7, 1), date(fy, 6, 30)
    epoch = date(1899, 12, 30)
    section, hdr, totals = None, None, defaultdict(lambda: defaultdict(D))
    for r in rows:
        if not r or not r[0]:
            continue
        if r[0] in ('Non Trust Income', 'Trust Income', 'Foreign Income'):
            section = r[0]; continue
        if r[0] == 'Code':
            hdr = r; continue
        if r[0] == 'Total' or hdr is None or section is None:
            continue
        try:
            paid = epoch + timedelta(days=int(D(r[2])))
        except (TypeError, ValueError, AmountError):
            continue
        if not (start <= paid <= end):
            continue
        for i, col in enumerate(hdr):
            if i >= 3 and col and col != 'Comments':
                try:
                    totals[section][col] += D(r[i] or 0)
                except (AmountError, ArithmeticError, ValueError):
                    pass
    return totals



def print_summary(s, discount, method=DEFAULT_METHOD):
    fy = s['fy']
    print(f"CGT FY{fy} (1 Jul {fy-1} - 30 Jun {fy}), {method}, "
          f"{discount*100:.0f}% discount")
    print(f"  Short-term gains:        {money(s['short'])}")
    print(f"  Long-term gains:         {money(s['long'])}")
    print(f"  Total gains (18H):       {money(s['total_gains'])}")
    print(f"  Current-year losses:     {money(s['losses'])}")
    print(f"  Prior-year losses b/f:   {money(s['prior_losses'])}")
    print(f"  Losses applied:          {money(s['losses_applied'])}")
    print(f"  CGT discount amount:     {money(s['discount_amount'])}")
    print(f"  Net capital gain (18A):  {money(s['net'])}")
    print(f"  Losses carried fwd (18V): {money(s['carried_forward'])}")
    by = defaultdict(lambda: [D(0), D(0), D(0)])
    for x in s['disposals']:
        b = by[(x['code'], x['market'])]
        gain = money_round(x['gain'])
        if gain < 0:
            b[2] += gain
        elif x['long_term']:
            b[1] += gain
        else:
            b[0] += gain
    print("\n  By holding (short / long / losses):")
    for (code, market), b in sorted(by.items()):
        print(f"    {code}.{market}: {money(b[0])} / {money(b[1])} / {money(b[2])}")


def print_comparison(rows, fy, discount):
    print(f"CGT method comparison FY{fy} (1 Jul {fy-1} - 30 Jun {fy}), "
          f"{discount*100:.0f}% discount")
    print("Compare methods before locking one for the financial year.")
    print(f"  {'Method':<14} {'18H':>14} {'18A':>14} {'18V':>14}")
    for row in rows:
        summary = row['summary']
        print(f"  {row['method']:<14} {money(summary['total_gains']):>14} "
              f"{money(summary['net']):>14} {money(summary['carried_forward']):>14}")
        for warning in row['warnings']:
            print(f"    WARNING ({row['method']}): {warning}", file=sys.stderr)


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument('trades', nargs='?')
    ap.add_argument('--fy', type=int,
                    help='financial year ending 30 June, e.g. 2026')
    ap.add_argument('--from-fy', type=int,
                    help='first FY of a multi-year run (with --to-fy); '
                         '18V chains into each following year')
    ap.add_argument('--to-fy', type=int,
                    help='last FY of a multi-year run (with --from-fy)')
    ap.add_argument('--prior-losses', type=D, default=None,
                    help='seed losses carried in from before the first '
                         'computed year (default: from --loss-state, else 0)')
    ap.add_argument('--loss-state',
                    help='JSON file persisting per-FY 18V, e.g. '
                         'local-data/loss-carryforward.json (keep private, '
                         'out of git)')
    ap.add_argument('--discount', type=D, default=D('0.5'))
    ap.add_argument('--method', default=DEFAULT_METHOD,
                    help='parcel matching: fifo, lifo, min_cgt, max_discount '
                         'or specific (default: fifo)')
    ap.add_argument('--compare', action='store_true',
                    help='print 18H/18A/18V for each parcel method before '
                         'locking one for the FY')
    ap.add_argument('--parcel-picks',
                    help='CSV of specific-parcel selections: '
                         'code,market,sale_date,parcel_id,qty')
    ap.add_argument('--parcels', help='write parcel-level disposals CSV')
    ap.add_argument('--holdings', action='store_true')
    ap.add_argument('--income', help='Sharesight taxable_income.xlsx')
    a = ap.parse_args()

    if a.income:
        if not a.fy:
            sys.exit('--income needs --fy')
        if a.from_fy or a.to_fy or a.loss_state:
            sys.exit('--income does not take --from-fy/--to-fy/--loss-state')
        for section, cols in income_summary(a.income, a.fy).items():
            print(f"\n{section} FY{a.fy}")
            for k, v in cols.items():
                if v:
                    print(f"  {k}: {money(v)}")
        return
    if not a.trades:
        sys.exit('give a trades file')
    if bool(a.from_fy) != bool(a.to_fy):
        sys.exit('give both --from-fy and --to-fy for a multi-year run')
    if a.fy and a.from_fy:
        sys.exit('give either --fy or --from-fy/--to-fy, not both')
    try:
        method = normalise_method(a.method)
        parcel_picks = load_parcel_picks(a.parcel_picks) if a.parcel_picks else None
        trades = load_trades(a.trades)
    except (AmountError, MethodError, TradeError) as exc:
        sys.exit(str(exc))
    if a.compare:
        if a.holdings or a.parcels or a.loss_state or a.from_fy or a.to_fy:
            sys.exit('--compare prints a single-FY method table; use --fy only')
        if not a.fy:
            sys.exit('--compare needs --fy')
        try:
            rows = compare_methods(trades, a.fy, a.prior_losses or 0,
                                   a.discount, parcel_picks)
        except (AmountError, MethodError, TradeError) as exc:
            sys.exit(str(exc))
        print_comparison(rows, a.fy, a.discount)
        return
    try:
        disposals, parcels, warnings = run(
            trades, method=method, parcel_picks=parcel_picks, discount=a.discount)
    except (AmountError, MethodError, TradeError) as exc:
        sys.exit(str(exc))
    for w in warnings:
        print('WARNING:', w, file=sys.stderr)
    if a.holdings:
        if a.loss_state:
            sys.exit('--holdings does not take --loss-state')
        for (market, code), q in sorted(parcels.items()):
            qty = dsum(p[1] for p in q); cost = dsum(p[2] for p in q)
            if qty:
                print(f"{code}.{market}: qty {qty}  cost base {money(cost)}  parcels {len(q)}")
                for acquired, parcel_qty, parcel_cost, parcel_id in q:
                    print(f"    parcel {parcel_id}: acquired {acquired}  "
                          f"qty {parcel_qty}  cost base {money(parcel_cost)}")
        return
    if not a.fy and not a.from_fy:
        sys.exit('give --fy, --from-fy/--to-fy, or --holdings')
    first_fy = a.fy or a.from_fy
    last_fy = a.fy or a.to_fy
    try:
        state = load_loss_state(a.loss_state) if a.loss_state else {}
        opening = opening_prior_losses(state, first_fy, a.prior_losses)
        summaries = multi_fy_summaries(disposals, first_fy, last_fy,
                                       opening, a.discount)
        if a.loss_state:
            # Validate the merged chain before printing or writing, so a
            # refused run never leaves state half-updated.
            state = record_loss_summaries(state, summaries)
    except (AmountError, LossStateError) as exc:
        sys.exit(str(exc))
    for i, s in enumerate(summaries):
        if i:
            print()
        print_summary(s, a.discount, method)
    if a.loss_state:
        try:
            save_loss_state(a.loss_state, state)
        except OSError as exc:
            sys.exit(f'cannot write loss state {a.loss_state}: {exc}')
        print(f"\nLoss carry-forward state written to {a.loss_state}")
    if a.parcels:
        with open(a.parcels, 'w', newline='') as f:
            w = csv.writer(f)
            w.writerow(['code', 'market', 'purchase_date', 'sale_date', 'qty',
                        'cost_base', 'proceeds', 'gain', 'long_term', 'parcel_id'])
            for s in summaries:
                for x in s['disposals']:
                    w.writerow([x['code'], x['market'], x['purchase_date'],
                                x['sale_date'], x['qty'],
                                f"{x['cost_base']:.6f}",
                                f"{x['proceeds']:.6f}",
                                f"{x['gain']:.6f}", x['long_term'],
                                x.get('parcel_id', '')])
        print(f"\nParcel detail written to {a.parcels}")

if __name__ == '__main__':
    from cgt import main
    main()
