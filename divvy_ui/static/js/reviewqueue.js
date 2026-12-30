// The review journal: decisions are recorded here and never change the ledger.
import { h } from "./dom.js";
import { button, empty, field, heading, input, note, review, select, tag } from "./ui.js";

const KINDS = [
  ["duplicate", "Possible duplicate"],
  ["missing_fx", "Missing exchange rate"],
  ["unmatched_cash", "Unmatched cash"],
  ["income", "Income"],
  ["adjustment", "Adjustment"],
];
const kindName = Object.fromEntries(KINDS);
const POSITIVE = (text) => /^\d{1,6}(\.\d{1,8})?$/.test(text) && /[1-9]/.test(text);

/** The one value a correction edits, chosen by what the entry holds. */
function editable(item) {
  if (item.kind === "missing_fx" || "fx" in item.data) {
    return ["fx", { label: "Exchange rate (foreign per 1 AUD)", valid: POSITIVE, hint: "Enter a positive rate such as 0.65." }];
  }
  if ("amount" in item.data) {
    return ["amount", { label: "Amount", valid: (t) => /^-?\d+(\.\d{1,2})?$/.test(t), hint: "Enter an amount such as 1234.50." }];
  }
  return ["note", { label: "Note", valid: Boolean, hint: "Write a note." }];
}

export function reviewScreen(ctx) {
  const { memo, portfolio } = ctx;
  memo.form ||= { kind: "duplicate", source: "", detail: "" };
  const load = async () => (memo.items = (await ctx.call("review.list")).items);
  if (memo.items === undefined && !memo.busy && !memo.error) queueMicrotask(() => ctx.run(load));

  const act = (item, action, data) =>
    ctx.run(async () => {
      try {
        await ctx.call(`review.${action}`, { source: item.source, revision: item.revision, data });
        memo.done = { confirm: "Confirmed.", dismiss: "Dismissed.", correct: "Correction recorded.", undo: "Decision undone." }[action];
      } finally {
        await load(); // After a conflict, show what is stored now.
      }
    });

  const lines = (item) => [
    ["Portfolio", portfolio.owner],
    ["Type", kindName[item.kind]],
    ["Source", item.source],
    ...Object.entries(item.data),
  ];

  const row = (item) => {
    const needsRate = item.kind === "missing_fx" && !item.data.fx;
    const [key, ask] = editable(item);
    const label = `${kindName[item.kind]}, ${item.source}`;
    const actions = item.status === "pending"
      ? [
          button("Confirm", () => review({
            title: "Confirm this entry?",
            note: "This records your decision. It does not change trades, cash or tax totals.",
            lines: lines(item),
            confirm: "Confirm entry",
            apply: () => act(item, "confirm"),
          }), { "aria-label": `Confirm ${label}`, disabled: needsRate, title: needsRate ? "Add the rate with Correct first" : false }),
          button("Correct", () => review({
            title: "Correct this entry",
            lines: lines(item),
            ask: { ...ask, value: item.data[key] || "" },
            confirm: "Record correction",
            apply: (value) => act(item, "correct", { [key]: value }),
          }), { "aria-label": `Correct ${label}` }),
          button("Dismiss", () => act(item, "dismiss"), { class: "button small quiet", "aria-label": `Dismiss ${label}` }),
          item.parent !== null && button("Undo last change", () => act(item, "undo"), { "aria-label": `Undo ${label}` }),
        ]
      : [button("Undo", () => act(item, "undo"), { "aria-label": `Undo ${label}` })];
    return h(
      "li",
      { "data-entry": item.source },
      h(
        "div",
        { class: "queue-what" },
        tag(kindName[item.kind], "warn"),
        tag(item.status, item.status === "pending" ? "warn" : "ok"),
        h("strong", {}, item.source),
        h("span", { class: "note" }, Object.entries(item.data).map(([k, v]) => `${k}: ${v}`).join(", ")),
      ),
      h("div", { class: "button-row" }, ...actions),
    );
  };

  const add = (event) => {
    event.preventDefault();
    const { kind, source, detail } = memo.form;
    if (!source.trim() || !detail.trim()) {
      memo.error = new Error("Give a reference and a description.");
      return ctx.render();
    }
    ctx.run(async () => {
      await ctx.call("review.stage", { source: source.trim(), kind, data: { note: detail.trim() } });
      memo.form = { kind, source: "", detail: "" };
      await load();
      memo.done = "Added to the queue.";
    });
  };

  const items = memo.items || [];
  return [
    note("Confirmed and dismissed entries are a record of your decisions. They do not change trades or tax totals. Problem rows can be sent here from Import."),
    memo.items && !items.length && empty("Nothing to review in this portfolio."),
    items.length ? h("ul", { class: "queue" }, ...items.map(row)) : null,
    heading("Add an entry"),
    h(
      "form",
      { class: "inline-form", novalidate: true, onsubmit: add },
      field("Type", select("review-kind", KINDS, memo.form.kind, (value) => (memo.form.kind = value))),
      field("Reference", input("review-source", memo.form.source, (value) => (memo.form.source = value), { maxlength: "200" })),
      field("Description", input("review-detail", memo.form.detail, (value) => (memo.form.detail = value), { maxlength: "200" })),
      h("button", { type: "submit", class: "button" }, "Add to queue"),
    ),
  ];
}
