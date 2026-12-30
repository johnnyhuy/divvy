const state = {
  csvText: "",
  detailsText: "",
  detailsAreDemo: false,
  report: null,
  sourceKind: "",
};

const els = {
  file: document.getElementById("csv-file"),
  detailsFile: document.getElementById("details-file"),
  loadDemo: document.getElementById("load-demo"),
  clearData: document.getElementById("clear-data"),
  recalc: document.getElementById("recalculate"),
  fy: document.getElementById("fy"),
  priorLosses: document.getElementById("prior-losses"),
  discount: document.getElementById("discount"),
  source: document.getElementById("source-label"),
  status: document.getElementById("status"),
};

function showStatus(kind, message, errors) {
  els.status.hidden = false;
  els.status.className = "status " + kind;
  els.status.replaceChildren();
  const p = document.createElement("p");
  p.textContent = message;
  els.status.appendChild(p);
  if (errors && errors.length) {
    const list = document.createElement("ul");
    errors.forEach((err) => {
      const item = document.createElement("li");
      const line = err.line ? "Line " + err.line + ": " : "";
      const field = err.field ? err.field + " — " : "";
      item.textContent = line + field + err.message;
      list.appendChild(item);
    });
    els.status.appendChild(list);
  }
}

function clearStatus() {
  els.status.hidden = true;
  els.status.replaceChildren();
}

function setView(name) {
  document.querySelectorAll(".tab").forEach((tab) => {
    tab.classList.toggle("active", tab.dataset.view === name);
  });
  document.querySelectorAll(".view").forEach((view) => {
    view.hidden = view.id !== "view-" + name;
  });
}

function cell(text, numeric) {
  const td = document.createElement("td");
  td.textContent = text;
  if (numeric) td.className = "num";
  return td;
}

function fillHoldings(report) {
  const empty = document.getElementById("holdings-empty");
  const body = document.getElementById("holdings-body");
  const rows = document.getElementById("holdings-rows");
  rows.replaceChildren();
  if (!report) {
    empty.hidden = false;
    empty.textContent = "Import a CSV or load the synthetic demo to see open parcels.";
    body.hidden = true;
    return;
  }
  if (report.empty.no_trades) {
    empty.hidden = false;
    empty.textContent = "This CSV has a header but no trade rows, so there are no holdings.";
    body.hidden = true;
    return;
  }
  if (report.empty.no_holdings) {
    empty.hidden = false;
    empty.textContent = "No open parcels remain after replaying these trades.";
    body.hidden = true;
    return;
  }
  empty.hidden = true;
  body.hidden = false;
  report.holdings.forEach((holding) => {
    const tr = document.createElement("tr");
    tr.append(
      cell(holding.code),
      cell(holding.market),
      cell(holding.name),
      cell(holding.qty, true),
      cell(holding.cost_base_display, true),
      cell(String(holding.parcel_count), true)
    );
    rows.appendChild(tr);
  });
}

function addFigure(list, label, value) {
  const wrap = document.createElement("div");
  const dt = document.createElement("dt");
  const dd = document.createElement("dd");
  dt.textContent = label;
  dd.textContent = value;
  wrap.append(dt, dd);
  list.appendChild(wrap);
}

