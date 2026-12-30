import { $, h } from "./dom.js";

const heading = text => h("h2", {}, text);
const note = text => h("p", {class:"note"}, text);
const button = (label, onclick) => h("button", {class:"button", type:"button", onclick}, label);
function select(label, options, onchange) {
  return h("select", {"aria-label":label, onchange}, ...options.map(value => h("option", {}, value)));
}
function list(rows, columns) {
  if (!rows.length) return note("No matching rows.");
  return h("div", {class:"ledger"}, ...rows.map(row =>
    h("div", {}, ...Object.entries(columns).map(([key,label]) =>
      h("span", {}, h("small", {}, label), row[key] ?? "Unavailable")))));
}
async function request(path, body, output, show) {
  output.replaceChildren(note("Loading…"));
  try {
    const response = await fetch("/api/"+path, {method:"POST", headers:{"Content-Type":"application/json"}, body:JSON.stringify(body)});
    const result = await response.json();
    if (!response.ok) throw new Error(result.error);
    output.replaceChildren(...show(result));
  } catch (error) {
    output.replaceChildren(note(error.message));
  }
}
$("#combine").onclick = () => request("portfolios", {action:"consolidate"}, $("#comparison"), data => [
  heading("Combined open cost · AUD "+data.cost),
  list(data.rows, {owner:"Owner", positions:"Open holdings", cost:"Cost base"})
]);

function quotes(report) {
  const output = h("div", {role:"status"});
  const refresh = online => request("prices", {
    online, holdings:report.holdings.map(({market,code,qty}) => ({market,code,qty}))
  }, output, result => [
    note(result.warning || "Indicative only. These values do not change tax or allocation reports."),
    list(result.rows, {market:"Market",code:"Holding",price_source:"Source",price:"Price",currency:"Currency",fx_rate:"FX",fx_source:"FX source",value_aud_display:"AUD",error:"Issue"})
  ]);
  return h("details", {}, h("summary", {}, "Quotes and currency rates"),
    note("Online refresh sends symbols and currency pairs to Yahoo Finance or CoinGecko. Quotes may be cached locally."),
    button("Local prices only", () => refresh(false)), button("Refresh online once", () => refresh(true)), output);
}

function transactions(report) {
  const target = $("#view-transactions");
  const rows = [...report.transactions].sort((a,b) => b.date.localeCompare(a.date));
  const results = h("div");
  const period = select("Period", ["All dates", "FY"+report.fy], draw);
  const order = select("Sort transactions", ["Newest first", "Oldest first", "Holding"], draw);
  const market = select("Market", ["All markets", ...new Set(rows.map(t => t.market))], draw);
  function draw() {
    const sorted = [...rows];
    if (order.selectedIndex === 1) sorted.reverse();
    if (order.selectedIndex === 2) sorted.sort((a,b) => a.code.localeCompare(b.code));
    results.replaceChildren(list(sorted.filter(t =>
      (!market.selectedIndex || t.market === market.value) &&
      (!period.selectedIndex || (t.date >= (report.fy-1)+"-07-01" && t.date <= report.fy+"-06-30"))),
      {date:"Date",market:"Market",code:"Holding",type:"Activity",qty:"Units",price:"Price",currency:"Currency"}));
  }
  target.replaceChildren(period, market, order, results);
  draw();
}

