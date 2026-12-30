// Synthetic previews of screens whose engines are still being built.
// Sample data lives in memory only: nothing is stored, sent or calculated for real.
import { $, h } from "./dom.js";
import { closeDialog, openDialog, toast, wireDialog } from "./layers.js";
import { formatCents, parseCents } from "./money.js";

export const PREVIEW_VIEWS = {
  import: "Spreadsheet import",
  performance: "Performance",
  review: "Review queue",
  cash: "Cash",
  portfolios: "Portfolios",
};

const PENDING_ENGINE = {
  import: "Spreadsheet mapping is not built yet. CSV parcel import on Holdings is real.",
  performance: "Performance and currency contribution are not calculated yet.",
  review: "The review queue is not connected to your records yet.",
  cash: "Cash accounts are not connected to your records yet.",
  portfolios: "Divvy still holds one local set of trades. Separate portfolios are not connected yet.",
};

const HUGE = 12345678901234n;
const aud = (cents) => formatCents(cents);

const sample = () => ({
  pending: [
    { id: "p1", kind: "Possible duplicate", code: "SYNA.ASX", date: "2026-03-02", cents: 102500n, source: "sample-broker.csv, row 4" },
    { id: "p2", kind: "Missing exchange rate", code: "SYNUS.NASDAQ", date: "2026-03-09", cents: 100000n, currency: "USD", fx: null, source: "sample-trades.xlsx, row 11" },
    { id: "p3", kind: "Unmatched cash", code: "Broker AUD", date: "2026-03-12", cents: -45000n, source: "sample-statement.csv, row 7" },
    { id: "p4", kind: "Income", code: "SYNB.ASX", date: "2026-03-31", cents: 8421n, source: "sample-income.csv, row 2" },
    { id: "p5", kind: "Cost base adjustment", code: "SYNC.ASX", date: "2026-06-30", cents: -1210n, source: "Entered by hand" },
  ],
  ledger: [
    { ref: "DEP-1", date: "2026-03-01", account: "Broker AUD", kind: "Deposit", cents: 500000n, status: "Matched" },
    { ref: "SET-1", date: "2026-03-04", account: "Broker AUD", kind: "Settlement", cents: -102500n, status: "Matched" },
    { ref: "FEE-1", date: "2026-03-05", account: "Broker AUD", kind: "Fee", cents: -950n, status: "Missing from statement" },
    { ref: "INT-1", date: "2026-03-31", account: "Broker AUD", kind: "Interest", cents: 1234n, status: "Mismatch" },
    { ref: "DEP-9", date: "2026-03-11", account: "Broker AUD", kind: "Statement only", cents: 20000n, status: "Unexpected", statementOnly: true },
    { ref: "DEP-2", date: "2026-03-02", account: "Broker USD", kind: "Deposit", cents: 75000n, status: "Matched" },
  ],
  portfolios: [
    { id: "s1", owner: "Sample portfolio" },
    { id: "s2", owner: "Sample super fund" },
  ],
  viewing: "s1",
  importStep: 1,
});

const HOLDINGS = [
  { code: "SYNA.ASX", capital: 84210n, income: 12000n, currency: 0n, fees: -1990n },
  { code: "SYNUS.NASDAQ", capital: 40550n, income: 3100n, currency: -5270n, fees: -1490n },
  { code: "SYNC.ASX", capital: -12030n, income: 4500n, currency: 0n, fees: -995n },
  { code: "SYND.ASX", capital: null },
];

const IMPORT_ROWS = [
  { row: 2, code: "SYNA.ASX", side: "Buy", cents: 102500n, fee: 995n, status: "Ready" },
  { row: 3, code: "SYNB.ASX", side: "Buy", cents: 250000n, fee: 995n, status: "Ready" },
  { row: 4, code: "SYNA.ASX", side: "Buy", cents: 102500n, fee: 995n, status: "Duplicate of row 2" },
  { row: 5, code: "SYNUS.NASDAQ", side: "Sell", cents: 88000n, fee: 300n, status: "Needs a currency" },
];
const READY = IMPORT_ROWS.filter((r) => r.status === "Ready");
const sum = (values) => values.reduce((total, value) => total + value, 0n);

