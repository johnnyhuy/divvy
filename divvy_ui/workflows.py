"""JSON actions joining the local page to import, review, cash and performance.

Every action names a saved portfolio, so nothing crosses between entities.
Previews write nothing. A commit resends the file and is refused if the file
or the portfolio changed since it was previewed.
"""

from __future__ import annotations

import base64
import binascii
import csv
import hashlib
import io
import json
import sqlite3
import tempfile
import zipfile
from dataclasses import replace
from datetime import date, datetime, timezone
from pathlib import Path

import cash
import divvy_review
from divvy_ui import broker_csv, sharesight
from divvy_ui.csv_import import MAX_CSV_BYTES, CsvImportError, load_trades_from_csv_text
from divvy_ui.performance import (
    InMemoryMarketData,
    MarketDataError,
    PerformanceError,
    calculate_performance,
    load_income_register_events,
    synthetic_demo_market_data,
)
from divvy_ui.portfolio_routes import OFF

MAX_BODY_BYTES = 12 * 1024 * 1024
MAX_XLSX_BYTES = 5 * 1024 * 1024
MAX_XLSX_EXPANDED_BYTES = 50 * 1024 * 1024
STALE = "This portfolio changed since the preview. Preview again."


class WorkflowError(Exception):
    def __init__(self, status, message, errors=None):
        super().__init__(message)
        self.status = status
        self.message = message
        self.errors = errors or []


# Request fields


def _text(data, name, limit=MAX_CSV_BYTES, required=True):
    value = data.get(name)
    if value in (None, "") and not required:
        return None
    if not isinstance(value, str) or not value.strip():
        raise WorkflowError(400, f"Supply {name}")
    if len(value.encode("utf-8")) > limit:
        raise WorkflowError(413, f"{name} is too large")
    return value


def _lines(message):
    return [{"message": line} for line in str(message).split("\n") if line]


# Storage


def _ensure(store):
    with store._transaction() as db:
        db.execute("""CREATE TABLE IF NOT EXISTS workspace_state (
            portfolio_id TEXT, name TEXT, revision INTEGER NOT NULL, value TEXT NOT NULL,
            PRIMARY KEY(portfolio_id, name))""")
        db.execute("""CREATE TABLE IF NOT EXISTS import_history (
            id INTEGER PRIMARY KEY AUTOINCREMENT, portfolio_id TEXT NOT NULL,
            kind TEXT NOT NULL, filename TEXT NOT NULL, sha256 TEXT NOT NULL,
            created TEXT NOT NULL, summary TEXT NOT NULL, before TEXT NOT NULL,
            after_revision INTEGER NOT NULL, undone INTEGER NOT NULL DEFAULT 0)""")


def _state(db, key, name):
    row = db.execute(
        "SELECT revision, value FROM workspace_state WHERE portfolio_id=? AND name=?",
        (key, name),
    ).fetchone()
    return (row[0], json.loads(row[1])) if row else (0, None)


def _put_state(db, key, name, value):
    revision = _state(db, key, name)[0] + 1
    db.execute(
        "INSERT OR REPLACE INTO workspace_state VALUES (?,?,?,?)",
        (key, name, revision, json.dumps(value)),
    )
    return revision


def _get_state(store, key, name):
    with store._transaction() as db:
        return _state(db, key, name)


def _set_state(store, key, name, revision, value):
    """Replace one stored value only if nobody else has since ``revision``."""
    with store._transaction() as db:
        db.execute("BEGIN IMMEDIATE")
        if _state(db, key, name)[0] != revision:
            raise WorkflowError(409, "This changed elsewhere. Reload and try again.")
        return _put_state(db, key, name, value)


def _save(store, portfolio, inputs, then):
    try:
        store.save(portfolio, inputs, then=then)
    except ValueError as exc:
        if "stale" in str(exc):
            raise WorkflowError(409, STALE) from exc
        raise


# Imports


def _check_commit(portfolio, data, digest):
    if data.get("revision") != portfolio.revision:
        raise WorkflowError(409, STALE)
    if data.get("sha256") != digest:
        raise WorkflowError(409, "The file is not the one that was previewed. Preview again.")


