"""JSON actions over PortfolioStore for the local page. Off unless a database is given."""

from __future__ import annotations

import sqlite3
from decimal import Decimal, InvalidOperation

from divvy_ui.portfolios import Inputs

OFF = "Start divvy with --portfolio-db PATH to keep portfolios on this computer."


class PortfolioError(Exception):
    def __init__(self, status, message):
        super().__init__(message)
        self.status = status
        self.message = message


def _listing(store):
    return [
        {"id": key, "owner": owner, "selected": selected}
        for key, owner, selected in store.list_portfolios()
    ]


def _inputs(data, income):
    try:
        return Inputs(
            trades=data.get("trades"),
            income=income,
            fy=int(data.get("fy")),
            prior_losses=Decimal(str(data.get("prior_losses"))),
            discount=Decimal(str(data.get("discount"))),
        )
    except (TypeError, ValueError, InvalidOperation) as exc:
        raise PortfolioError(400, "Check the year, losses and discount") from exc


def _act(store, data):
    action = data.get("action")
    if action == "list":
        return {"available": True, "portfolios": _listing(store)}
    if action == "consolidate":
        rows = []
        total = Decimal(0)
        for key, owner, _ in store.list_portfolios():
            capital = store.report(key)["capital"]
            total += Decimal(capital["holdings_cost_total"])
            rows.append({"owner": owner, "cost": capital["holdings_cost_total_display"],
                         "positions": capital["holding_count"]})
        return {"rows": rows, "cost": f"${total:,.2f}"}
    if action == "create":
        key = store.create(data.get("owner"))
        return {"id": key, "portfolios": _listing(store)}
    key = data.get("id")
    if not isinstance(key, str):
        raise PortfolioError(400, "Choose a portfolio")
    if action == "select":
        store.select(key)
        return {"portfolios": _listing(store)}
    current = store.load(key)
    if action == "save":
        if (data.get("revision"), data.get("owner")) != (current.revision, current.owner):
            raise PortfolioError(409, "This portfolio changed elsewhere. Reload it before saving.")
        try:
            store.save(current, _inputs(data, current.inputs.income))
        except ValueError as exc:
            if "stale" in str(exc):
                raise PortfolioError(409, str(exc)) from exc
            raise
        current = store.load(key)
    elif action != "load":
        raise PortfolioError(400, "Unknown portfolio action")
    inputs = current.inputs
    income = inputs.calculate()["income"]
    return {
        "income_totals": {name: f"{amount:.2f}" for name, amount in income.items()},
        "id": current.id,
        "owner": current.owner,
        "revision": current.revision,
        "trades": inputs.trades,
        "fy": inputs.fy,
        "prior_losses": str(inputs.prior_losses),
        "discount": str(inputs.discount),
    }


def handle(store, data):
    if store is None:
        if data.get("action") == "list":
            return {"available": False, "reason": OFF, "portfolios": []}
        raise PortfolioError(409, OFF)
    try:
        return _act(store, data)
    except KeyError as exc:
        raise PortfolioError(404, "That portfolio no longer exists") from exc
    except sqlite3.Error as exc:
        raise PortfolioError(
            500, "Could not write the portfolio database. Nothing was changed."
        ) from exc
