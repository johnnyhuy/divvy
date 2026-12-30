"""Opt-in local storage. Pass a private, persistent database path outside Git.

Use create(owner, Inputs(...)) to import existing CSV text without modifying
source files. Selection is a display preference only. Always load by ID and
save against the original snapshot, even if another window changes selection.
"""

import sqlite3
from contextlib import closing, contextmanager
from dataclasses import dataclass
from decimal import Decimal
from io import StringIO
from pathlib import Path
from uuid import uuid4

from income import FIELDS, income_report

from .csv_import import load_trades_from_csv_text
from .report import build_report


@dataclass(frozen=True)
class Inputs:
    trades: str = ""
    income: str = ""
    fy: int = 2026
    prior_losses: Decimal = Decimal(0)
    discount: Decimal = Decimal("0.5")

    def calculate(self):
        if type(self.fy) is not int or not 1986 <= self.fy <= 2100:
            raise ValueError("Invalid financial year")
        for amount in (self.prior_losses, self.discount):
            if not isinstance(amount, Decimal) or not amount.is_finite() or amount < 0:
                raise ValueError("Expected a finite non-negative Decimal")
        if self.discount > 1:
            raise ValueError("Invalid discount")
        if not isinstance(self.trades, str) or not isinstance(self.income, str):
            raise TypeError("Expected CSV text")
        trades = load_trades_from_csv_text(self.trades) if self.trades else []
        register = (
            self.income.removeprefix("\ufeff") if self.income else ",".join(FIELDS)
        )
        return {
            "capital": build_report(trades, self.fy, self.prior_losses, self.discount),
            "income": income_report(StringIO(register, newline=""), self.fy),
        }

    def _values(self):
        self.calculate()  # Validate both registers before replacing either.
        return (
            self.trades,
            self.income,
            self.fy,
            str(self.prior_losses),
            str(self.discount),
        )


@dataclass(frozen=True)
class Portfolio:
    id: str
    owner: str
    revision: int
    inputs: Inputs


class PortfolioStore:
    def __init__(self, path: Path):
        self.path = Path(path).absolute()
        with self._transaction() as db:
            db.execute("""CREATE TABLE IF NOT EXISTS portfolios (
                id TEXT PRIMARY KEY, owner TEXT NOT NULL, revision INTEGER NOT NULL,
                trades TEXT NOT NULL, income TEXT NOT NULL, fy INTEGER NOT NULL,
                prior_losses TEXT NOT NULL, discount TEXT NOT NULL
            )""")
            db.execute("""CREATE TABLE IF NOT EXISTS selection (
                singleton INTEGER PRIMARY KEY CHECK(singleton = 1),
                portfolio_id TEXT NOT NULL REFERENCES portfolios(id)
            )""")

    @contextmanager
    def _transaction(self):
        with closing(sqlite3.connect(self.path)) as db:
            db.execute("PRAGMA foreign_keys = ON")
            with db:
                yield db

    def create(self, owner: str, inputs: Inputs = Inputs()) -> str:
        if not isinstance(owner, str) or not owner.strip():
            raise ValueError("Owner required")
        key = uuid4().hex
        with self._transaction() as db:
            db.execute(
                "INSERT INTO portfolios VALUES (?, ?, 1, ?, ?, ?, ?, ?)",
                (key, owner.strip(), *inputs._values()),
            )
            db.execute("INSERT OR IGNORE INTO selection VALUES (1, ?)", (key,))
        return key

    def list_portfolios(self) -> list[tuple[str, str, bool]]:
        """Return (ID, owner, selected) in creation order."""
        with self._transaction() as db:
            rows = db.execute("""SELECT id, owner, id = portfolio_id
                                 FROM portfolios CROSS JOIN selection ORDER BY portfolios.rowid""")
            return [(key, owner, bool(active)) for key, owner, active in rows]

    def select(self, key: str):
        with self._transaction() as db:
            result = db.execute(
                """UPDATE selection SET portfolio_id = ?
                                   WHERE EXISTS (SELECT 1 FROM portfolios WHERE id = ?)""",
                (key, key),
            )
            if not result.rowcount:
                raise KeyError(key)

    def load(self, key: str) -> Portfolio:
        with self._transaction() as db:
            row = db.execute(
                """SELECT owner, revision, trades, income, fy, prior_losses, discount
                                FROM portfolios WHERE id = ?""",
                (key,),
            ).fetchone()
        if row is None:
            raise KeyError(key)
        owner, revision, trades, income, fy, losses, discount = row
        return Portfolio(
            key,
            owner,
            revision,
            Inputs(trades, income, fy, Decimal(losses), Decimal(discount)),
        )

    def save(self, original: Portfolio, inputs: Inputs, then=None):
        """``then(db, revision)`` runs in the same transaction as the update."""
        with self._transaction() as db:
            result = db.execute(
                """UPDATE portfolios SET trades=?, income=?, fy=?,
                                   prior_losses=?, discount=?, revision=revision+1
                                   WHERE id=? AND revision=? AND owner=?""",
                (*inputs._values(), original.id, original.revision, original.owner),
            )
            if not result.rowcount:
                raise ValueError("Unknown or stale portfolio, reload before saving")
            if then:
                then(db, original.revision + 1)

    def report(self, key: str):
        return self.load(key).inputs.calculate()