def _record_import(store, portfolio, kind, inputs, data, digest, counts, refs=None):
    """Save the new inputs and what is needed to reverse them, in one transaction."""
    filename = _text(data, "filename", 255)
    old_refs = _get_state(store, portfolio.id, "broker_refs")[1] or {}
    before = {
        "trades": portfolio.inputs.trades,
        "income": portfolio.inputs.income,
        "refs": old_refs,
    }
    summary = json.dumps(counts)

    def then(db, revision):
        if refs is not None:
            _put_state(db, portfolio.id, "broker_refs", refs)
        db.execute(
            """INSERT INTO import_history (portfolio_id, kind, filename, sha256, created,
               summary, before, after_revision) VALUES (?,?,?,?,?,?,?,?)""",
            (
                portfolio.id,
                kind,
                Path(filename).name,
                digest,
                datetime.now(timezone.utc).isoformat(timespec="seconds"),
                summary,
                json.dumps(before),
                revision,
            ),
        )

    _save(store, portfolio, inputs, then)


def _counts(rows):
    found = {"new": 0, "duplicate": 0, "skipped": 0, "error": 0}
    for row in rows:
        name = "skipped" if row["status"] == "rejected" else row["status"]
        if name != "undecided":  # Still a question, not a result.
            found[name] += 1
    return found


def _broker(store, portfolio, data):
    content = _text(data, "content")
    digest = hashlib.sha256(content.encode("utf-8")).hexdigest()
    mapping = data.get("mapping") or {}
    raw_decisions = data.get("decisions") or {}
    if not isinstance(mapping, dict) or not isinstance(raw_decisions, dict):
        raise WorkflowError(400, "Check the column mapping and row answers")
    try:
        decisions = {int(row): answer for row, answer in raw_decisions.items()}
    except ValueError as exc:
        raise WorkflowError(400, "Row answers must name a row number") from exc
    refs = _get_state(store, portfolio.id, "broker_refs")[1] or {}
    old_refs = dict(refs)
    report = {}
    notes = []

    def say(*parts):
        line = " ".join(str(part) for part in parts)
        if "skipped non-trade" in line or "recorded as market" in line:
            notes.append(line)

    with tempfile.TemporaryDirectory() as folder:
        source = Path(folder) / "upload.csv"
        source.write_text(content, encoding="utf-8")
        try:
            after = broker_csv.preview(
                source,
                portfolio.inputs.trades.encode("utf-8"),
                fmt=data.get("format") or "auto",
                user_map={str(k): str(v) for k, v in mapping.items() if v},
                default_fx=data.get("fx") or None,
                default_currency=data.get("currency") or None,
                refs=refs,
                decisions=decisions,
                report=report,
                say=say,
            )
        except (ValueError, ArithmeticError, csv.Error) as exc:
            raise WorkflowError(
                400, "Nothing was imported. Fix these rows.", _lines(exc)
            ) from exc
    counts = _counts(report["rows"])
    counts["skipped"] += sum("skipped non-trade" in note for note in notes)
    return after, report, notes, counts, refs, old_refs, digest


def _import_broker(store, portfolio, data, commit):
    after, report, notes, counts, refs, old_refs, digest = _broker(store, portfolio, data)
    if commit:
        _check_commit(portfolio, data, digest)
        if report["questions"]:
            raise WorkflowError(400, "Answer every ambiguous row first")
        trades = after.decode("utf-8-sig")
        if trades != portfolio.inputs.trades or refs != old_refs:
            inputs = replace(portfolio.inputs, trades=trades)
            _record_import(store, portfolio, "broker", inputs, data, digest, counts, refs)
        return {"saved": True, "counts": counts}
    return {
        "revision": portfolio.revision,
        "sha256": digest,
        "counts": counts,
        "rows": report["rows"],
        "decisions": report["questions"],
        "notes": notes,
    }


