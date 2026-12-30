"""Standalone portfolio review journal. See docs/review.md for the wire format."""

import argparse
import json
import sqlite3
import sys
from contextlib import closing
from decimal import Decimal, InvalidOperation
from pathlib import Path

KINDS = ("duplicate", "missing_fx", "unmatched_cash", "income", "adjustment")
ACTIONS = ("confirm", "correct", "dismiss", "undo")
DEFAULT_DB = Path("local-data/review.sqlite3")


def _text(value):
    return isinstance(value, str) and bool(value.strip())


def _validate(data):
    if (
        not isinstance(data, dict)
        or not data
        or not all(_text(k) and _text(v) for k, v in data.items())
    ):
        raise ValueError("data must contain non-empty string fields")


def _decision(history, action, data):
    current = history[-1]
    if action == "undo":
        parent = current["parent"]
        if parent is None:
            raise ValueError("nothing to undo")
        return history[parent].copy()
    if current["status"] != "pending":
        raise ValueError("undo the decision first")
    item = dict(current, parent=current["revision"])
    if action == "correct":
        _validate(data)
        item["data"] = current["data"] | data
    elif action == "dismiss":
        item["status"] = "dismissed"
    else:
        if item["kind"] == "missing_fx" or "fx" in item["data"]:
            try:
                rate = Decimal(item["data"].get("fx", ""))
            except InvalidOperation:
                rate = None
            if rate is None or not rate.is_finite() or rate <= 0:
                raise ValueError("positive finite fx required")
        item["status"] = "confirmed"
    return item


def review(
    portfolio,
    action,
    *,
    db=DEFAULT_DB,
    source=None,
    kind=None,
    data=None,
    revision=None,
):
    """Return one snapshot or a list. Source is a stable import and row reference."""
    if not _text(portfolio):
        raise ValueError("portfolio required")
    if action not in ("list", "confirmed", "history", "stage", *ACTIONS):
        raise ValueError("unknown action")
    if action not in ("list", "confirmed") and not _text(source):
        raise ValueError("source required")
    if action == "stage":
        if kind not in KINDS:
            raise ValueError("unknown kind")
        _validate(data)
    if action in ACTIONS and (type(revision) is not int or revision < 0):
        raise ValueError("non-negative revision required")
    Path(db).parent.mkdir(parents=True, exist_ok=True)
    with closing(sqlite3.connect(db)) as conn, conn:
        conn.execute("""CREATE TABLE IF NOT EXISTS review_events (
            portfolio TEXT, source TEXT, revision INTEGER, snapshot TEXT,
            PRIMARY KEY(portfolio, source, revision))""")
        if action in ("list", "confirmed"):
            rows = conn.execute(
                """SELECT snapshot FROM (SELECT source, snapshot,
                row_number() OVER (PARTITION BY source ORDER BY revision DESC) AS rank
                FROM review_events WHERE portfolio=?) WHERE rank=1
                ORDER BY source""",
                (portfolio,),
            )
            items = [json.loads(row[0]) for row in rows]
            return [i for i in items if action == "list" or i["status"] == "confirmed"]

        conn.execute("BEGIN IMMEDIATE")
        rows = conn.execute(
            """SELECT snapshot FROM review_events
            WHERE portfolio=? AND source=? ORDER BY revision""",
            (portfolio, source),
        )
        history = [json.loads(row[0]) for row in rows]
        if action == "stage":
            if history:
                if history[0]["kind"] != kind or history[0]["data"] != data:
                    raise ValueError("source conflicts with original import")
                return history[-1]
            item = {
                "portfolio": portfolio,
                "source": source,
                "kind": kind,
                "data": data,
                "status": "pending",
                "parent": None,
            }
        elif not history:
            raise ValueError("unknown source")
        elif action == "history":
            return history
        else:
            last = history[-1]
            if revision != last["revision"]:
                if (
                    revision + 1 == last["revision"]
                    and last["action"] == action
                    and last.get("patch") == data
                ):
                    return last
                raise ValueError("stale revision")
            item = _decision(history, action, data)
        item.pop("patch", None)
        if action == "correct":
            item["patch"] = data
        item.update(action=action, revision=len(history))
        conn.execute(
            "INSERT INTO review_events VALUES (?,?,?,?)",
            (portfolio, source, len(history), json.dumps(item)),
        )
        return item


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--portfolio", required=True)
    parser.add_argument("--db", type=Path, default=DEFAULT_DB)
    commands = parser.add_subparsers(dest="action", required=True)
    for action in ("list", "confirmed", "history", "stage", *ACTIONS):
        cmd = commands.add_parser(action)
        if action in ("list", "confirmed"):
            continue
        cmd.add_argument("source")
        if action == "stage":
            cmd.add_argument("kind", choices=KINDS)
        if action in ACTIONS:
            cmd.add_argument("revision", type=int)
        if action in ("stage", "correct"):
            cmd.description = "Read a JSON object from stdin."
    args = vars(parser.parse_args())
    try:
        if args["action"] in ("stage", "correct"):
            args["data"] = json.load(sys.stdin)
        print(json.dumps(review(**args)))
    except (ValueError, OSError, sqlite3.Error) as exc:
        print(json.dumps({"error": str(exc)}), file=sys.stderr)
        return 2


if __name__ == "__main__":
    sys.exit(main())
