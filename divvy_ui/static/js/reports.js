import { renderAnalysis } from "./analysis.js";
// Trade import and the financial views. Figures come from the server's CGT engine;
// trades stay in memory and are never written to browser storage.
import { $, h } from "./dom.js";
import { toast } from "./layers.js";

const state = {
  csvText: "",
  report: null,
  sourceKind: "",
  sourceName: "",
  portfolio: null,
};

const els = {
  analysis: $("#analysis-input"),
  details: $("#holding-details"),
  file: document.getElementById("csv-file"),
  loadDemo: document.getElementById("load-demo"),
  clearData: document.getElementById("clear-data"),
  recalc: document.getElementById("recalculate"),
  fy: document.getElementById("fy"),
  priorLosses: document.getElementById("prior-losses"),
  discount: document.getElementById("discount"),
  source: document.getElementById("source-label"),
  status: document.getElementById("status"),
};

const PREFIX = { error: "Error: ", warn: "Check: " };

function showStatus(kind, message, errors) {
  els.status.hidden = false;
  els.status.className = "status " + kind;
  els.status.replaceChildren();
  const p = document.createElement("p");
  p.textContent = (PREFIX[kind] || "") + message;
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

function labelCells() {
  document.querySelectorAll("#report-area table.stack").forEach((table) => {
    const names = [...table.tHead.rows[0].cells].map((th) => th.textContent.trim());
    [...table.tBodies[0].rows]
      .filter((row) => !row.classList.contains("parcels"))
      .forEach((row) => [...row.cells].forEach((td, i) => (td.dataset.label = names[i])));
  });
}

/** Portfolio, period and currency shared by every financial screen. */
export function reportContext() {
  const fy = state.report ? state.report.fy : Number(els.fy.value) || 2026;
  const names = { demo: "Synthetic demo", file: state.sourceName };
  const unsaved = state.portfolio && state.csvText !== state.portfolio.trades;
  const portfolio = state.portfolio
    ? state.portfolio.owner + (unsaved ? ` (unsaved ${state.sourceKind === "demo" ? "synthetic demo" : "changes"})` : "")
    : state.report
      ? names[state.sourceKind] || "Imported trades"
      : "No trades loaded";
  return [
    ["Portfolio", portfolio],
    ["Period", `FY${fy}, 1 Jul ${fy - 1} to 30 Jun ${fy}`],
    ["Currency", "AUD"],
  ];
}

export function setView(name) {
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
  const figures = document.getElementById("holdings-figures");
  figures.replaceChildren();
  addFigure(figures, "Total cost base (AUD)", report.holdings_cost_total_display);
  addFigure(figures, "Open holdings", String(report.holding_count));
  addFigure(figures, "Open parcels", String(report.parcel_total));
  report.holdings.forEach((holding, index) => {
    const id = `parcels-${index}`;
    const detail = h(
      "tr",
      { class: "parcels", id, hidden: true },
      h(
        "td",
        { colspan: "6" },
        h(
          "ul",
          { "aria-label": `Parcels for ${holding.code}` },
          ...holding.parcels.map((p) =>
            h("li", {}, h("span", {}, `Acquired ${p.acquired}`), h("span", {}, `Quantity ${p.qty}`), h("span", { class: "num" }, `Cost base ${p.cost_base_display}`)),
          ),
        ),
      ),
    );
    const toggle = h(
      "button",
      {
        type: "button",
        class: "drill",
        "aria-expanded": "false",
        "aria-controls": id,
        "aria-label": `${holding.code}, show parcels`,
        onclick: () => {
          detail.hidden = !detail.hidden;
          toggle.setAttribute("aria-expanded", String(!detail.hidden));
        },
      },
      holding.code,
    );
    rows.append(
      h(
        "tr",
        {},
        h("td", {}, toggle),
        cell(holding.market),
        cell(holding.name),
        cell(holding.qty, true),
        cell(holding.cost_base_display, true),
        cell(String(holding.parcel_count), true),
      ),
      detail,
    );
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

for (const control of document.querySelectorAll("[data-export]")) {
  control.onclick = async () => {
    const {fy, prior_losses, discount} = state.report;
    const format = control.dataset.export;
    try {
      if (!state.csvText) throw new Error("Reconnect to export the synthetic demo.");
      const response = await fetch("/api/export."+format, {
        method:"POST", headers:{"Content-Type":"application/json"},
        body:JSON.stringify({csv:state.csvText, fy, prior_losses, discount})
      });
      if (!response.ok) throw new Error((await response.json()).error);
      const url = URL.createObjectURL(await response.blob());
      h("a", {href:url, download:"divvy-FY"+fy+"."+format}).click();
      setTimeout(() => URL.revokeObjectURL(url), 30000);
    } catch (error) {
      showStatus("error", error.message);
    }
  };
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
    "Parcels are matched first in, first out.";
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

/** Income register totals belong to a saved portfolio, not to the loaded CSV. */
function fillIncome() {
  const box = document.getElementById("eofy-income");
  const totals = state.portfolio?.income_totals;
  box.hidden = !totals;
  if (!totals) return;
  const list = document.createElement("dl");
  list.className = "figures";
  [
    ["Franked", "franked"],
    ["Unfranked", "unfranked"],
    ["Franking credits", "franking_credit"],
    ["Foreign income", "foreign_income"],
    ["Other income", "other_income"],
    ["Taxable income", "taxable_income"],
  ].forEach(([label, key]) => addFigure(list, `${label} (AUD)`, totals[key]));
  const heading = h("h2", {}, `Saved income, FY${state.portfolio.fy}`);
  box.replaceChildren(heading, list);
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

const listeners = new Set();
export const onReport = (listener) => listeners.add(listener);

function render(report) {
  state.report = report;
  renderAnalysis(report);
  fillHoldings(report);
  fillCgt(report);
  fillEofy(report);
  fillHistorical(report);
  fillIncome();
  labelCells();
  listeners.forEach((listener) => listener(report));
}

async function postReport(csvText) {
  const demo = state.sourceKind === "demo";
  const details = els.details.files[0];
  if (!navigator.onLine && !details && demo && +els.fy.value === 2026 && +els.priorLosses.value === 0 && +els.discount.value === 0.5) {
    const response = await fetch("/api/demo");
    if (!response.ok) throw new Error("Demo unavailable");
    return response.json();
  }
  const response = await fetch("/api/report", {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify({
      csv: csvText,
      analysis: els.analysis.files.length ? JSON.parse(await els.analysis.files[0].text()) : undefined,
      demo_details: demo && !details,
      details_csv: details ? await details.text() : undefined,
      fy: els.fy.value,
      prior_losses: els.priorLosses.value,
      discount: els.discount.value,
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
  const controls = [els.recalc, els.loadDemo, els.clearData, els.file];
  controls.forEach((control) => (control.disabled = true));
  $("#retry").hidden = true;
  $("#report-area").setAttribute("aria-busy", "true");
  showStatus("busy", "Calculating…");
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
  } catch (err) {
    render(null);
    showStatus("error", err.message, err.errors);
    $("#retry").hidden = false;
  } finally {
    controls.forEach((control) => (control.disabled = false));
    $("#report-area").setAttribute("aria-busy", "false");
  }
}

els.analysis.addEventListener("change", calculateCurrent);
$("#reset-analysis").onclick = () => {
  els.analysis.value = "";
  if (state.csvText) calculateCurrent();
};

els.details.addEventListener("change", calculateCurrent);
$("#remove-details").onclick = () => {
  els.details.value = "";
  if (state.csvText) calculateCurrent();
};

els.file.addEventListener("change", async () => {
  const file = els.file.files && els.file.files[0];
  if (!file) return;
  els.analysis.value = "";
  els.details.value = "";
  state.csvText = await file.text();
  state.sourceKind = "file";
  els.source.textContent = "Local file: " + file.name;
  state.sourceName = file.name;
  await calculateCurrent();
});

els.loadDemo.addEventListener("click", async () => {
  try {
    if (!navigator.onLine) {
      if (state.portfolio) throw new Error("Return online before replacing saved inputs.");
      state.csvText = "";
      state.sourceKind = "demo";
      els.analysis.value = "";
      els.details.value = "";
      els.fy.value = "2026";
      els.priorLosses.value = "0";
      els.discount.value = "0.5";
      render(await postReport(""));
      els.source.textContent = "Synthetic demo";
      showStatus("ok", "Offline synthetic demo · FY2026");
      return;
    }
    const response = await fetch("/api/demo.csv");
    if (!response.ok) throw new Error("Could not read the synthetic demo CSV");
    els.analysis.value = "";
    els.details.value = "";
    state.csvText = await response.text();
    state.sourceKind = "demo";
    els.source.textContent = "SYNTHETIC DEMO DATA — not real trades";
    await calculateCurrent();
  } catch (err) {
    showStatus("error", err.message);
  }
});

$("#retry").addEventListener("click", calculateCurrent);

els.clearData.addEventListener("click", () => {
  if (state.csvText) {
    const before = { csvText: state.csvText, sourceKind: state.sourceKind, sourceName: state.sourceName };
    const label = els.source.textContent;
    toast("Trades cleared", {
      undo: () => {
        Object.assign(state, before);
        els.source.textContent = label;
        calculateCurrent();
      },
    });
  }
  $("#retry").hidden = true;
  state.csvText = "";
  state.sourceKind = "";
  els.file.value = "";
  els.analysis.value = "";
  els.details.value = "";
  els.source.textContent = "No trades loaded.";
  clearStatus();
  render(null);
});

els.recalc.addEventListener("click", () => {
  calculateCurrent();
});

/** The inputs a portfolio would store, and how many trades they hold. */
export const currentInputs = () => ({
  trades: state.csvText,
  fy: els.fy.value,
  prior_losses: els.priorLosses.value,
  discount: els.discount.value,
  tradeCount: state.report?.trade_count || 0,
});

export const openPortfolio = () => state.portfolio;

/** Replace everything on screen with a saved portfolio's inputs. */
export async function showPortfolio(portfolio) {
  state.portfolio = portfolio;
  state.csvText = portfolio.trades;
  state.sourceKind = "portfolio";
  state.sourceName = portfolio.owner;
  els.file.value = "";
  els.analysis.value = "";
  els.details.value = "";
  els.fy.value = portfolio.fy;
  els.priorLosses.value = portfolio.prior_losses;
  els.discount.value = portfolio.discount;
  els.source.textContent = portfolio.trades ? `Saved in ${portfolio.owner}` : "No trades saved in this portfolio yet.";
  clearStatus();
  if (portfolio.trades) await calculateCurrent();
  else render(null);
}

/** A save succeeded: what is on screen is now what is stored. */
export function markSaved(portfolio) {
  state.portfolio = portfolio;
  fillIncome();
  listeners.forEach((listener) => listener(state.report));
}

export function loadDemo() {
  els.loadDemo.click();
}

render(null);
