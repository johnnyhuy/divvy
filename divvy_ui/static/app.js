// Entry point: routing, sidebar and wiring between modules.
import { $, $$, h, icon } from "./js/dom.js";
import { createEditor } from "./js/editor.js";
import { setDrawer, wireDrawer } from "./js/layers.js";
import { createPalette } from "./js/palette.js";
import { toISO } from "./js/quickadd.js";
import { PREVIEW_VIEWS, previewOwner, redrawPreview, showPreview, wirePreviews } from "./js/previews.js";
import { startReminders } from "./js/reminders.js";
import { loadDemo, onReport, reportContext, setView } from "./js/reports.js";
import { createPortfolios } from "./js/portfolios.js";
import { createSettings, SETTINGS_KEY, wireSettings } from "./js/settings.js";
import { createHelp, wireShortcuts } from "./js/shortcuts.js";
import { createStore, KEY, selectView } from "./js/store.js";
import { createTaskViews } from "./js/tasks.js";

const REPORTS = { holdings: "Holdings", cgt: "CGT summary", historical: "Historical cost", eofy: "EOFY labels" };
const TASKS = { inbox: "Inbox", today: "Today", upcoming: "Upcoming" };
const ICONS = { performance: "cgt", import: "inbox", review: "check", cash: "holdings", portfolios: "project" };

function usableStorage() {
  try {
    localStorage.setItem("divvy.probe", "1");
    localStorage.removeItem("divvy.probe");
    return localStorage;
  } catch {
    return null;
  }
}

const storage = usableStorage();
const store = createStore(storage);
const settings = createSettings(storage);
let route = { view: "today", projectId: null };

$$("[data-icon]").forEach((node) => node.prepend(icon(node.dataset.icon)));

const openSettingsDialog = wireSettings(settings, { onChange: () => remind() });
const openEditor = createEditor({ store, settings, openSettings: openSettingsDialog });
const views = createTaskViews({ store, openEditor });
const help = createHelp();
const openTask = (id, opener) => openEditor({ id, opener });

const go = (view) => {
  location.hash = `#/${view}`;
};

const palette = createPalette({
  store,
  openTask,
  actions: () => [
    { label: "Add task", hint: "Q", icon: "add", run: () => views.add() },
    ...Object.entries({ ...TASKS, ...REPORTS, ...PREVIEW_VIEWS }).map(([view, name]) => ({
      label: `Go to ${name}`,
      icon: ICONS[view] || view,
      run: () => go(view),
    })),
    ...store.projects().map((p) => ({ label: `Go to project ${p.name}`, icon: "project", run: () => go(`project/${p.id}`) })),
    {
      label: "Load synthetic demo",
      icon: "holdings",
      run: () => {
        go("holdings");
        loadDemo();
      },
    },
    { label: "Settings", icon: "settings", run: (opener) => openSettingsDialog(opener) },
    { label: "Keyboard shortcuts", hint: "?", icon: "keyboard", run: (opener) => help(opener) },
  ],
});

