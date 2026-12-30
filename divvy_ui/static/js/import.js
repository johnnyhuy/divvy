// Broker CSV and workbook import: choose, preview, commit, then undo if needed.
import { h } from "./dom.js";
import {
  button, empty, field, figures, fileField, heading, input, note, review, select, table, tag,
} from "./ui.js";

const FORMATS = [
  ["auto", "Detect from the header"],
  ["commsec", "CommSec"],
  ["selfwealth", "SelfWealth"],
  ["pearler", "Pearler"],
  ["generic", "Generic, with a column mapping"],
  ["divvy", "Divvy ledger"],
];
const ANSWERS = {
  new: "A separate trade: add it",
  same: "The trade already held: do not add",
  separate: "Two separate values: import as read",
  reject: "Shifted: leave this row out",
};
const LABELS = {
  code: "Code", market: "Market", name: "Name", date: "Date", type: "Buy or sell", qty: "Quantity",
  price: "Price", currency: "Currency", brokerage: "Brokerage", brokerage_currency: "Brokerage currency",
  fx_rate: "Exchange rate", kind: "Income kind", ex_date: "Ex date", pay_date: "Pay date",
  statement_fy: "Tax year", franked: "Franked", unfranked: "Unfranked", franking_credit: "Franking credit",
  foreign_income: "Foreign income", other_income: "Other income", fito: "Foreign tax offset",
  tfn_withheld: "TFN withheld",
};

const pairs = (text) =>
  Object.fromEntries(
    String(text || "")
      .split(",")
      .map((part) => part.split("=").map((side) => side.trim()))
      .filter(([left, right]) => left && right),
  );

export function importScreen(ctx) {
  const { memo } = ctx;
  memo.source ||= "broker";
  memo.decisions ||= {};
  memo.form ||= { format: "auto", fx: "", currency: "", mapping: "", kind: "trades", convention: "foreign_per_aud" };
  if (memo.history === undefined && !memo.busy && !memo.error) {
    queueMicrotask(() => ctx.run(async () => (memo.history = (await ctx.call("import.history")).imports)));
  }
  const reset = () => Object.assign(memo, { preview: null, decisions: {}, error: null, done: null });
  const picker = select("import-source", [["broker", "Broker CSV"], ["workbook", "Spreadsheet (XLSX)"]], memo.source, (value) => {
    memo.source = value;
    memo.file = memo.inspect = null;
    reset();
    ctx.render();
  });
  return [
    note("Preview first. Nothing is saved until you commit, and the last commit can be undone."),
    field("Source", picker),
    ...(memo.source === "broker" ? broker(ctx, reset) : workbook(ctx, reset)),
    ...history(ctx),
  ];
}

// Broker CSV

const brokerRequest = ({ memo }) => ({
  filename: memo.file.name,
  content: memo.file.content,
  format: memo.form.format,
  fx: memo.form.fx.trim(),
  currency: memo.form.currency.trim().toUpperCase(),
  mapping: pairs(memo.form.mapping),
  decisions: memo.decisions,
});

function broker(ctx, reset) {
  const { memo } = ctx;
  const change = (name) => (value) => {
    memo.form[name] = value;
    reset();
  };
  const preview = () =>
    ctx.run(async () => {
      memo.preview = null;
      memo.preview = await ctx.call("import.broker.preview", brokerRequest(ctx));
    });
  return [
    fileField("broker-file", "Broker CSV file", memo.file, (file) => {
      memo.file = file;
      reset();
      ctx.render();
    }, { accept: ".csv,text/csv" }),
    h(
      "div",
      { class: "inline-form" },
      field("Broker format", select("broker-format", FORMATS, memo.form.format, (value) => {
        change("format")(value);
        ctx.render();
      })),
      field("Rate if the file has none (foreign per 1 AUD)", input("broker-fx", memo.form.fx, change("fx"), { inputmode: "decimal" })),
      field("Currency if the file has none", input("broker-currency", memo.form.currency, change("currency"), { maxlength: "3" })),
      field("Column mapping, such as qty=Units,price=Px", input("broker-mapping", memo.form.mapping, change("mapping"))),
    ),
    button("Preview file", preview, { class: "button primary", disabled: !memo.file }),
    problems(ctx),
    ...(memo.preview ? brokerPreview(ctx, preview) : []),
  ];
}