function fillCgt(report) {
  const empty = document.getElementById("cgt-empty");
  const body = document.getElementById("cgt-body");
  const figures = document.getElementById("cgt-figures");
  const byHoldingRows = document.getElementById("cgt-by-holding-rows");
  const disposalRows = document.getElementById("cgt-disposal-rows");
  const byHoldingEmpty = document.getElementById("cgt-by-holding-empty");
  const byHoldingTable = document.getElementById("cgt-by-holding-table");
  const disposalsTable = document.getElementById("cgt-disposals-table");
  figures.replaceChildren();
  byHoldingRows.replaceChildren();
  disposalRows.replaceChildren();

  if (!report) {
    empty.hidden = false;
    empty.textContent = "No capital gains figures yet. Import trades to calculate a financial year.";
    body.hidden = true;
    return;
  }
  empty.hidden = true;
  body.hidden = false;
  const eofy = report.eofy;
  document.getElementById("cgt-period").textContent =
    "FY" + eofy.fy + " (" + eofy.period_start + " to " + eofy.period_end + "), FIFO.";
  addFigure(figures, "Short-term gains", eofy.short_display);
  addFigure(figures, "Long-term gains", eofy.long_display);
  addFigure(figures, "Total gains (18H)", eofy.label_18h_display);
  addFigure(figures, "Current-year losses", eofy.losses_display);
  addFigure(figures, "CGT discount", eofy.discount_amount_display);
  addFigure(figures, "Net capital gain (18A)", eofy.label_18a_display);
  addFigure(figures, "Losses carried forward (18V)", eofy.label_18v_display);

  if (eofy.disposal_count === 0) {
    byHoldingEmpty.hidden = false;
    byHoldingTable.hidden = true;
    disposalsTable.hidden = true;
    return;
  }
  byHoldingEmpty.hidden = true;
  byHoldingTable.hidden = false;
  disposalsTable.hidden = false;
  eofy.by_holding.forEach((row) => {
    const tr = document.createElement("tr");
    tr.append(
      cell(row.code + "." + row.market),
      cell(row.short_display, true),
      cell(row.long_display, true),
      cell(row.losses_display, true)
    );
    byHoldingRows.appendChild(tr);
  });
  eofy.disposals.forEach((row) => {
    const tr = document.createElement("tr");
    tr.append(
      cell(row.code + "." + row.market),
      cell(row.purchase_date),
      cell(row.sale_date),
      cell(row.qty, true),
      cell(row.cost_base_display, true),
      cell(row.proceeds_display, true),
      cell(row.gain_display, true),
      cell(row.long_term ? "Long" : "Short")
    );
    disposalRows.appendChild(tr);
  });
}

function fillEofy(report) {
  const empty = document.getElementById("eofy-empty");
  const body = document.getElementById("eofy-body");
  if (!report) {
    empty.hidden = false;
    empty.textContent = "Load trades to see 18A, 18H and 18V for the selected year.";
    body.hidden = true;
    return;
  }
  empty.hidden = true;
  body.hidden = false;
  const eofy = report.eofy;
  document.getElementById("eofy-period").textContent =
    "FY" + eofy.fy + " (" + eofy.period_start + " to " + eofy.period_end + ").";
  document.getElementById("label-18h").textContent = eofy.label_18h_display;
  document.getElementById("label-18a").textContent = eofy.label_18a_display;
  document.getElementById("label-18v").textContent = eofy.label_18v_display;
}

function fillHistorical(report) {
  const empty = document.getElementById("historical-empty");
  const body = document.getElementById("historical-body");
  const rows = document.getElementById("historical-rows");
  const figures = document.getElementById("historical-figures");
  rows.replaceChildren();
  figures.replaceChildren();
  const historical = report && report.historical_cost;
  if (!historical || historical.warnings.length || !historical.rows.length) {
    empty.hidden = false;
    body.hidden = true;
    empty.textContent = !historical
      ? "Load trades and select a financial year."
      : historical.warnings.length
        ? "Resolve engine warnings before exporting historical cost: " + historical.warnings.join("; ")
        : "No holdings or movements in this financial year.";
    return;
  }
  empty.hidden = true;
  body.hidden = false;
  document.getElementById("historical-period").textContent =
    "Opening " + historical.opening_as_of + " · Closing " + historical.closing_as_of;
  const t = historical.totals;
  addFigure(figures, "Opening cost", t.opening_cost_aud_display);
  addFigure(figures, "Net additions and adjustments", t.net_additions_and_adjustments_aud_display);
  addFigure(figures, "Disposed cost", t.disposed_cost_aud_display);
  addFigure(figures, "Closing cost", t.closing_cost_aud_display);
  historical.rows.forEach((row) => {
    const tr = document.createElement("tr");
    tr.append(
      cell(row.code + "." + row.market),
      cell(row.opening_qty, true),
      cell(row.opening_cost_aud_display, true),
      cell(row.net_additions_and_adjustments_aud_display, true),
      cell(row.disposed_cost_aud_display, true),
      cell(row.closing_qty, true),
      cell(row.closing_cost_aud_display, true)
    );
    rows.appendChild(tr);
  });
}