def _workbook(data):
    encoded = _text(data, "content", MAX_XLSX_BYTES * 4 // 3 + 4)
    try:
        raw = base64.b64decode(encoded, validate=True)
        with zipfile.ZipFile(io.BytesIO(raw)) as archive:
            expanded = sum(item.file_size for item in archive.infolist())
    except (binascii.Error, ValueError, zipfile.BadZipFile) as exc:
        raise WorkflowError(400, "That is not a readable .xlsx workbook") from exc
    if len(raw) > MAX_XLSX_BYTES or expanded > MAX_XLSX_EXPANDED_BYTES:
        raise WorkflowError(413, "The workbook is too large")
    return raw


def _read_workbook(work):
    try:
        return work()
    except sharesight.MigrationError as exc:
        errors = [
            {"message": f"{item['location']}: {item['message']}"}
            if isinstance(item, dict) and "location" in item
            else {"message": str(item)}
            for item in exc.errors
        ]
        raise WorkflowError(
            400, "Nothing was imported.", errors or _lines(exc.message)
        ) from exc
    except Exception as exc:  # A damaged workbook can raise anything.
        raise WorkflowError(400, "That workbook could not be read") from exc


def _import_workbook(store, portfolio, data, commit):
    raw = _workbook(data)
    digest = hashlib.sha256(raw).hexdigest()
    kind = data.get("kind")
    if kind not in ("trades", "income"):
        raise WorkflowError(400, "Choose trades or income")

    def work():
        config = sharesight.load_mapping(kind, mapping=data.get("mapping") or {})
        current = portfolio.inputs.trades if kind == "trades" else portfolio.inputs.income
        run = sharesight.preview_trades if kind == "trades" else sharesight.preview_income
        return current, run(
            io.BytesIO(raw), current.encode("utf-8"), config=config, verify_totals=True
        )

    current, result = _read_workbook(work)
    counts = {
        "new": len(result["new_rows"]),
        "duplicate": len(result["duplicate_rows"]),
        "skipped": len(result["skipped_rows"]),
        "error": len(result["errors"]),
    }
    if commit:
        _check_commit(portfolio, data, digest)
        after = result["after_bytes"].decode("utf-8-sig")
        if counts["new"] and after != current:
            inputs = replace(portfolio.inputs, **{kind: after})
            _record_import(store, portfolio, f"workbook {kind}", inputs, data, digest, counts)
        return {"saved": True, "counts": counts}
    return json.loads(
        json.dumps(
            {
                "revision": portfolio.revision,
                "sha256": digest,
                "counts": counts,
                "rows": result["new_rows"],
                "duplicates": result["duplicate_rows"],
                "skipped": result["skipped_rows"],
                "reconciliation": result["reconciliation"],
            },
            default=str,
        )
    )


def _history(store, portfolio):
    with store._transaction() as db:
        rows = db.execute(
            """SELECT id, kind, filename, sha256, created, summary, after_revision, undone
               FROM import_history WHERE portfolio_id=? ORDER BY id DESC""",
            (portfolio.id,),
        ).fetchall()
    return {
        "imports": [
            {
                "id": key,
                "kind": kind,
                "filename": filename,
                "sha256": digest,
                "created": created,
                "counts": json.loads(summary),
                "undone": bool(undone),
                "undoable": not undone and revision == portfolio.revision,
            }
            for key, kind, filename, digest, created, summary, revision, undone in rows
        ]
    }


def _undo_import(store, portfolio, data):
    with store._transaction() as db:
        row = db.execute(
            """SELECT before, after_revision, undone FROM import_history
               WHERE id=? AND portfolio_id=?""",
            (data.get("import_id"), portfolio.id),
        ).fetchone()
    if row is None:
        raise WorkflowError(404, "That import is not in this portfolio")
    before, revision, undone = json.loads(row[0]), row[1], row[2]
    if undone or revision != portfolio.revision:
        raise WorkflowError(
            409, "The portfolio changed after that import, so it cannot be undone."
        )

    def then(db, _revision):
        _put_state(db, portfolio.id, "broker_refs", before["refs"])
        db.execute("UPDATE import_history SET undone=1 WHERE id=?", (data["import_id"],))

    inputs = replace(portfolio.inputs, trades=before["trades"], income=before["income"])
    _save(store, portfolio, inputs, then)
    return {"saved": True}


# Review queue


def _review(store, portfolio, action, data):
    def run(**extra):
        try:
            return divvy_review.review(portfolio.id, action, db=store.path, **extra)
        except ValueError as exc:
            message = str(exc)
            conflict = "stale" in message or "conflicts" in message
            raise WorkflowError(409 if conflict else 400, message) from exc

    if action in ("list", "confirmed"):
        return {"items": run()}
    source = _text(data, "source", 300)
    if action == "history":
        return {"history": run(source=source)}
    if action == "stage":
        return run(source=source, kind=data.get("kind"), data=data.get("data"))
    return run(source=source, revision=data.get("revision"), data=data.get("data"))


# Cash


def _cash_run(ledger, statement, key):
    """Reconcile in a private temporary folder; the parsers read files."""
    with tempfile.TemporaryDirectory() as folder:
        ledger_path = Path(folder) / "ledger.csv"
        ledger_path.write_text(ledger, encoding="utf-8", newline="")
        statement_path = None
        if statement is not None:
            statement_path = Path(folder) / "statement.csv"
            statement_path.write_text(statement, encoding="utf-8", newline="")
        try:
            balances, differences = cash.reconcile(ledger_path, key, statement_path)
        except (ValueError, csv.Error) as exc:
            raise WorkflowError(400, f"Cash files: {exc}") from exc
    return balances, differences


def _ledger_rows(ledger, key):
    reader = csv.DictReader(io.StringIO(ledger.removeprefix("\ufeff"), newline=""))
    return [
        {name: value.strip() for name, value in row.items()}
        for row in reader
        if (row.get("portfolio") or "").strip() == key
    ]


def _cash_view(state):
    if not state or not state["ledger"]:
        return {
            "entries": [],
            "balances": [],
            "differences": [],
            "statement": False,
            "key": None,
            "filename": None,
        }
    ledger, statement, key = state["ledger"], state["statement"], state["key"]
    balances, differences = _cash_run(ledger, statement, key)
    entries = _ledger_rows(ledger, key)
    for entry in entries:
        place = f"{entry['account']} {entry['currency']} {entry['reference']}"
        found = [d for d in differences if d.split(" ", 1)[1] == place]
        if statement is None:
            entry["status"] = "Unchecked"
        else:
            entry["status"] = found[0].split()[0].title() if found else "Matched"
    return {
        "entries": entries,
        "balances": [
            {"account": account, "currency": currency, "balance": f"{amount:.2f}"}
            for (account, currency), amount in sorted(balances.items())
        ],
        "differences": differences,
        "statement": statement is not None,
        "key": key,
        "filename": state["filename"],
    }


def _cash_reply(revision, state):
    return {
        **_cash_view(state),
        "revision": revision,
        "undoable": bool(state and state.get("previous") is not None),
    }


def _cash(store, portfolio, action, data):
    revision, state = _get_state(store, portfolio.id, "cash")
    if action == "get":
        return _cash_reply(revision, state)
    if action == "reverse":
        if not state or not state["ledger"]:
            raise WorkflowError(400, "Upload a cash ledger first")
        if data.get("revision") != revision:
            raise WorkflowError(409, "The cash ledger changed. Reload and try again.")
        reference = _text(data, "reference", 200)
        try:
            day = date.fromisoformat(_text(data, "date", 10)).isoformat()
        except ValueError as exc:
            raise WorkflowError(400, "Use a YYYY-MM-DD reversal date") from exc
        original = [
            row for row in _ledger_rows(state["ledger"], state["key"])
            if row["reference"] == reference
        ]
        if not original:
            raise WorkflowError(400, "That reference is not in the ledger")
        out = io.StringIO()
        row = original[0]
        csv.writer(out, lineterminator="\n").writerow(
            [state["key"], f"rev-{reference}", day, row["account"], row["currency"],
             "reversal", "", reference]
        )
        ledger = state["ledger"].rstrip("\n") + "\n" + out.getvalue()
        _cash_run(ledger, state["statement"], state["key"])
        # A reversal is itself the correction, so there is no undo for it.
        state = {**state, "ledger": ledger, "previous": None}
        return _cash_reply(_set_state(store, portfolio.id, "cash", revision, state), state)
    if action == "undo":
        if not state or state.get("previous") is None:
            raise WorkflowError(400, "There is no upload to undo")
        if data.get("revision") != revision:
            raise WorkflowError(409, "The cash ledger changed. Reload and try again.")
        state = {**state["previous"], "previous": None}
        return _cash_reply(_set_state(store, portfolio.id, "cash", revision, state), state)
    if action not in ("preview", "commit"):
        raise WorkflowError(400, "Unknown cash action")

    incoming = {
        "ledger": _text(data, "ledger"),
        "statement": _text(data, "statement", required=False),
        "key": _text(data, "key", 200).strip(),
        "filename": Path(_text(data, "filename", 255)).name,
    }
    view = _cash_view(incoming)
    removed, changed = [], []
    if state and state["ledger"]:
        fresh = {row["reference"]: row for row in _ledger_rows(incoming["ledger"], incoming["key"])}
        for row in _ledger_rows(state["ledger"], state["key"]):
            other = fresh.get(row["reference"])
            if other is None:
                removed.append(row["reference"])
            elif {k: v for k, v in other.items() if k != "portfolio"} != {
                k: v for k, v in row.items() if k != "portfolio"
            }:
                changed.append(row["reference"])
    if action == "preview":
        return {**view, "revision": revision, "removed": removed, "changed": changed}
    if data.get("revision") != revision:
        raise WorkflowError(409, "The cash ledger changed. Preview again.")
    if (removed or changed) and data.get("accept_removed") is not True:
        raise WorkflowError(409, "This upload removes or changes saved entries. Confirm it.")
    previous = (
        {k: v for k, v in state.items() if k != "previous"}
        if state
        else {"ledger": "", "statement": None, "key": None, "filename": None}
    )
    state = {**incoming, "previous": previous}
    return _cash_reply(_set_state(store, portfolio.id, "cash", revision, state), state)


# Performance


def _no_floats(raw):
    raise MarketDataError(f"Market data number {raw} must be a quoted decimal string")


def _market_payload(content):
    try:
        payload = json.loads(content, parse_float=_no_floats)
        InMemoryMarketData.from_dict(payload)
    except json.JSONDecodeError as exc:
        raise WorkflowError(400, "The market data file is not JSON") from exc
    except (ValueError, TypeError, AttributeError) as exc:
        raise WorkflowError(400, str(exc)) from exc
    return payload


def _market_view(store, portfolio):
    state = _get_state(store, portfolio.id, "market")[1]
    if not state:
        return {"filename": None, "benchmarks": [], "as_of": None}
    payload = state["payload"]
    days = [day for series in (payload.get("prices") or {}).values() for day in series]
    return {
        "filename": state["filename"],
        "benchmarks": sorted(payload.get("benchmarks") or {}),
        "as_of": max(days, default=None),
    }


def _market(store, portfolio, action, data):
    if action == "get":
        return _market_view(store, portfolio)
    if action != "save":
        raise WorkflowError(400, "Unknown market data action")
    value = {
        "filename": Path(_text(data, "filename", 255)).name,
        "payload": _market_payload(_text(data, "content")),
    }
    with store._transaction() as db:
        _put_state(db, portfolio.id, "market", value)
    return _market_view(store, portfolio)


def _performance(store, portfolio, data):
    fy = data.get("fy")
    if type(fy) is not int or not 1986 <= fy <= 2100:
        raise WorkflowError(400, "Choose a financial year")
    if not portfolio.inputs.trades:
        raise WorkflowError(409, "Add trades to this portfolio first")
    state = _get_state(store, portfolio.id, "market")[1]
    if data.get("demo") is True:
        market, source = synthetic_demo_market_data(), "Synthetic demo prices"
    elif state:
        market = InMemoryMarketData.from_dict(state["payload"])
        source = state["filename"]
    else:
        raise WorkflowError(409, "Upload a market price file before running performance")
    income = portfolio.inputs.income
    try:
        result = calculate_performance(
            load_trades_from_csv_text(portfolio.inputs.trades),
            start_date=date(fy - 1, 7, 1),
            end_date=date(fy, 6, 30),
            market_data=market,
            income_events=load_income_register_events(io.StringIO(income)) if income else None,
            benchmark=data.get("benchmark") or None,
        )
    except (MarketDataError, PerformanceError) as exc:
        raise WorkflowError(400, str(exc)) from exc
    return json.loads(json.dumps({**result, "source": source}, default=str))


# Dispatch


def _act(store, data):
    action = data.get("action")
    key = data.get("id")
    if not isinstance(action, str) or not isinstance(key, str):
        raise WorkflowError(400, "Choose a portfolio")
    portfolio = store.load(key)  # Unknown ids fail before anything is read or written.
    _ensure(store)
    area, _, verb = action.partition(".")
    if action in ("import.broker.preview", "import.broker.commit"):
        return _import_broker(store, portfolio, data, action.endswith("commit"))
    if action == "import.workbook.inspect":
        raw = _workbook(data)
        found = _read_workbook(lambda: sharesight.inspect_workbook(io.BytesIO(raw)))
        return {
            **found,
            "fields": {
                "trades": list(sharesight.TRADE_CANONICAL_COLUMNS),
                "income": list(sharesight.INCOME_CANONICAL_COLUMNS),
            },
        }
    if action in ("import.workbook.preview", "import.workbook.commit"):
        return _import_workbook(store, portfolio, data, action.endswith("commit"))
    if action == "import.history":
        return _history(store, portfolio)
    if action == "import.undo":
        return _undo_import(store, portfolio, data)
    if area == "review" and verb in ("list", "confirmed", "history", "stage", *divvy_review.ACTIONS):
        return _review(store, portfolio, verb, data)
    if area == "cash":
        return _cash(store, portfolio, verb, data)
    if area == "market":
        return _market(store, portfolio, verb, data)
    if action == "performance.run":
        return _performance(store, portfolio, data)
    raise WorkflowError(400, "Unknown action")


def handle(store, data):
    if store is None:
        raise WorkflowError(409, OFF)
    try:
        return _act(store, data)
    except KeyError as exc:
        raise WorkflowError(404, "That portfolio no longer exists") from exc
    except CsvImportError as exc:
        raise WorkflowError(400, exc.message, exc.errors) from exc
    except sqlite3.Error as exc:
        raise WorkflowError(
            500, "Could not write the portfolio database. Nothing was changed."
        ) from exc
    except (ValueError, ArithmeticError, TypeError) as exc:
        raise WorkflowError(400, str(exc)) from exc

