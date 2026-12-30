"""Local realised and hypothetical CGT reports in AUD."""

import argparse
import csv
from datetime import date
from pathlib import Path
from xml.sax.saxutils import escape

from reportlab.lib import colors
from reportlab.lib.pagesizes import A4, landscape
from reportlab.lib.styles import ParagraphStyle
from reportlab.platypus import Paragraph, SimpleDocTemplate, Spacer, Table

import cgt
from divvy_ui.historical_cost import _safe_text

FIELDS = (
    "Market",
    "Code",
    "Parcel",
    "Acquired",
    "Sold",
    "Method",
    "Units",
    "Price AUD",
    "Cost AUD",
    "Proceeds AUD",
    "Gain AUD",
    "Long term",
)
TOTALS = {
    "total_gains": "18H gross gains",
    "losses": "Losses",
    "losses_applied": "Losses applied",
    "discount_amount": "Discount",
    "net": "18A net gain",
    "carried_forward": "Losses carried forward",
}


def simulate(holdings, quotes, day, mode):
    remaining = {key: parcels for key, parcels in holdings.items() if parcels}
    disposals = []
    for quote in quotes:
        key = quote["market"], quote["code"]
        parcels = remaining.pop(key, None)
        if not parcels:
            raise ValueError(f"Unknown or duplicate holding {key}")
        method = quote.get("method") or "fifo"
        if method not in cgt.COMPARE_METHODS:
            raise ValueError(f"Unsupported method {method}")
        price = cgt.D(quote["price_aud"])
        if not quote["price_aud"] or not price.is_finite() or price < 0:
            raise ValueError(f"Invalid price for {key}")
        held = cgt.dsum(p[1] for p in parcels)
        if mode == "sell-all" and quote.get("qty"):
            raise ValueError("Omit qty for sell-all")
        qty = held if mode == "sell-all" else cgt.D(quote.get("qty"))
        if not qty.is_finite() or not 0 < qty <= held:
            raise ValueError(f"Invalid quantity for {key}")
        order = cgt._ordered_parcel_indices(
            parcels, method, day, price, cgt.DEFAULT_DISCOUNT
        )
        for index in order:
            acquired, units, base, parcel_id = parcels[index]
            take = min(qty, units)
            cost = base if take == units else base * take / units
            proceeds = take * price
            disposals.append(
                {
                    "market": key[0],
                    "code": key[1],
                    "parcel_id": parcel_id,
                    "purchase_date": acquired,
                    "sale_date": day,
                    "qty": take,
                    "cost_base": cost,
                    "proceeds": proceeds,
                    "gain": proceeds - cost,
                    "long_term": cgt.held_long_term(acquired, day),
                    "method": method,
                    "price": price,
                }
            )
            qty -= take
            if not qty:
                break
    if mode == "sell-all" and remaining:
        raise ValueError(f"Missing prices for {list(remaining)}")
    if mode == "sell-selected" and not disposals:
        raise ValueError("Select at least one holding")
    return disposals


def amount(value):
    return format(cgt.money_round(value), ".2f")


def rows(summary, method):
    for d in summary["disposals"]:
        yield [
            d["market"],
            d["code"],
            str(d["parcel_id"]),
            str(d["purchase_date"]),
            str(d["sale_date"]),
            d.get("method", method),
            format(d["qty"], "f"),
            format(d["price"], "f") if "price" in d else "",
            amount(d["cost_base"]),
            amount(d["proceeds"]),
            amount(d["gain"]),
            "Yes" if d["long_term"] else "No",
        ]


def write_csv(path, title, summary, detail):
    with path.open("w", newline="", encoding="utf-8") as stream:
        writer = csv.writer(stream)
        writer.writerow(["Report", *FIELDS, "Measure", "AUD"])
        for market, code, *values in detail:
            writer.writerow(
                [title, _safe_text(market), _safe_text(code), *values, "", ""]
            )
        for field, label in TOTALS.items():
            writer.writerow(
                [title, *([""] * len(FIELDS)), label, amount(summary[field])]
            )