function brokerPreview(ctx, again) {
  const { memo } = ctx;
  const { counts, rows, decisions, notes } = memo.preview;
  const questions = decisions.map((question) => {
    const id = `answer-${question.row}`;
    return h(
      "div",
      { class: "question" },
      h("p", { class: "status warn" }, `Row ${question.row}: ${question.reason}.`),
      field(
        `Answer for row ${question.row}`,
        select(id, [["", "Choose…"], ...question.choices.map((c) => [c, ANSWERS[c]])], memo.decisions[question.row] || "", (value) => {
          if (value) memo.decisions[question.row] = value;
          else delete memo.decisions[question.row];
          again();
        }),
      ),
    );
  });
  // Answered questions drop out of the next preview, so offer to change them.
  const answered = Object.entries(memo.decisions).map(([row, answer]) =>
    h(
      "p",
      { class: "note" },
      `Row ${row}: ${ANSWERS[answer]}. `,
      button("Change", () => {
        delete memo.decisions[row];
        again();
      }, { "aria-label": `Change the answer for row ${row}` }),
    ),
  );
  return [
    heading("Preview"),
    summary(counts),
    ...questions,
    ...answered,
    ...notes.map(note),
    table(
      "Rows in the file",
      [["Row"], ["Date"], ["Type"], ["Code"], ["Quantity", true], ["Price", true], ["Brokerage", true], ["Result"]],
      rows.map((r) => ({
        cells: [
          String(r.row), r.date, r.type, `${r.code}.${r.market}`, r.qty, `${r.currency} ${r.price}`,
          `${r.brokerage_currency} ${r.brokerage || "0"}`, tag(r.status, r.status === "new" ? "ok" : "warn"),
        ],
      })),
    ),
    commitButton(ctx, "import.broker.commit", brokerRequest, decisions.length),
  ];
}

/** Row errors, kept in the review queue until the file is fixed. */
function problems(ctx) {
  const { memo } = ctx;
  const found = (memo.error?.errors || []).filter((item) => /^row \d+:/.test(item.message));
  if (!found.length) return null;
  const kind = (text) =>
    /fx_rate|exchange rate/.test(text) ? "missing_fx" : /same trade|duplicate|ambiguous:/.test(text) ? "duplicate" : "adjustment";
  return button(`Send ${found.length} ${found.length === 1 ? "problem" : "problems"} to the review queue`, () =>
    ctx.run(async () => {
      // The file's digest keeps a resend of the same file from adding duplicates.
      const bytes = await crypto.subtle.digest("SHA-256", new TextEncoder().encode(memo.file.content));
      const digest = [...new Uint8Array(bytes)].slice(0, 4).map((b) => b.toString(16).padStart(2, "0")).join("");
      for (const { message } of found) {
        const [, row, problem] = message.match(/^row (\d+): (.*)$/);
        await ctx.call("review.stage", {
          source: `${memo.file.name}:${digest}:row ${row}`,
          kind: kind(problem),
          data: { problem, file: memo.file.name },
        });
      }
      memo.done = `Sent ${found.length} to the review queue.`;
    }),
  );
}

// Workbook