function readRoute() {
  const [view, id] = location.hash.replace(/^#\/?/, "").split("/");
  if (REPORTS[view] || PREVIEW_VIEWS[view]) return { view, projectId: null };
  if (view === "project" && store.projects().some((p) => p.id === id)) return { view, projectId: id };
  return { view: TASKS[view] ? view : "today", projectId: null };
}

function renderChrome() {
  const today = toISO(new Date());
  const tasks = store.tasks();
  for (const view of Object.keys(TASKS)) {
    const count = selectView(tasks, view, today).length;
    $(`[data-count="${view}"]`).textContent = count || "";
  }
  $("#project-list").replaceChildren(
    ...store.projects().map((project) =>
      h(
        "li",
        {},
        h(
          "a",
          { class: "nav", href: `#/project/${project.id}`, title: project.name, "data-focus-key": `project:${project.id}` },
          icon("project"),
          h("span", { class: "nav-label" }, project.name),
          h("span", { class: "count" }, String(selectView(tasks, "project", today, project.id).length || "")),
        ),
      ),
    ),
  );
  if (!store.projects().length) {
    $("#project-list").append(h("li", { class: "rail-hint" }, "Type #name in a task to start one."));
  }
  $$(".rail a.nav").forEach((link) => {
    const current = link.getAttribute("href") === `#/${route.view}${route.projectId ? `/${route.projectId}` : ""}`;
    if (current) link.setAttribute("aria-current", "page");
    else link.removeAttribute("aria-current");
  });

  const project = store.projects().find((p) => p.id === route.projectId);
  const name = project?.name || TASKS[route.view] || REPORTS[route.view] || PREVIEW_VIEWS[route.view];
  $("#view-title").textContent = name;
  $("#topbar-title").textContent = name;
  document.title = `${name} – divvy`;
  const financial = REPORTS[route.view] || PREVIEW_VIEWS[route.view];
  const count = financial ? 0 : selectView(tasks, route.view, today, route.projectId).length;
  const open = count ? `${count} open ${count === 1 ? "task" : "tasks"}` : "";
  $("#view-sub").textContent =
    route.view === "today"
      ? [new Date().toLocaleDateString("en-AU", { weekday: "long", day: "numeric", month: "long" }), open].filter(Boolean).join(", ")
      : open;
}

function renderContext() {
  const preview = PREVIEW_VIEWS[route.view];
  const live = route.view === "portfolios" && portfolios.available();
  const items = preview && !live
    ? [["Portfolio", previewOwner()], ["Period", "FY2026, 1 Jul 2025 to 30 Jun 2026"], ["Currency", "AUD unless shown"]]
    : (REPORTS[route.view] || live) && reportContext();
  $("#context").hidden = !items;
  $("#context").replaceChildren(...(items || []).map(([name, value]) => h("div", {}, h("dt", {}, name), h("dd", {}, value))));
}

function showRoute() {
  route = readRoute();
  const report = Boolean(REPORTS[route.view]);
  $("#report-area").hidden = !report;
  const preview = Boolean(PREVIEW_VIEWS[route.view]);
  $("#preview-view").hidden = !preview;
  $("#task-view").hidden = report || preview;
  $("#page").classList.toggle("wide", report || preview);
  if (report) setView(route.view);
  else if (preview) showPreview(route.view);
  else views.show(route);
  renderContext();
  renderChrome();
  // Restart the entry motion for the new view.
  $("#page").classList.remove("enter");
  void $("#page").offsetWidth;
  $("#page").classList.add("enter");
  window.scrollTo(0, 0);
}

function refresh() {
  if (route.projectId && !store.projects().some((p) => p.id === route.projectId)) return showRoute();
  if (!REPORTS[route.view] && !PREVIEW_VIEWS[route.view]) views.render();
  renderChrome();
}

function setRail(collapsed) {
  document.body.classList.toggle("rail-collapsed", collapsed);
  const toggle = $("#rail-toggle");
  toggle.setAttribute("aria-expanded", String(!collapsed));
  const label = collapsed ? "Expand sidebar" : "Collapse sidebar";
  toggle.setAttribute("aria-label", label);
  toggle.title = `${label} (M)`;
}
const toggleRail = () => {
  if (matchMedia("(max-width: 800px)").matches) return setDrawer(true);
  settings.set({ railCollapsed: !settings.get().railCollapsed });
  setRail(settings.get().railCollapsed);
};

onReport((report) => {
  $('[data-count="holdings"]').textContent = report?.holding_count || "";
  $('[data-count="cgt"]').textContent = report?.eofy.disposal_count || "";
  renderContext();
  if (route.view === "portfolios") redrawPreview();
});
const portfolios = createPortfolios({
  onChange: () => {
    renderContext();
    redrawPreview();
  },
});
wirePreviews({ onChange: renderContext, portfolios });

store.subscribe(refresh);
const remind = startReminders({ store, getSettings: settings.get, storage, openTask });

wireDrawer();
wireShortcuts({
  enabled: () => settings.get().shortcuts,
  add: () => views.add(),
  search: () => palette.open(),
  help: () => help(),
  go,
  views,
  toggleRail,
});

$$(".add-trigger").forEach((node) =>
  node.addEventListener("click", () => {
    const fromDrawer = document.body.classList.contains("drawer-open");
    if (fromDrawer) setDrawer(false);
    openEditor({ ...views.addDefaults(), opener: fromDrawer ? $("#drawer-open") : node });
  }),
);
for (const [selector, run] of [
  ["#search-open", (opener) => palette.open(opener)],
  ["#settings-open", openSettingsDialog],
  ["#help-open", help],
]) {
  $(selector).addEventListener("click", (event) => {
    const fromDrawer = document.body.classList.contains("drawer-open");
    if (fromDrawer) setDrawer(false);
    run(fromDrawer ? $("#drawer-open") : event.currentTarget);
  });
}
$("#rail-toggle").addEventListener("click", toggleRail);
$("#rail").addEventListener("click", (event) => {
  if (event.target.closest("a.nav") && document.body.classList.contains("drawer-open")) {
    setDrawer(false, { restore: false });
    $("#main").focus();
  }
});

addEventListener("hashchange", showRoute);
addEventListener("storage", (event) => {
  if (event.key === KEY) store.reload();
  if (event.key === SETTINGS_KEY) {
    settings.load();
    setRail(settings.get().railCollapsed);
  }
});

// Roll "Today" over at midnight without a reload.
let day = toISO(new Date());
setInterval(() => {
  if (toISO(new Date()) !== day) {
    day = toISO(new Date());
    refresh();
  }
}, 30_000);

if (!store.persistent) {
  $("#storage-banner").hidden = false;
  $("#storage-banner").textContent = "This browser is not allowing storage, so tasks will be lost when you close the page.";
} else if (store.recovered) {
  $("#storage-banner").hidden = false;
  $("#storage-banner").textContent = "Saved tasks could not be read. A backup copy was kept in browser storage and a new list was started.";
}

setRail(settings.get().railCollapsed);
showRoute();
document.body.classList.add("ready");
portfolios.start();