let data = sample();
let view = null;
let real = null; // the live portfolio screen, when the server has a database
let changed = () => {};
const states = {};

const body = () => $("#preview-body");
const state = () => states[view] || "sample";

export const previewOwner = () => data.portfolios.find((p) => p.id === data.viewing).owner;

function button(label, onclick, extra = {}) {
  return h("button", { type: "button", class: "button small", onclick, ...extra }, label);
}

function status(text, tone) {
  return h("span", { class: `tag ${tone}` }, text);
}

/** A table that turns into labelled cards on narrow screens. */
function table(label, columns, rows) {
  return h(
    "div",
    { class: "table-wrap", tabindex: "0", role: "region", "aria-label": label },
    h(
      "table",
      { class: "stack" },
      h("thead", {}, h("tr", {}, ...columns.map(([name, numeric]) => h("th", { class: numeric && "num" }, name)))),
      h(
        "tbody",
        {},
        ...rows.map(({ cells, props = {} }) =>
          h("tr", props, ...cells.map((value, i) => h("td", { class: columns[i][1] && "num", "data-label": columns[i][0] }, value))),
        ),
      ),
    ),
  );
}

function figures(items) {
  return h("dl", { class: "figures" }, ...items.map(([name, value]) => h("div", {}, h("dt", {}, name), h("dd", {}, value))));
}

/** Show what is about to change and wait for the user to commit or back out. */
export function review({ title, lines, confirm, amount, apply, note = "Synthetic preview. Nothing is saved." }) {
  const dialog = $("#review-dialog");
  const error = h("p", { class: "form-error", role: "alert", hidden: true });
  const input = amount && h("input", { id: "review-amount", inputmode: "decimal", autocomplete: "off", value: amount.value });
  const read = amount?.parse || parseCents;
  dialog.replaceChildren(
    h(
      "form",
      {
        novalidate: true,
        onsubmit: (event) => {
          event.preventDefault();
          let cents;
          if (input) {
            cents = read(input.value);
            if (cents === null) {
              error.textContent = amount.hint || "Enter an amount such as 1234.50, with no commas.";
              error.hidden = false;
              input.focus();
              return;
            }
          }
          closeDialog(dialog, { restore: false });
          apply(cents);
          $("#preview-body").focus();
        },
      },
      h("h2", { id: "review-heading" }, title),
      h("p", { class: "note" }, note),
      h("dl", { class: "review-lines" }, ...lines.map(([name, value]) => h("div", {}, h("dt", {}, name), h("dd", {}, value)))),
      input && h("label", { class: "field" }, amount.label || "Amount (AUD)", input),
      error,
      h(
        "div",
        { class: "dialog-foot" },
        h("span", { class: "spacer" }),
        h("button", { type: "button", class: "button quiet", "data-close": true }, "Cancel"),
        h("button", { type: "submit", class: "button primary" }, confirm),
      ),
    ),
  );
  openDialog(dialog, { focus: input || dialog.querySelector("[data-close]") });
}

/** Apply a preview change and offer to put the previous sample back. */
function change(message, mutate) {
  const before = structuredClone(data);
  mutate();
  render();
  toast(`Preview only: ${message}. Nothing was saved.`, {
    undo: () => {
      data = before;
      render();
      changed();
    },
  });
}

