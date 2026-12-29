"""Synthetic Investment Activity workbooks, generated entirely in memory."""

from decimal import Decimal
from io import BytesIO
from zipfile import ZipFile

import pytest

from cgt import load_trades
from divvy_ui.stake import run


def workbook(fx="0.625", fee="3", duplicate_fee="2.00", fee_header="Fees"):
    data = BytesIO()
    namespace = "http://schemas.openxmlformats.org/spreadsheetml/2006/main"
    rel = "http://schemas.openxmlformats.org/officeDocument/2006/relationships"
    sheets = {
        "Stake AUS": [
            ["Investment Activity"],
            ["Trade Date", "Symbol", "Side", "Quantity", "Unit Price", "Brokerage"],
            [45658, "SYNA", "BUY", 10, 15, 2],
            [45658, "SYNA", "BUY", "10.00", "15.0", duplicate_fee],
            ["01/08/2025", "SYNA", "SELL", 5, 18, 0],
        ],
        "Wall St": [
            ["Date", "Ticker", "Type", "Shares", "Price (USD)", fee_header, "FX Rate"],
            ["2025-02-01", "SYNB", "Buy", "0.125", 40, fee, fx],
        ],
    }
    with ZipFile(data, "w") as archive:
        tabs = links = ""
        for i, (name, rows) in enumerate(sheets.items(), 1):
            tabs += f'<sheet name="{name}" sheetId="{i}" r:id="r{i}"/>'
            links += f'<Relationship Id="r{i}" Type="{rel}/worksheet" Target="/xl/worksheets/sheet{i}.xml"/>'
            xml = ""
            for n, row in enumerate(rows, 1):
                xml += f'<row r="{n}">'
                for col, value in zip("ABCDEFG", row):
                    if value == "":
                        continue
                    cell = f'<c r="{col}{n}"'
                    if isinstance(value, int):
                        xml += f"{cell}><v>{value}</v></c>"
                    else:
                        xml += f'{cell} t="inlineStr"><is><t>{value}</t></is></c>'
                xml += "</row>"
            archive.writestr(
                f"xl/worksheets/sheet{i}.xml",
                f'<worksheet xmlns="{namespace}"><sheetData>{xml}</sheetData></worksheet>',
            )
        archive.writestr(
            "xl/workbook.xml",
            f'<workbook xmlns="{namespace}" xmlns:r="{rel}"><sheets>{tabs}</sheets></workbook>',
        )
        archive.writestr(
            "xl/_rels/workbook.xml.rels",
            f'<Relationships xmlns="http://schemas.openxmlformats.org/package/2006/relationships">{links}</Relationships>',
        )
    return data


def test_workflow(tmp_path, capsys):
    path = tmp_path / "trades.csv"
    run("preview", path, workbook())
    assert not list(tmp_path.iterdir())
    output = capsys.readouterr().out
    assert "duplicate skipped" in output
    assert "fees 3 USD FX 0.625" in output
    run("commit", path, workbook())
    au, us, sale = load_trades(str(path))
    assert (au["market"], str(au["date"]), au["fx"]) == ("ASX", "2025-01-01", None)
    assert (us["currency"], us["qty"], us["fx"], us["brokerage"]) == (
        "USD",
        Decimal(".125"),
        Decimal(".625"),
        3,
    )
    assert sale["qty"] == -5 and sale["brokerage"] == 0
    original = path.read_bytes()
    run("commit", path, workbook())
    assert path.read_bytes() == original
    run("undo", path)
    assert not path.exists()


def test_preserve_existing_and_guard_undo(tmp_path):
    path = tmp_path / "trades.csv"
    run("commit", path, workbook())
    original = b"\n".join(path.read_bytes().splitlines()[:2])
    path.write_bytes(original)
    run("commit", path, workbook())
    assert len(load_trades(str(path))) == 3
    committed = path.read_bytes()
    path.write_bytes(committed + b"\n")
    with pytest.raises(ValueError, match="changed"):
        run("undo", path)
    path.write_bytes(committed)
    run("undo", path)
    assert path.read_bytes() == original


@pytest.mark.parametrize(
    ("fields", "error"),
    [
        ({"fx": ""}, "fx_rate"),
        ({"fx": "0"}, "positive"),
        ({"fee": ""}, "missing"),
        ({"duplicate_fee": "4"}, "conflicting"),
    ],
)
def test_block_entire_batch(tmp_path, fields, error):
    path = tmp_path / "trades.csv"
    with pytest.raises(ValueError, match=error):
        run("commit", path, workbook(**fields))
    assert not list(tmp_path.iterdir())


def test_fee_currency_from_header(tmp_path):
    path = tmp_path / "trades.csv"
    run("commit", path, workbook(fee_header="Fees (AUD)"))
    assert load_trades(str(path))[1]["brokerage_currency"] == "AUD"