function workbook(ctx, reset) {
  const { memo } = ctx;
  const out = [
    fileField("workbook-file", "Spreadsheet file", memo.file, (file) => {
      memo.file = file;
      memo.inspect = null;
      reset();
      ctx.run(async () => {
        memo.inspect = await ctx.call("import.workbook.inspect", { content: file.content });
        chooseSheet(memo, memo.inspect.sheets[0].name);
      });
    }, { accept: ".xlsx", binary: true }),
  ];
  if (!memo.inspect) return out;

  const { sheets, fields } = memo.inspect;
  const sheet = sheets.find((s) => s.name === memo.form.sheet);
  const change = (name) => (value) => {
    memo.form[name] = value;
    reset();
  };
  const headers = sheet.headers.filter(Boolean);
  const mapping = fields[memo.form.kind].map((name) =>
    field(
      LABELS[name],
      select(`map-${name}`, [["", "Not in this file"], ...headers.map((title) => [title, title])], memo.columns[name] || "", (value) => {
        memo.columns[name] = value;
        reset();
        ctx.render();
      }),
    ),
  );
  const extras = memo.form.kind === "trades"
    ? [
        field("Words for buy and sell, such as Purchased=Buy", input("map-types", memo.form.types || "", change("types"))),
        field("Activity to skip, comma separated", input("map-skip", memo.form.skip || "", change("skip"))),
      ]
    : [
        field("Kind if not in the file", select("default-kind", [["", "None"], ["dividend", "Dividend"], ["distribution", "Distribution"]], memo.form.defaultKind || "", change("defaultKind"))),
        field("Tax year if not in the file", input("default-year", memo.form.year || "", change("year"), { inputmode: "numeric" })),
      ];
  const preview = () =>
    ctx.run(async () => {
      memo.preview = null;
      memo.preview = await ctx.call("import.workbook.preview", workbookRequest(ctx));
    });
  out.push(
    h(
      "div",
      { class: "inline-form" },
      field("Sheet", select("sheet", sheets.map((s) => [s.name, s.name]), sheet.name, (value) => {
        chooseSheet(memo, value);
        reset();
        ctx.render();
      })),
      field("Contents", select("workbook-kind", [["trades", "Trades"], ["income", "Dividends and distributions"]], memo.form.kind, (value) => {
        memo.form.kind = value;
        memo.columns = {};
        reset();
        ctx.render();
      })),
      field("Exchange rates are", select("fx-convention", [["foreign_per_aud", "Foreign per 1 AUD"], ["aud_per_foreign", "AUD per 1 foreign"]], memo.form.convention, change("convention"))),
      field("Currency if not in the file", input("default-currency", memo.form.defaultCurrency || "", change("defaultCurrency"), { maxlength: "3" })),
    ),
    heading("Match columns"),
    h("div", { class: "field-grid wide" }, ...mapping, ...extras),
    button("Preview workbook", preview, { class: "button primary" }),
  );
  if (memo.preview) out.push(...workbookPreview(ctx));
  return out;
}

function chooseSheet(memo, name) {
  const sheet = memo.inspect.sheets.find((s) => s.name === name);
  memo.form.sheet = name;
  if (sheet.detected_kind === "income" || sheet.detected_kind === "trades") memo.form.kind = sheet.detected_kind;
  memo.columns = { ...sheet.suggested_mapping.columns };
}

function workbookRequest({ memo }) {
  const trades = memo.form.kind === "trades";
  const columns = Object.fromEntries(Object.entries(memo.columns).filter(([, header]) => header));
  const defaults = {};
  if (memo.form.defaultCurrency) defaults.currency = memo.form.defaultCurrency.trim().toUpperCase();
  if (!trades && memo.form.defaultKind) defaults.kind = memo.form.defaultKind;
  if (!trades && memo.form.year) defaults.statement_fy = memo.form.year.trim();
  const mapping = { sheet: memo.form.sheet, columns, defaults, fx_convention: memo.form.convention };
  if (trades && memo.form.types) mapping.type_map = pairs(memo.form.types);
  if (trades && memo.form.skip) mapping.skip_types = memo.form.skip.split(",").map((s) => s.trim()).filter(Boolean);
  return { filename: memo.file.name, content: memo.file.content, kind: memo.form.kind, mapping };
}

