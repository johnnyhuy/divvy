"""Effective-dated AUD events for the Divvy parcel ledger."""

from cgt import D, TradeError, _finite_amount, _record_disposal, dsum, money_round

ADJUSTMENTS = {"E4", "AMIT", "ReturnOfCapital"}
EVENTS = ADJUSTMENTS | {
    "Distribution",
    "DRP",
    "Consolidation",
    "Demerger",
    "Scrip",
    "Rename",
    "WriteOff",
}
FIELDS = (
    "effective_date",
    "discounted",
    "non_discounted",
    "assessable",
    "residual",
    "new_code",
    "cost_percent",
)


def replay(trades):
    rows = list(trades)
    if not any(t.get("effective_date") for t in rows):
        return rows
    for i, t in enumerate(rows):
        effective = t.get("effective_date")
        if effective:
            if t["type"] not in ADJUSTMENTS or effective > t["date"]:
                raise TradeError("expected an adjustment effective by its receipt date")
            rows[i] = dict(t, date=effective)
    return sorted(rows, key=lambda t: (t["date"], t["type"] == "Sell"))


def amount(t, field, *, positive=False, signed=False):
    if t.get(field) in (None, ""):
        raise TradeError(f"{t['type']} requires {field}")
    value = _finite_amount(t[field], field)
    if (not signed and value < 0) or (positive and not value):
        raise TradeError(f"invalid {field} for {t['type']}")
    return value


def validate(t):
    kind = t["type"]
    if t.get("currency") not in (None, "", "AUD") or _finite_amount(
        t.get("brokerage"), "brokerage"
    ):
        raise TradeError("events require AUD and zero brokerage")
    if kind in ADJUSTMENTS:
        amount(t, "price", signed=kind == "AMIT")
    if kind == "Distribution":
        amount(t, "discounted")
        amount(t, "non_discounted")
    if kind == "DRP":
        for field in ("qty", "price", "assessable", "residual"):
            amount(t, field)
    if kind in {"Scrip", "Demerger", "Rename"} and (
        not (t.get("new_code") or "").strip() or t["new_code"] == t["code"]
    ):
        raise TradeError("expected a distinct new_code")
    if kind in {"Consolidation", "Scrip", "Demerger"}:
        ratio = amount(t, "qty", positive=True)
        if kind == "Consolidation" and ratio >= 1:
            raise TradeError("consolidation requires a ratio below one")
    if kind == "Demerger" and amount(t, "cost_percent") > 100:
        raise TradeError("cost_percent exceeds 100")


def apply(t, parcels, disposals, next_id):
    kind = t["type"]
    key = t["market"], t["code"]
    held = parcels[key]
    if kind == "Distribution":
        # Statement discounted component is after the fund's 50% discount.
        for gain, eligible in [
            (D(t["discounted"]) * 2, True),
            (D(t["non_discounted"]), False),
        ]:
            if gain:
                disposals.append(
                    {
                        "code": t["code"],
                        "market": t["market"],
                        "name": t.get("name", ""),
                        "sale_date": t["date"],
                        "purchase_date": None,
                        "parcel_id": None,
                        "qty": D(),
                        "cost_base": D(),
                        "proceeds": gain,
                        "gain": gain,
                        "long_term": eligible,
                        "event": kind,
                    }
                )
    elif kind == "DRP":
        qty = D(t["qty"])
        if qty:
            held.append([t["date"], qty, qty * D(t["price"]), next_id])
            next_id += 1
    elif not held:
        raise TradeError(f"{kind} without holding for {key}")
    elif kind in ADJUSTMENTS:
        total = D(t["price"]) * (1 if kind == "AMIT" else -1)
        units = dsum(p[1] for p in held)
        remaining = total
        for p in held:
            delta = remaining if p is held[-1] else total * p[1] / units
            remaining -= delta
            p[2] += delta
            if p[2] < 0:
                _record_disposal(disposals, t, p, D(), D(), -p[2])
                disposals[-1]["event"] = {
                    "AMIT": "E10",
                    "E4": "E4",
                    "ReturnOfCapital": "G1",
                }[kind]
                p[2] = D()
    elif kind == "WriteOff":
        for p in held:
            _record_disposal(disposals, t, p, p[1], p[2], D())
            disposals[-1]["event"] = kind
        held.clear()
    elif kind == "Consolidation":
        for p in held:
            p[1] *= D(t["qty"])
    else:
        target = parcels[t["market"], t["new_code"]]
        for p in held:
            if kind == "Demerger":
                cost = p[2] * D(t["cost_percent"]) / 100
                p[2] -= cost
                target.append([p[0], p[1] * D(t["qty"]), cost, next_id])
                next_id += 1
            else:
                if kind == "Scrip":
                    p[1] *= D(t["qty"])
                target.append(p)
        if kind != "Demerger":
            held.clear()
        target.sort(key=lambda p: (p[0], p[3]))
    return next_id


def reconcile(trades, market, code, fy, expected):
    """Compare supplied statement fields to rounded event totals in AUD."""
    totals = dict.fromkeys(("discounted", "non_discounted", "assessable", "amit"), D())
    for t in replay(trades):
        day = t["date"]
        if (t["market"], t["code"], day.year + (day.month >= 7)) != (market, code, fy):
            continue
        kind = t["type"]
        if kind in {"DRP", "Distribution", "AMIT"}:
            validate(t)
            if kind == "DRP":
                totals["assessable"] += money_round(t["assessable"])
            elif kind == "AMIT":
                totals["amit"] += money_round(t["price"])
            else:
                for field in ("discounted", "non_discounted"):
                    totals[field] += money_round(t[field])
    if not expected or expected.keys() - totals.keys():
        raise TradeError("expected recognised annual statement fields")
    variance = {
        k: totals[k] - money_round(_finite_amount(v, k)) for k, v in expected.items()
    }
    return {"actual": totals, "variance": variance, "flagged": any(variance.values())}


def drp_register(trades):
    """Return issues with statement closing cash balances, including zero-unit periods."""
    rows = []
    for t in trades:
        if t["type"] == "DRP":
            validate(t)
            rows.append(
                {
                    "market": t["market"],
                    "code": t["code"],
                    "date": t["date"],
                    "units": D(t["qty"]),
                    "cost": D(t["qty"]) * D(t["price"]),
                    "assessable": money_round(t["assessable"]),
                    "residual": money_round(t["residual"]),
                }
            )
    return rows