function performance(long) {
  const rows = HOLDINGS.map((h_) => ({ ...h_ }));
  if (long) rows[0].capital = HUGE;
  const priced = rows.filter((r) => r.capital !== null);
  const total = (key) => sum(priced.map((r) => r[key]));
  const whole = (r) => r.capital + r.income + r.currency + r.fees;
  return [
    figures([
      ["Total return (AUD)", aud(sum(priced.map(whole)))],
      ["Capital gain (AUD)", aud(total("capital"))],
      ["Income (AUD)", aud(total("income"))],
      ["Currency (AUD)", aud(total("currency"))],
      ["Fees (AUD)", aud(total("fees"))],
      ["Sample benchmark, AUD", "6.10% a year"],
    ]),
    h("p", { class: "note" }, "Sample figures for layout only. SYND.ASX has no price, so it is left out of the totals."),
    h("h2", {}, "By holding"),
    table(
      "Sample performance by holding",
      [["Holding"], ["Capital (AUD)", true], ["Income (AUD)", true], ["Currency (AUD)", true], ["Fees (AUD)", true], ["Return (AUD)", true]],
      rows.map((r) => ({
        cells:
          r.capital === null
            ? [r.code, status("Price missing", "warn"), "—", "—", "—", "—"]
            : [r.code, aud(r.capital), aud(r.income), aud(r.currency), aud(r.fees), aud(whole(r))],
      })),
    ),
  ];
}

function reviewQueue(long) {
  if (!data.pending.length) return [empty("Nothing left to review in this sample.")];
  const items = data.pending.map((entry, i) => ({ ...entry, cents: long && i === 0 ? HUGE : entry.cents }));
  const shown = (entry) =>
    entry.currency ? `${entry.currency} ${aud(entry.cents)}, ${entry.fx ? `rate ${entry.fx}` : "rate missing"}` : aud(entry.cents);
  const needsRate = (entry) => entry.fx === null;
  const positiveRate = (text) => (/^\d{1,6}(\.\d{1,8})?$/.test(text.trim()) && /[1-9]/.test(text) ? text.trim() : null);
  const correction = (entry) =>
    "fx" in entry
      ? { value: entry.fx || "", label: "Exchange rate", parse: positiveRate, hint: "Enter a positive rate such as 0.65." }
      : { value: aud(entry.cents).replace(/[$,]/g, "") };
  const lines = (entry) => [
    ["Type", entry.kind],
    ["Item", entry.code],
    ["Date", entry.date],
    [entry.currency ? "Amount" : "Amount (AUD)", shown(entry)],
    ["Source", entry.source],
  ];
  const drop = (entry) => (data.pending = data.pending.filter((p) => p.id !== entry.id));
  return [
    h("p", { class: "note" }, "Pending entries stay out of tax totals until you confirm them."),
    h(
      "ul",
      { class: "queue" },
      ...items.map((entry) =>
        h(
          "li",
          { "data-entry": entry.id },
          h("div", { class: "queue-what" }, status(entry.kind, "warn"), h("strong", {}, entry.code), h("span", { class: "note" }, `${entry.date} · ${entry.source}`)),
          h("span", { class: "queue-amount" }, shown(entry)),
          h(
            "div",
            { class: "button-row" },
            button(
              "Confirm",
              () =>
                review({
                  title: "Confirm this entry?",
                  lines: lines(entry),
                  confirm: "Confirm in preview",
                  apply: () => change("entry confirmed", () => drop(entry)),
                }),
              {
                "aria-label": `Confirm ${entry.kind}, ${entry.code}`,
                disabled: needsRate(entry),
                title: needsRate(entry) ? "Add the exchange rate with Correct first" : false,
              },
            ),
            button(
              "Correct",
              () =>
                review({
                  title: "fx" in entry ? "Add the exchange rate" : "Correct the amount",
                  lines: lines(entry),
                  confirm: "Apply correction in preview",
                  amount: correction(entry),
                  apply: (value) =>
                    change("entry corrected, still pending", () => (data.pending.find((p) => p.id === entry.id)["fx" in entry ? "fx" : "cents"] = value)),
                }),
              { "aria-label": `Correct ${entry.kind}, ${entry.code}` },
            ),
            button("Dismiss", () => change("entry dismissed", () => drop(entry)), {
              class: "button small quiet",
              "aria-label": `Dismiss ${entry.kind}, ${entry.code}`,
            }),
          ),
        ),
      ),
    ),
  ];
}

