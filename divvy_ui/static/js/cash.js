// Cash ledger against a statement. A statement is what makes a row "Matched".
import { h } from "./dom.js";
import {
  button, empty, field, figures, fileField, heading, note, review, select, table, tag,
} from "./ui.js";

/** Values of the first column, for choosing whose rows to read. */
function owners(csv) {
  const first = (line) => (line.startsWith('"') ? line.slice(1, line.indexOf('"', 1)) : line.split(",")[0]).trim();
  return [...new Set(csv.split(/\r?\n/).slice(1).filter((line) => line.trim()).map(first))].filter(Boolean);
}

function results(view, actions) {
  const reversed = new Set(view.entries.filter((e) => e.kind === "reversal").map((e) => e.target));
  const columns = [["Date"], ["Reference"], ["Account"], ["Type"], ["Amount", true], ["Status"]];
  if (actions) columns.push(["Action"]);
  return [
    figures(view.balances.map((b) => [`${b.account} balance`, `${b.currency} ${b.balance}`])),
    view.statement
      ? view.differences.length
        ? h("div", { class: "status warn" }, h("p", {}, `${view.differences.length} difference(s) from the statement:`), h("ul", {}, ...view.differences.map((d) => h("li", {}, d.replace(/^(\w)(\w*) /, (_, first, rest) => `${first.toUpperCase()}${rest}: `)))))
        : h("p", { class: "status ok" }, "Every ledger row matches the statement.")
      : note("No statement was supplied, so no row is checked. Balances come from the ledger only."),
    table(
      "Cash ledger",
      columns,
      view.entries.map((e) => {
        const cells = [
          e.date, e.reference, e.account, e.kind,
          e.amount ? `${e.currency} ${e.amount}` : `reverses ${e.target}`,
          tag(e.status, e.status === "Matched" ? "ok" : "warn"),
        ];
        if (actions) cells.push(e.kind === "reversal" || reversed.has(e.reference) ? (reversed.has(e.reference) ? "Reversed" : "—") : actions(e));
        return { cells };
      }),
    ),
  ];
}

export function cashScreen(ctx) {
  const { memo, portfolio } = ctx;
  if (memo.saved === undefined && !memo.busy && !memo.error) {
    queueMicrotask(() => ctx.run(async () => (memo.saved = await ctx.call("cash.get"))));
  }
  const reset = () => Object.assign(memo, { preview: null, accept: false, error: null, done: null });
  const choose = (name) => (file) => {
    memo[name] = file;
    if (name === "ledger") {
      const found = owners(file.content);
      memo.key = found.includes(portfolio.owner) ? portfolio.owner : found[0] || "";
    }
    reset();
    ctx.render();
  };
  const request = () => ({
    ledger: memo.ledger.content,
    statement: memo.statement?.content ?? null,
    key: memo.key,
    filename: memo.ledger.name,
  });
  const preview = () =>
    ctx.run(async () => {
      memo.preview = null;
      memo.preview = await ctx.call("cash.preview", request());
    });

  const commit = () => {
    const { revision, removed, changed, entries } = memo.preview;
    review({
      title: `Save this cash ledger to ${portfolio.owner}?`,
      lines: [
        ["Portfolio", portfolio.owner],
        ["Rows from the file", memo.key],
        ["Entries", String(entries.length)],
        ["Removed from saved", removed.join(", ") || "None"],
        ["Changed from saved", changed.join(", ") || "None"],
      ],
      confirm: "Save ledger",
      apply: () =>
        ctx.run(async () => {
          memo.saved = await ctx.call("cash.commit", { ...request(), revision, accept_removed: memo.accept });
          memo.preview = null;
          memo.done = "Cash ledger saved.";
        }),
    });
  };

  const reverse = (entry) =>
    review({
      title: `Reverse ${entry.reference}?`,
      note: "A reversal is a new ledger entry. It cannot be undone.",
      lines: [["Portfolio", portfolio.owner], ["Account", entry.account], ["Original", `${entry.currency} ${entry.amount}`]],
      ask: { label: "Reversal date", type: "date", value: entry.date, valid: (v) => v >= entry.date, hint: `Use ${entry.date} or later.` },
      confirm: "Add reversal",
      apply: (day) =>
        ctx.run(async () => {
          memo.saved = await ctx.call("cash.reverse", { revision: memo.saved.revision, reference: entry.reference, date: day });
          memo.preview = null;
          memo.done = `Reversal of ${entry.reference} added.`;
        }),
    });

  const undo = () =>
    review({
      title: "Undo the last cash upload?",
      lines: [["Portfolio", portfolio.owner], ["File", memo.saved.filename]],
      confirm: "Undo upload",
      apply: () =>
        ctx.run(async () => {
          memo.saved = await ctx.call("cash.undo", { revision: memo.saved.revision });
          memo.preview = null;
          memo.done = "Upload undone.";
        }),
    });

  const out = [
    note("Ledger columns: portfolio, reference, date, account, currency, kind, amount, target. Statement: portfolio, reference, date, account, currency, amount."),
    fileField("ledger-file", "Cash ledger CSV", memo.ledger, choose("ledger"), { accept: ".csv,text/csv" }),
    fileField("statement-file", "Statement CSV (optional)", memo.statement, choose("statement"), { accept: ".csv,text/csv" }),
  ];
  if (memo.ledger) {
    const found = owners(memo.ledger.content);
    out.push(
      field("Read the rows for", select("ledger-key", found.map((name) => [name, name]), memo.key, (value) => {
        memo.key = value;
        reset();
        ctx.render();
      })),
      button("Preview cash", preview, { class: "button primary", disabled: !memo.key }),
    );
  }
  if (memo.preview) {
    const { removed, changed } = memo.preview;
    const replaces = removed.length || changed.length;
    out.push(
      heading("Preview, not saved"),
      ...results(memo.preview),
      replaces && h("p", { class: "status warn" }, `Saving replaces the stored ledger. Removed: ${removed.join(", ") || "none"}. Changed: ${changed.join(", ") || "none"}.`),
      replaces && h(
        "label",
        { class: "checkline" },
        h("input", { id: "accept-removed", type: "checkbox", checked: memo.accept, onchange: (event) => {
          memo.accept = event.target.checked;
          ctx.render();
        } }),
        "Replace those saved entries",
      ),
      button("Review save", commit, { class: "button primary", disabled: Boolean(replaces && !memo.accept) }),
    );
  }
  if (memo.saved) {
    out.push(heading("Saved ledger"));
    if (!memo.saved.entries.length) out.push(empty("No cash ledger saved for this portfolio."));
    else {
      out.push(
        ...results(memo.saved, (entry) => button("Reverse", () => reverse(entry), { "aria-label": `Reverse ${entry.reference}` })),
      );
    }
    if (memo.saved.undoable) out.push(button("Undo last upload", undo));
  }
  return out;
}
