// Performance for the saved trades, using prices the user supplies.
import { h } from "./dom.js";
import { button, empty, field, figures, fileField, heading, note, select, table } from "./ui.js";

const HOLDING_DETAIL = [
  ["Opening value", "opening_value_aud_display"],
  ["Closing value", "closing_value_aud_display"],
  ["Buys", "buys_aud_display"],
  ["Sells", "sells_aud_display"],
  ["Average capital", "average_capital_aud_display"],
  ["Franking credits", "franking_credits_aud_display"],
  ["Share of portfolio return", "portfolio_contribution_pct_display"],
];

export function performanceScreen(ctx) {
  const { memo, portfolio } = ctx;
  memo.open ||= new Set();
  memo.benchmark ||= "";
  if (memo.saved === undefined && !memo.busy && !memo.error) {
    queueMicrotask(() => ctx.run(async () => (memo.saved = await ctx.call("market.get"))));
  }
  const market = memo.saved;
  const run = () =>
    ctx.run(async () => {
      memo.result = null;
      memo.result = await ctx.call("performance.run", { fy: portfolio.fy, benchmark: memo.benchmark, demo: Boolean(memo.demo) });
    });

  const out = [
    note(`Uses the trades and income saved in this portfolio for FY${portfolio.fy}, matched first in, first out. Divvy fetches no prices.`),
    fileField("market-file", "Market price file (JSON)", null, (file) => {
      memo.result = null;
      ctx.run(async () => {
        memo.saved = await ctx.call("market.save", { filename: file.name, content: file.content });
        memo.done = `Prices from ${file.name} saved for ${portfolio.owner}.`;
      });
    }, { accept: ".json,application/json" }),
    market && note(market.filename ? `Saved prices: ${market.filename}, latest price date ${market.as_of || "unknown"}.` : "No price file saved for this portfolio."),
    h(
      "label",
      { class: "checkline" },
      h("input", { id: "demo-prices", type: "checkbox", checked: memo.demo, onchange: (event) => {
        memo.demo = event.target.checked;
        memo.benchmark = "";
        memo.result = null;
        ctx.render();
      } }),
      "Use synthetic demo prices (only covers the synthetic demo codes)",
    ),
    field("Benchmark", select("benchmark", [["", "None"], ...(memo.demo ? ["SYN_ASX200"] : market?.benchmarks || []).map((name) => [name, name])], memo.benchmark, (value) => {
      memo.benchmark = value;
      memo.result = null;
      ctx.render();
    })),
    button("Calculate performance", run, { class: "button primary" }),
  ];
  if (!memo.result) return out;

  const { portfolio: total, holdings, benchmark, warnings, period, source } = memo.result;
  out.push(
    heading(`Result for ${period.start_date} to ${period.end_date}`),
    note(`Prices: ${source}. All amounts in AUD.`),
    figures([
      ["Total return (AUD)", total.net_return_aud_display],
      ["Total return", total.total_return_pct_display],
      ["Annualised return", `${total.annualised_return_pct_display} a year`],
      ["Capital gain (AUD)", total.capital_gain_aud_display],
      ["Income (AUD)", total.income_aud_display],
      ["Currency (AUD)", total.currency_gain_aud_display],
      ["Fees (AUD)", total.fees_aud_display],
      ...(benchmark
        ? [
            [`Benchmark ${benchmark.name}`, benchmark.total_return_pct_display],
            ["Return above benchmark", benchmark.excess_total_return_pct_display],
          ]
        : []),
    ]),
    ...warnings.map((warning) => h("p", { class: "status warn" }, `Warning: ${warning.message || warning}`)),
    heading("By holding"),
    holdings.length
      ? table(
          "Performance by holding",
          [["Holding"], ["Capital (AUD)", true], ["Income (AUD)", true], ["Currency (AUD)", true], ["Fees (AUD)", true], ["Return (AUD)", true], ["Return", true]],
          holdings.map((row) => {
            const code = `${row.code}.${row.market}`;
            const open = memo.open.has(code);
            const toggle = h(
              "button",
              { type: "button", class: "drill", id: `drill-${code}`, "aria-expanded": String(open), "aria-label": `${code}, show detail`, onclick: () => {
                if (open) memo.open.delete(code);
                else memo.open.add(code);
                ctx.render();
              } },
              code,
            );
            return {
              cells: [
                open
                  ? h("div", {}, toggle, h("dl", { class: "holding-detail" }, ...HOLDING_DETAIL.map(([name, key]) => h("div", {}, h("dt", {}, name), h("dd", {}, row[key])))))
                  : toggle,
                row.capital_gain_aud_display, row.income_aud_display, row.currency_gain_aud_display,
                row.fees_aud_display, row.net_return_aud_display, row.total_return_pct_display,
              ],
            };
          }),
        )
      : empty("No holdings in this period."),
  );
  return out;
}