function cash(long) {
  const ledger = data.ledger.map((e, i) => ({ ...e, cents: long && i === 0 ? HUGE : e.cents }));
  if (!ledger.length) return [empty("Nothing in the cash ledger.")];
  const accounts = [...new Set(ledger.map((e) => e.account))];
  const tone = (s) => (s === "Matched" || s === "Reversed" || s === "Reversal" ? "ok" : "warn");
  return [
    figures(
      accounts.map((account) => [
        `${account} balance`,
        h("span", { "data-balance": account }, `${account.slice(-3)} ${aud(sum(ledger.filter((e) => e.account === account && !e.statementOnly).map((e) => e.cents)))}`),
      ]),
    ),
    h("p", { class: "note" }, "Balances come from the ledger only. Rows that exist only on a statement are flagged, not counted."),
    h("h2", {}, "Ledger and statement"),
    table(
      "Sample cash ledger",
      [["Date"], ["Reference"], ["Account"], ["Type"], ["Amount", true], ["Status"], ["Action"]],
      ledger.map((e) => ({
        cells: [
          e.date,
          e.ref,
          e.account,
          e.kind,
          `${e.account.slice(-3)} ${aud(e.cents)}`,
          status(e.status, tone(e.status)),
          e.statementOnly || e.status === "Reversed" || e.status === "Reversal"
            ? "—"
            : button(
                "Reverse",
                () =>
                  review({
                    title: `Reverse ${e.ref}?`,
                    lines: [
                      ["Account", e.account],
                      ["Original", aud(e.cents)],
                      ["Reversal", aud(-e.cents)],
                    ],
                    confirm: "Reverse in preview",
                    apply: () =>
                      change("reversal added", () => {
                        const original = data.ledger.find((x) => x.ref === e.ref);
                        original.status = "Reversed";
                        data.ledger.push({ ...original, ref: `REV-${e.ref}`, kind: "Reversal", cents: -original.cents, status: "Reversal" });
                      }),
                  }),
                { "aria-label": `Reverse ${e.ref}` },
              ),
        ],
      })),
    ),
  ];
}

function importFlow() {
  const step = data.importStep;
  const steps = h(
    "ol",
    { class: "steps", "aria-label": "Import steps" },
    ...["Map columns", "Review rows", "Commit"].map((name, i) => h("li", { "aria-current": i + 1 === step ? "step" : false }, `${i + 1}. ${name}`)),
  );
  const go = (next) => {
    data.importStep = next;
    render();
    body().focus();
  };
  const rows = (list) =>
    table(
      "Sample rows",
      [["Row"], ["Holding"], ["Side"], ["Value (AUD)", true], ["Fee (AUD)", true], ["Status"]],
      list.map((r) => ({ cells: [String(r.row), r.code, r.side, aud(r.cents), aud(r.fee), status(r.status, r.status === "Ready" ? "ok" : "warn")] })),
    );
  if (step === 1) {
    return [
      steps,
      h("p", {}, "Sample workbook: sample-trades.xlsx, 4 rows."),
      table(
        "Sample column mapping",
        [["Spreadsheet column"], ["Divvy field"], ["Example"]],
        [["Trade day", "Date", "2026-03-02"], ["Ticker", "Code and market", "SYNA.ASX"], ["Units", "Quantity", "50"], ["Unit price", "Price", "20.50"], ["Costs", "Fee", "9.95"]].map((cells) => ({ cells })),
      ),
      button("Review rows", () => go(2), { class: "button primary" }),
    ];
  }
  if (step === 2) {
    return [
      steps,
      h("p", {}, `${READY.length} of ${IMPORT_ROWS.length} rows are ready. Duplicates and rows missing a value are left out.`),
      rows(IMPORT_ROWS),
      h(
        "div",
        { class: "button-row" },
        button("Back", () => go(1), { class: "button quiet" }),
        button(
          "Review commit",
          () =>
            review({
              title: "Review before committing",
              lines: [
                ["Rows to add", String(READY.length)],
                ["Rows left out", String(IMPORT_ROWS.length - READY.length)],
                ["Total value", `AUD ${aud(sum(READY.map((r) => r.cents)))}`],
                ["Total fees", `AUD ${aud(sum(READY.map((r) => r.fee)))}`],
              ],
              confirm: "Commit in preview",
              apply: () => {
                data.importStep = 3;
                render();
              },
            }),
          { class: "button primary" },
        ),
      ),
    ];
  }
  return [
    steps,
    h("p", { class: "status warn", role: "status" }, `Preview only: ${READY.length} sample rows would be added. Nothing was saved and your trades are unchanged.`),
    rows(READY),
    button("Undo commit", () => go(2)),
  ];
}