function fillRows(id, rows) {
  const body = document.querySelector("#" + id + " tbody");
  body.replaceChildren();
  rows.forEach((values) => {
    const tr = document.createElement("tr");
    values.forEach(([text, numeric]) => {
      tr.appendChild(cell(text === null ? "—" : text, numeric));
    });
    body.appendChild(tr);
  });
}

function fillAllocation(portfolio) {
  const rows = portfolio.allocation[document.getElementById("allocation-dimension").value];
  fillRows("allocation-table", rows.map((row) => [
    [row.name],
    [row.cost_base_display, true],
    [row.cost_percent, true],
    [row.market_value_display, true],
    [row.value_percent, true],
  ]));
}

function fillContribution(portfolio) {
  const rows = portfolio.contribution[document.getElementById("contribution-dimension").value];
  fillRows("contribution-table", rows.map((row) => [
    [row.name],
    [row.realised_display, true],
    [row.realised_share, true],
    [row.unrealised_display, true],
    [row.unrealised_share, true],
  ]));
}

function fillPortfolio(report) {
  const empty = document.getElementById("portfolio-empty");
  const body = document.getElementById("portfolio-body");
  const figures = document.getElementById("portfolio-figures");
  figures.replaceChildren();
  const portfolio = report && report.portfolio;
  if (!portfolio || portfolio.warnings.length || report.empty.no_trades) {
    empty.hidden = false;
    body.hidden = true;
    empty.textContent = portfolio && portfolio.warnings.length
      ? "Resolve engine warnings before viewing the portfolio: " + portfolio.warnings.join("; ")
      : "Load trades to see allocation, contribution and sold holdings.";
    return;
  }
  empty.hidden = true;
  body.hidden = false;

  const notes = [];
  if (portfolio.missing_prices.length) {
    notes.push("No price for " + portfolio.missing_prices.join(", ") +
      ". Market value totals and value percentages are left blank.");
  }
  if (portfolio.unmatched_details.length) {
    notes.push("Holding details without trades: " + portfolio.unmatched_details.join(", ") + ".");
  }
  document.getElementById("portfolio-notes").textContent = notes.join(" ");

  const totals = portfolio.cost_vs_value.totals;
  addFigure(figures, "Cost base", totals.cost_base_display);
  addFigure(figures, "Market value", totals.market_value_display || "—");
  addFigure(figures, "Unrealised", totals.unrealised_display || "—");
  addFigure(figures, "Unrealised %", totals.unrealised_percent || "—");
  fillRows("value-table", portfolio.cost_vs_value.rows.map((row) => [
    [row.name],
    [row.qty, true],
    [row.price_aud, true],
    [row.cost_base_display, true],
    [row.market_value_display, true],
    [row.unrealised_display, true],
    [row.unrealised_percent, true],
  ]));
  fillAllocation(portfolio);
  fillContribution(portfolio);

  const sold = portfolio.sold.rows;
  document.getElementById("sold-empty").hidden = sold.length > 0;
  document.getElementById("sold-table").hidden = sold.length === 0;
  fillRows("sold-table", sold.map((row) => [
    [row.name],
    [row.status],
    [row.qty_sold, true],
    [row.qty_remaining, true],
    [row.cost_base_display, true],
    [row.proceeds_display, true],
    [row.gain_display, true],
  ]));
}

document.getElementById("allocation-dimension").addEventListener("change", () => {
  fillAllocation(state.report.portfolio);
});
document.getElementById("contribution-dimension").addEventListener("change", () => {
  fillContribution(state.report.portfolio);
});