export function renderAnalysis(report) {
  const overview = $("#overview");
  const breakdown = $("#breakdown");
  $("#comparison").replaceChildren();
  overview.replaceChildren();
  if (!report) {
    for (const el of [breakdown, $("#view-transactions")]) el.replaceChildren(note("Load trades to explore this report."));
    return;
  }
  transactions(report);
  const {allocation, contribution, sold, cost_vs_value:values} = report.portfolio;
  const chart = h("div", {class:"weights"});
  const detail = h("div");
  const group = select("Group by", Object.keys(allocation), draw);
  const contributions = h("div");
  const drill = select("Inspect holding", ["Choose a holding", ...values.rows.map(row => row.name)], () => {
    const item = values.rows[drill.selectedIndex-1];
    detail.replaceChildren(...(item ? [
      list([item], {name:"Holding",qty:"Units",cost_base_display:"Cost",market_value_display:"Value",unrealised_display:"Unrealised"}),
      list(report.transactions.filter(t => t.code+"."+t.market === item.name), {date:"Date",type:"Activity",qty:"Units",price:"Price",currency:"Currency"})
    ] : []));
  });
  function draw() {
    chart.replaceChildren(...allocation[group.value].map(row =>
      h("div", {}, h("span", {}, row.name), h("progress", {max:100,value:Number(row.cost_percent)}),
        h("strong", {}, (row.cost_percent ?? "–")+"%"), h("span", {}, row.cost_base_display))));
  }
  draw();
  overview.replaceChildren(h("div", {class:"allocation"},
    h("small", {}, "OPEN HOLDINGS  /  AUD"), heading(values.totals.market_value_display ?? "Market value unavailable"),
    note("Market value at supplied prices · Cost "+report.holdings_cost_total_display),
    h("label", {}, "Cost allocation by ", group), chart, drill, detail), quotes(report));
  const filter = select("Contribution group", Object.keys(contribution), () => {
    contributions.replaceChildren(list(contribution[filter.value], {name:"Group", realised_display:"FY realised", unrealised_display:"Open gain"}));
  });
  filter.dispatchEvent(new Event("change"));
  const a = report.analysis;
  const calendar = a.calendar;
  const payments = {market:"Market", code:"Holding", pay_date:"Payment", amount:"AUD"};
  const sales = h("div");
  function showSales() {
    const rows = sold.rows.filter(row => !closed.checked || row.status === "Fully sold");
    sales.replaceChildren(list(rows, {name:"Holding",status:"Position",qty_sold:"Sold",proceeds_display:"Proceeds",gain_display:"Gain"}));
  }
  const closed = h("input", {type:"checkbox", onchange:showSales});
  showSales();
  const weights = h("div");
  const dimension = select("Allocation group", Object.keys(allocation), () => {
    weights.replaceChildren(list(allocation[dimension.value], {name:"Group",cost_percent:"Cost %",value_percent:"Value %"}));
  });
  dimension.dispatchEvent(new Event("change"));
  const reports = {
    "Performance comparison": () => a.returns && performanceChart(a.returns),
    "Multi-currency": () => a.currencies && [list(a.currencies, {asset:"Holding",currency:"Currency",local:"Local value",aud:"AUD value"})],
    "Taxable income": () => a.taxable ? [note("Analysis register · FY"+report.fy),list([a.taxable], {franked:"Franked",unfranked:"Unfranked",franking_credit:"Credits",foreign_income:"Foreign",other_income:"Other",taxable_income:"Taxable AUD"})] : [note("Supply a register in the analysis file or see EOFY for saved income."), h("a", {href:"#/eofy"}, "Saved income")],
    "Unrealised CGT": () => a.sale.message ? [note(a.sale.message)] : [
      note("Standalone sale of all open parcels on 30 June "+report.fy+" at supplied AUD prices. Includes prior losses and discount. Excludes realised sales and selling costs."),
      list([a.sale], {total_gains:"Gross gains",losses:"Losses",discount_amount:"Discount",net:"Net gain"})],
    "Contribution": () => [filter, contributions],
    "Sold holdings": () => [h("label", {}, closed, " Closed positions only"), sales],
    "Allocation": () => [dimension, weights],
    "Unrealised gains": () => [list(values.rows, {name:"Holding",cost_base_display:"Cost",market_value_display:"Value",unrealised_display:"Open gain"})],
    "Period returns": () => a.returns && [list(a.returns, {period:"Period", closing_value_aud_display:"Closing AUD",total_return_pct_display:"Return",capital_return_pct_display:"Capital",income_return_pct_display:"Income"})],
    "Currency gains": () => a.returns && [list(a.returns, {period:"Period",currency_gain_aud_display:"Currency AUD",currency_return_pct_display:"Contribution"})],
    "Drawdown": () => a.drawdown && [list([a.drawdown], {max_drawdown:"Worst",current_drawdown:"Current",peak_date:"Peak",trough_date:"Trough",recovery_date:"Recovery"})],
    "Fund exposure": () => a.exposure && [list(Object.entries(a.exposure).map(([name,row]) => ({name,value:row.value,via:Object.keys(row.sources).join(", "),overlap:row.overlap ? "Yes":"No"})), {name:"Asset",value:"AUD",via:"Held via",overlap:"Overlap"})],
    "Income payments": () => a.income && [list(a.income, {code:"Holding",date:"Paid",amount:"Amount",currency:"Currency"})],
    "Future income": () => calendar && [note("Estimated AUD "+calendar.forecast.total+" through "+calendar.through),list(calendar.forecast.payments,payments)],
    "Calendar": () => calendar && [list(calendar.events, {date:"Date",code:"Holding",kind:"Event",event_type:"Details"})],
    "Reconciliation": () => calendar && [note(calendar.matches.length+" matched receipts · Outstanding payments"),list(calendar.suggestions,payments)],
  };
  const output = h("div", {"aria-live":"polite"});
  const controls = h("div", {class:"report-links"});
  function show(name) {
    for (const control of controls.children) control.setAttribute("aria-pressed", String(control.textContent === name));
    output.replaceChildren(heading(name), ...(reports[name]() || [note("Supply local analysis inputs to run this report.")]));
  }
  for (const name of Object.keys(reports)) controls.append(button(name, () => show(name)));
  breakdown.replaceChildren(controls, note(a.demo ? "Synthetic FY2026 · Returns use a separate historical price series. Forecasts and index levels are illustrative." : "Open holdings use supplied prices. Returns use historical prices."), output);
  show("Contribution");
}

function performanceChart(rows) {
  const chart = h("div", {class:"weights"});
  const limit = Math.max(0.01, ...rows.flatMap(row =>
    [Math.abs(Number(row.total_return_pct)), Math.abs(Number(row.benchmark?.total_return_pct ?? 0))]));
  for (const row of rows) {
    for (const item of [row, row.benchmark]) {
      if (!item || item.total_return_pct == null) continue;
      chart.append(h("div", {}, h("span", {}, row.period),
        h("meter", {min:-limit, max:limit, value:Number(item.total_return_pct)}),
        h("strong", {}, item.total_return_pct_display), h("span", {}, item.name || "Portfolio")));
    }
  }
  return [note("Return scale centred at zero · Historical prices"), chart,
    list(rows, {period:"Period",closing_value_aud_display:"Closing AUD",capital_return_pct_display:"Capital",income_return_pct_display:"Income",currency_return_pct_display:"FX",fees_return_pct_display:"Fees",total_return_pct_display:"Total"})];
}