def write_pdf(path, title, summary, detail):
    doc = SimpleDocTemplate(
        str(path),
        pagesize=landscape(A4),
        title=title,
        leftMargin=30,
        rightMargin=30,
        topMargin=34,
        bottomMargin=34,
    )
    navy = colors.HexColor("#163451")
    teal = colors.HexColor("#007568")
    heading = ParagraphStyle(
        "heading", fontName="Helvetica-Bold", fontSize=21, leading=28, textColor=navy
    )
    small = ParagraphStyle("cell", fontSize=8, leading=10, textColor=navy)
    totals = Table(
        [list(TOTALS.values()), [amount(summary[k]) for k in TOTALS]],
        colWidths=[127] * 6,
        style=[
            ("BACKGROUND", (0, 0), (-1, -1), colors.HexColor("#e7f5f3")),
            ("TEXTCOLOR", (0, 0), (-1, -1), teal),
            ("FONTSIZE", (0, 0), (-1, 0), 9),
            ("FONTNAME", (0, 1), (-1, 1), "Helvetica-Bold"),
            ("FONTSIZE", (0, 1), (-1, 1), 14),
            ("BOTTOMPADDING", (0, 1), (-1, 1), 10),
        ],
    )
    data = [list(FIELDS)]
    for row in detail:
        data.append(
            [
                Paragraph(
                    escape(value),
                    ParagraphStyle(
                        "value", parent=small, alignment=2 if 6 <= i <= 10 else 0
                    ),
                )
                for i, value in enumerate(row)
            ]
        )
    widths = [50, 57, 38, 60, 60, 72, 58, 68, 76, 80, 80, 63]
    if title.startswith("Realised"):
        for cells in data:
            del cells[FIELDS.index("Price AUD")]
        widths = [60, 72, 45, 65, 65, 75, 70, 80, 85, 85, 60]
    table = Table(
        data,
        repeatRows=1,
        colWidths=widths,
        style=[
            ("BACKGROUND", (0, 0), (-1, 0), navy),
            ("TEXTCOLOR", (0, 0), (-1, 0), colors.white),
            ("FONTSIZE", (0, 0), (-1, 0), 8),
            ("ALIGN", (6, 0), (-2, 0), "RIGHT"),
            (
                "ROWBACKGROUNDS",
                (0, 1),
                (-1, -1),
                [colors.white, colors.HexColor("#f0f5fa")],
            ),
            ("VALIGN", (0, 0), (-1, -1), "MIDDLE"),
            ("TOPPADDING", (0, 0), (-1, -1), 7),
            ("BOTTOMPADDING", (0, 0), (-1, -1), 7),
        ],
    )
    note = "AUD   /   50% discount   /   No prior losses"
    if title.startswith("Unrealised"):
        note += "   /   Hypothetical sales only, supplied prices and zero brokerage"
    doc.build(
        [
            Paragraph(title, heading),
            Paragraph(note, small),
            Spacer(1, 19),
            totals,
            Spacer(1, 22),
            table,
        ]
    )


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("trades", type=Path)
    parser.add_argument("output", type=Path, help="Destination .csv or .pdf")
    parser.add_argument(
        "--method",
        choices=cgt.COMPARE_METHODS,
        default="fifo",
        help="Historical replay method",
    )
    group = parser.add_mutually_exclusive_group(required=True)
    group.add_argument("--fy", type=int)
    group.add_argument("--as-of", type=date.fromisoformat)
    parser.add_argument("--mode", choices=("sell-all", "sell-selected"))
    parser.add_argument("--prices", type=Path)
    args = parser.parse_args(argv)
    if (
        args.as_of
        and not (args.mode and args.prices)
        or args.fy is not None
        and (args.mode or args.prices)
    ):
        parser.error("Use --mode and --prices together with --as-of only")
    writer = {".csv": write_csv, ".pdf": write_pdf}.get(args.output.suffix.lower())
    if not writer or args.output.exists():
        parser.error("Choose a new .csv or .pdf output path")
    try:
        day = args.as_of or date(args.fy, 6, 30)
        trades = cgt.load_trades(str(args.trades))
        sales, holdings, warnings = cgt.run(
            [t for t in trades if t["date"] <= day], method=args.method
        )
        if warnings:
            parser.error("; ".join(warnings))
        title = f"Realised CGT / FY{args.fy}"
        if args.as_of:
            with args.prices.open(newline="", encoding="utf-8-sig") as stream:
                sales = simulate(holdings, csv.DictReader(stream), day, args.mode)
            title = f"Unrealised CGT / {args.mode} / {day} / historical {args.method}"
        summary = cgt.fy_summary(sales, day.year + int(day.month >= 7))
        writer(args.output, title, summary, rows(summary, args.method))
    except (ValueError, KeyError, OSError, cgt.AmountError) as exc:
        parser.error(str(exc))


if __name__ == "__main__":
    main()
