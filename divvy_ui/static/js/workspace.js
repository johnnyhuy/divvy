// Import, performance, review and cash for the open saved portfolio.
// Screen state is held per portfolio in memory, so one entity never shows another's.
import { $, h } from "./dom.js";
import { toast, wireDialog } from "./layers.js";
import { cashScreen } from "./cash.js";
import { importScreen } from "./import.js";
import { performanceScreen } from "./performance.js";
import { reviewScreen } from "./reviewqueue.js";
import { currentInputs, openPortfolio, showPortfolio } from "./reports.js";
import { button, empty, errorBox, note, post } from "./ui.js";

export const SCREENS = {
  import: "Import",
  performance: "Performance",
  review: "Review queue",
  cash: "Cash",
  portfolios: "Portfolios",
};

const RENDER = { import: importScreen, performance: performanceScreen, review: reviewScreen, cash: cashScreen };

export function createWorkspace({ portfolios }) {
  let view = null;
  const memos = new Map();

  const body = () => $("#workspace-body");

  function context(portfolio) {
    const key = `${portfolio.id}:${view}`;
    if (!memos.has(key)) memos.set(key, {});
    const memo = memos.get(key);
    const call = (action, extra = {}) => post("/api/workspace", { action, id: portfolio.id, ...extra });
    const ctx = {
      portfolio,
      memo,
      call,
      render,
      toast,
      /** Run one request; keep its failure on screen and never claim success for it. */
      async run(work) {
        if (memo.busy) return;
        memo.busy = true;
        memo.error = null;
        memo.done = null;
        render();
        try {
          await work();
        } catch (error) {
          memo.error = error;
        }
        memo.busy = false;
        render();
      },
      unsaved: () => currentInputs().trades !== openPortfolio()?.trades,
      /** Show what the server now holds, if this portfolio is still the open one. */
      async reload() {
        const fresh = await post("/api/portfolios", { action: "load", id: portfolio.id });
        if (openPortfolio()?.id === portfolio.id) await showPortfolio(fresh);
      },
    };
    return ctx;
  }

  function content() {
    if (view === "portfolios") return null;
    const state = portfolios.state();
    if (state === "loading") return [h("p", { class: "preview-empty", role: "status" }, "Loading…")];
    if (state !== "ready") {
      return [
        errorBox({ message: portfolios.reason() }),
        state === "off"
          ? note("These screens work on saved portfolios, which are off by default so nothing is kept unless you ask.")
          : button("Try again", () => portfolios.start()),
      ];
    }
    const portfolio = openPortfolio();
    if (!portfolio) {
      return [
        empty(`Open a portfolio to use ${SCREENS[view]}. Each portfolio keeps its own records.`),
        h("a", { class: "button primary", href: "#/portfolios" }, "Choose a portfolio"),
      ];
    }
    const ctx = context(portfolio);
    return [
      ctx.memo.error && errorBox(ctx.memo.error),
      ctx.memo.done && h("p", { class: "status ok", role: "status" }, ctx.memo.done),
      ...RENDER[view](ctx),
    ];
  }

  function render() {
    if (!view) return;
    const root = body();
    const focused = root.contains(document.activeElement) ? document.activeElement.id : null;
    if (view === "portfolios") return portfolios.render(root);
    const nodes = content();
    const busy = Boolean(openPortfolio() && memos.get(`${openPortfolio().id}:${view}`)?.busy);
    root.setAttribute("aria-busy", String(busy));
    root.replaceChildren(...nodes.filter(Boolean));
    if (busy) root.querySelectorAll("button, input, select").forEach((control) => (control.disabled = true));
    if (focused) document.getElementById(focused)?.focus();
  }

  wireDialog($("#review-dialog"));

  return {
    show(name) {
      view = name;
      // Coming back to a screen should show what is stored now.
      const portfolio = openPortfolio();
      if (portfolio) {
        const memo = memos.get(`${portfolio.id}:${name}`);
        if (memo) Object.assign(memo, { history: undefined, saved: undefined, items: undefined, error: null, done: null });
      }
      render();
    },
    hide() {
      view = null;
    },
    render,
  };
}
