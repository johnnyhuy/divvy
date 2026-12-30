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
  const market = select("Market", ["All markets", ...new Set(rows.map(t => t.market))], draw);
  function draw() {
    results.replaceChildren(list(rows.filter(t =>
      (!market.selectedIndex || t.market === market.value) &&
      (!period.selectedIndex || (t.date >= (report.fy-1)+"-07-01" && t.date <= report.fy+"-06-30"))),
      {date:"Date",market:"Market",code:"Holding",type:"Activity",qty:"Units",price:"Price",currency:"Currency"}));
  }
  target.replaceChildren(period, market, results);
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
  breakdown.replaceChildren(heading("Contribution · FY"+report.fy), filter, contributions,
    heading("Sales · FY"+report.fy), list(sold.rows, {name:"Holding",status:"Position",qty_sold:"Sold",proceeds_display:"Proceeds",gain_display:"Gain"}));
}