function portfolios() {
  const error = h("p", { class: "form-error", role: "alert", hidden: true });
  const owner = h("input", { id: "owner-name", maxlength: "80", autocomplete: "off" });
  const view_ = (id) => {
    data.viewing = id;
    render();
    changed();
  };
  return [
    h("p", { class: "note" }, "Each portfolio is one tax entity with its own trades, income and settings. Gains never offset across portfolios."),
    h(
      "ul",
      { class: "queue" },
      ...data.portfolios.map((p) =>
        h(
          "li",
          {},
          h("div", { class: "queue-what" }, h("strong", {}, p.owner)),
          p.id === data.viewing
            ? status("Viewing", "ok")
            : button("View", () => view_(p.id), { "aria-label": `View ${p.owner}` }),
        ),
      ),
    ),
    h(
      "form",
      {
        class: "inline-form",
        novalidate: true,
        onsubmit: (event) => {
          event.preventDefault();
          const name = owner.value.trim();
          if (!name) {
            error.textContent = "Owner name is required.";
            error.hidden = false;
            owner.focus();
            return;
          }
          change("portfolio created", () => data.portfolios.push({ id: `s${data.portfolios.length + 1}`, owner: name }));
          body().focus();
        },
      },
      h("label", { class: "field" }, "Owner", owner),
      h("button", { type: "submit", class: "button" }, "Create portfolio"),
    ),
    error,
  ];
}

function empty(text) {
  return h("p", { class: "preview-empty" }, text);
}

const RENDER = { import: importFlow, performance, review: reviewQueue, cash, portfolios };

function content() {
  switch (state()) {
    case "loading":
      return [h("p", { class: "preview-empty", role: "status" }, "Loading sample…")];
    case "empty":
      return [empty(`Nothing to show. This is how ${PREVIEW_VIEWS[view]} looks before there is any data.`)];
    case "error":
      return [
        h("div", { class: "status error", role: "alert" }, h("p", {}, "Error: the sample could not be loaded. This shows the error layout.")),
        button("Try again", () => {
          states[view] = "sample";
          render();
          body().focus();
        }),
      ];
    default:
      return RENDER[view](state() === "long");
  }
}

function render() {
  const live = view === "portfolios" && real?.available();
  $("#preview-view .preview-notice").hidden = Boolean(live);
  if (live) return real.render(body());
  $("#preview-state").value = state();
  body().setAttribute("aria-busy", String(state() === "loading"));
  body().replaceChildren(...content().filter(Boolean));
}

export function showPreview(name) {
  view = name;
  $("#preview-reason").textContent = PENDING_ENGINE[name];
  render();
}

export const redrawPreview = () => view && render();

export function wirePreviews({ onChange, portfolios: live }) {
  real = live;
  changed = onChange;
  wireDialog($("#review-dialog"));
  $("#preview-state").addEventListener("change", (event) => {
    states[view] = event.target.value;
    render();
  });
}
