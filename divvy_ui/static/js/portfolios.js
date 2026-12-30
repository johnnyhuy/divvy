// Saved portfolios, available only when the server was started with a database.
import { h } from "./dom.js";
import { toast } from "./layers.js";
import { currentInputs, markSaved, openPortfolio, showPortfolio } from "./reports.js";
import { errorBox, post, review } from "./ui.js";

const call = (action, extra = {}) => post("/api/portfolios", { action, ...extra });

export function createPortfolios({ onChange }) {
  // loading, ready, off (no database) or offline.
  let status = "loading";
  let reason = "";
  let list = [];
  let problem = "";

  /** Run one request and report failures on screen; never claim success for them. */
  async function attempt(work) {
    problem = "";
    try {
      await work();
    } catch (error) {
      problem = error.message;
    }
    onChange();
  }

  const unsaved = () => {
    const current = openPortfolio();
    return Boolean(current) && currentInputs().trades !== current.trades;
  };

  function choose(portfolio) {
    if (!unsaved()) return open(portfolio.id);
    review({
      title: "Discard unsaved trades?",
      note: `The trades on screen are not saved to ${openPortfolio().owner}.`,
      lines: [["Open", portfolio.owner]],
      confirm: "Discard and open",
      apply: () => open(portfolio.id),
    });
  }

  const open = (id, select = true) =>
    attempt(async () => {
      if (select) list = (await call("select", { id })).portfolios;
      await showPortfolio(await call("load", { id }));
    });

  // A write always names the snapshot it was made against, never "whatever is open now".
  async function store({ id, owner, revision }, { trades, fy, prior_losses, discount }) {
    const saved = await call("save", { id, owner, revision, trades, fy, prior_losses, discount });
    if (openPortfolio()?.id === id) markSaved(saved);
    return saved;
  }

  function undoSave(before, after) {
    return attempt(async () => {
      const restored = await store(after, before);
      if (openPortfolio()?.id === restored.id) await showPortfolio(restored);
      toast(`Save undone for ${restored.owner}`);
    });
  }

  function save() {
    const target = openPortfolio();
    const next = currentInputs();
    review({
      title: `Save trades to ${target.owner}?`,
      note: "This replaces the trades saved for this portfolio on this computer. Other portfolios are not changed.",
      lines: [
        ["Portfolio", target.owner],
        ["Will save", `${next.tradeCount} trades`],
        ["Financial year", `FY${next.fy}`],
        ["Currency", "AUD"],
      ],
      confirm: "Save trades",
      apply: () =>
        attempt(async () => {
          const saved = await store(target, next);
          toast(`Saved to ${target.owner}`, { undo: () => undoSave(target, saved) });
        }),
    });
  }

  function create(event, input) {
    event.preventDefault();
    const owner = input.value.trim();
    if (!owner) {
      problem = "Owner name is required.";
      onChange();
      return;
    }
    attempt(async () => {
      list = (await call("create", { owner })).portfolios;
    });
  }

  function render(root) {
    if (status !== "ready") {
      root.setAttribute("aria-busy", String(status === "loading"));
      root.replaceChildren(
        ...[
          status === "loading" ? h("p", { class: "preview-empty", role: "status" }, "Loading…") : errorBox({ message: reason }),
          status === "offline" && h("button", { type: "button", class: "button", onclick: () => start() }, "Try again"),
        ].filter(Boolean),
      );
      return;
    }
    const current = openPortfolio();
    const input = h("input", { id: "owner-name", maxlength: "80", autocomplete: "off" });
    root.setAttribute("aria-busy", "false");
    root.replaceChildren(
      ...[
        h("p", { class: "note" }, "Each portfolio is one tax entity with its own trades and settings. Gains never offset across portfolios."),
        problem && h("p", { class: "status error", role: "alert" }, `Error: ${problem}`),
        !list.length && h("p", { class: "preview-empty" }, "No portfolios yet. Create one, then save your loaded trades to it."),
        h(
          "ul",
          { class: "queue" },
          ...list.map((p) =>
            h(
              "li",
              {},
              h("div", { class: "queue-what" }, h("strong", {}, p.owner)),
              current?.id === p.id
                ? h("span", { class: "tag ok" }, "Open")
                : h("button", { type: "button", class: "button small", "aria-label": `Open ${p.owner}`, onclick: () => choose(p) }, "Open"),
            ),
          ),
        ),
        current &&
          h(
            "button",
            { type: "button", class: "button primary", disabled: !currentInputs().trades, onclick: save },
            `Save to ${current.owner}`,
          ),
        h(
          "form",
          { class: "inline-form", novalidate: true, onsubmit: (event) => create(event, input) },
          h("label", { class: "field" }, "Owner", input),
          h("button", { type: "submit", class: "button" }, "Create portfolio"),
        ),
      ].filter(Boolean),
    );
  }

  async function start() {
    try {
      const found = await call("list");
      status = found.available ? "ready" : "off";
      reason = found.reason || "";
      list = found.portfolios;
    } catch (error) {
      status = "offline";
      reason = error.message;
    }
    const selected = list.find((p) => p.selected);
    if (selected && !openPortfolio()) await open(selected.id, false);
    else onChange();
  }

  return { state: () => status, reason: () => reason, render, start };
}