document.getElementById("historical-download").addEventListener("click", () => {
  const report = state.report && state.report.historical_cost;
  if (!report || !report.csv || !report.rows.length || report.warnings.length) return;
  const href = URL.createObjectURL(new Blob([report.csv], { type: "text/csv;charset=utf-8" }));
  const link = document.createElement("a");
  link.href = href;
  link.download = "divvy-historical-cost-FY" + state.report.fy + ".csv";
  document.body.appendChild(link);
  link.click();
  link.remove();
  setTimeout(() => URL.revokeObjectURL(href), 1000);
});

function render(report) {
  state.report = report;
  fillHoldings(report);
  fillCgt(report);
  fillEofy(report);
  fillHistorical(report);
  fillPortfolio(report);
}

async function postReport(csvText) {
  const response = await fetch("/api/report", {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify({
      csv: csvText,
      fy: els.fy.value,
      prior_losses: els.priorLosses.value,
      discount: els.discount.value,
      details_csv: state.detailsText || undefined,
    }),
  });
  const payload = await response.json();
  if (!response.ok) {
    const error = new Error(payload.error || "Import failed");
    error.errors = payload.errors || [];
    throw error;
  }
  return payload;
}

async function calculateCurrent() {
  if (!state.csvText) {
    showStatus("warn", "Choose a CSV or load the synthetic demo first.");
    return;
  }
  try {
    const report = await postReport(state.csvText);
    render(report);
    const bits = [report.trade_count + " trades loaded"];
    if (state.sourceKind === "demo") {
      bits.push("SYNTHETIC DEMO DATA — not real trades");
    } else if (report.source && report.source.label) {
      bits.push(report.source.label);
    }
    els.source.textContent = bits.join(" · ");
    if (report.warnings && report.warnings.length) {
      showStatus("warn", "The calculator reported warnings.", report.warnings.map((message) => ({
        line: 0,
        field: "engine",
        message: message,
      })));
    } else if (report.empty.no_trades) {
      showStatus("warn", "The CSV is valid but contains no trade rows.");
    } else {
      showStatus("ok", "Calculated locally with the existing CGT engine.");
    }
    return true;
  } catch (err) {
    render(null);
    showStatus("error", err.message, err.errors);
    return false;
  }
}

els.file.addEventListener("change", async () => {
  const file = els.file.files && els.file.files[0];
  if (!file) return;
  // Demo prices must never be applied to the user's own trades.
  if (state.detailsAreDemo) state.detailsText = "";
  state.detailsAreDemo = false;
  state.csvText = await file.text();
  state.sourceKind = "file";
  els.source.textContent = "Local file: " + file.name;
  await calculateCurrent();
});

els.detailsFile.addEventListener("change", async () => {
  const file = els.detailsFile.files && els.detailsFile.files[0];
  if (!file) return;
  state.detailsText = await file.text();
  state.detailsAreDemo = false;
  // Allow the same file to be chosen again after it is corrected.
  els.detailsFile.value = "";
  if (!state.csvText) {
    showStatus("warn", "Holding details ready. Now choose a trades CSV.");
    return;
  }
  if (!(await calculateCurrent())) state.detailsText = "";
});

els.loadDemo.addEventListener("click", async () => {
  try {
    const response = await fetch("/api/demo.csv");
    if (!response.ok) throw new Error("Could not read the synthetic demo CSV");
    const details = await fetch("/api/demo-details.csv");
    if (!details.ok) throw new Error("Could not read the synthetic demo details");
    state.csvText = await response.text();
    state.detailsText = await details.text();
    state.detailsAreDemo = true;
    state.sourceKind = "demo";
    els.source.textContent = "SYNTHETIC DEMO DATA — not real trades";
    await calculateCurrent();
  } catch (err) {
    showStatus("error", err.message);
  }
});

els.clearData.addEventListener("click", () => {
  state.csvText = "";
  state.detailsText = "";
  state.detailsAreDemo = false;
  state.sourceKind = "";
  els.file.value = "";
  els.detailsFile.value = "";
  els.source.textContent = "No trades loaded.";
  clearStatus();
  render(null);
});

els.recalc.addEventListener("click", () => {
  calculateCurrent();
});

document.querySelectorAll(".tab").forEach((tab) => {
  tab.addEventListener("click", () => setView(tab.dataset.view));
});

render(null);