function workbookPreview(ctx) {
  const { memo } = ctx;
  const { counts, rows, reconciliation } = memo.preview;
  const trades = memo.form.kind === "trades";
  const columns = trades
    ? [["Date"], ["Type"], ["Code"], ["Quantity", true], ["Price", true], ["Brokerage", true]]
    : [["Code"], ["Kind"], ["Tax year"], ["Franked", true], ["Unfranked", true], ["Franking credit", true]];
  const cells = (r) =>
    trades
      ? [r.date, r.type, `${r.code}.${r.market}`, r.qty, `${r.currency} ${r.price}`, `${r.brokerage_currency} ${r.brokerage}`]
      : [r.code, r.kind, r.statement_fy || r.pay_date, r.franked || "0", r.unfranked || "0", r.franking_credit || "0"];
  const checks = reconciliation.workbook_total_checks;
  const money = reconciliation.amounts.new_batch;
  return [
    heading("Preview"),
    summary(counts),
    trades
      ? figures([["New buy cost (AUD)", money.aud.buy_cost_aud], ["New sale proceeds (AUD)", money.aud.sell_proceeds_aud], ["Brokerage (AUD)", money.aud.brokerage_aud]])
      : figures([["New taxable income (AUD)", money.totals.taxable_income]]),
    note(checks.length ? `Workbook total rows: ${checks.map((c) => `${c.sheet} ${c.status.replaceAll("_", " ")}`).join(", ")}.` : "This workbook has no total rows to check against."),
    rows.length ? table("Rows to add", columns, rows.map((r) => ({ cells: cells(r) }))) : empty("Every row is already in this portfolio or was skipped."),
    commitButton(ctx, "import.workbook.commit", workbookRequest, 0),
  ];
}

// Shared

const summary = (counts) =>
  figures([
    ["New", String(counts.new)],
    ["Already held", String(counts.duplicate)],
    ["Skipped", String(counts.skipped)],
  ]);

function commitButton(ctx, action, request, open) {
  const { memo, portfolio } = ctx;
  const { counts, revision, sha256 } = memo.preview;
  const blocked = ctx.unsaved()
    ? "Save or discard the unsaved trades on screen first."
    : open
      ? "Answer every question above to commit."
      : "";
  return h(
    "div",
    { class: "commit" },
    blocked && h("p", { class: "status warn" }, blocked),
    button(
      "Review commit",
      () =>
        review({
          title: `Add to ${portfolio.owner}?`,
          lines: [
            ["Portfolio", portfolio.owner],
            ["File", memo.file.name],
            ["File check (SHA-256)", sha256.slice(0, 12)],
            ["Rows to add", String(counts.new)],
            ["Already held", String(counts.duplicate)],
            ["Skipped", String(counts.skipped)],
          ],
          confirm: "Commit import",
          apply: () =>
            ctx.run(async () => {
              const body = { ...request(ctx), revision, sha256 };
              const result = await ctx.call(action, body);
              memo.preview = null;
              memo.decisions = {};
              memo.history = (await ctx.call("import.history")).imports;
              await ctx.reload();
              memo.done = `Saved to ${portfolio.owner}: ${result.counts.new} added.`;
            }),
        }),
      { class: "button primary", disabled: Boolean(blocked) },
    ),
  );
}

function history(ctx) {
  const { memo, portfolio } = ctx;
  if (!memo.history) return [];
  if (!memo.history.length) return [heading("Past imports"), note("No imports yet for this portfolio.")];
  const undo = (item) =>
    review({
      title: `Undo the import of ${item.filename}?`,
      lines: [["Portfolio", portfolio.owner], ["Rows it added", String(item.counts.new)]],
      confirm: "Undo import",
      apply: () =>
        ctx.run(async () => {
          if (ctx.unsaved()) throw new Error("Save or discard the unsaved trades on screen first.");
          await ctx.call("import.undo", { import_id: item.id });
          memo.preview = null;
          memo.history = (await ctx.call("import.history")).imports;
          await ctx.reload();
          memo.done = `Import of ${item.filename} undone.`;
        }),
    });
  return [
    heading("Past imports"),
    table(
      "Past imports",
      [["When (UTC)"], ["File"], ["Source"], ["Added", true], ["File check"], ["Action"]],
      memo.history.map((item) => ({
        cells: [
          item.created.slice(0, 16).replace("T", " "),
          item.filename,
          item.kind,
          String(item.counts.new),
          item.sha256.slice(0, 12),
          item.undone
            ? tag("Undone", "warn")
            : item.undoable
              ? button("Undo", () => undo(item), { "aria-label": `Undo import of ${item.filename}` })
              : "Locked by a later change",
        ],
      })),
    ),
  ];
}
