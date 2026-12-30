// Quick add and task editing, including the optional local AI preview.
import { aiAssist } from "./ai.js";
import { $, h, icon } from "./dom.js";
import { closeDialog, openDialog, toast, wireDialog } from "./layers.js";
import { parseQuickAdd, toISO } from "./quickadd.js";

const FIELDS = ["date", "time", "priority", "project", "reminder"];
const LABELS = { date: "Date", time: "Time", priority: "Priority", project: "Project", reminder: "Reminder" };

export function createEditor({ store, settings, openSettings }) {
  const dialog = $("#editor");
  const form = $("#editor-form");
  const confirm = $("#confirm");
  const title = $("#task-title");
  const notes = $("#task-notes");
  const inputs = Object.fromEntries(FIELDS.map((name) => [name, $(`#task-${name}`)]));
  let session = null;

  const projectName = (id) => store.projects().find((p) => p.id === id)?.name || "";

  function parsed() {
    return parseQuickAdd(title.value, { ignore: session.ignore });
  }

  /** In quick add, typed details fill the fields unless the field was set by hand. */
  function applyParse() {
    if (session.literal) return $("#token-chips").replaceChildren();
    const result = parsed();
    const values = {
      date: result.due?.date ?? session.defaults.date,
      time: result.due?.time ?? "",
      priority: String(result.priority),
      project: result.project ?? session.defaults.project,
      reminder: result.reminder === null ? "" : String(result.reminder),
    };
    FIELDS.forEach((name) => {
      if (!session.touched.has(name)) setField(name, values[name]);
    });
    $("#token-chips").replaceChildren(
      ...result.tokens.map((token) =>
        h(
          "li",
          {},
          h(
            "button",
            {
              type: "button",
              class: "chip",
              "aria-label": `Keep “${token.text}” as text`,
              onclick: () => {
                session.ignore.add(token.text.toLowerCase());
                applyParse();
                title.focus();
              },
            },
            h("span", {}, token.text),
            icon("close"),
          ),
        ),
      ),
    );
  }

  function setField(name, value) {
    const input = inputs[name];
    if (name === "reminder" && value && ![...input.options].some((o) => o.value === value)) {
      input.append(h("option", { value }, `${value} minutes before`));
    }
    input.value = value;
  }

  const snapshot = () =>
    JSON.stringify([title.value, notes.value, ...FIELDS.map((n) => inputs[n].value), session.pending]);

  function renderSubtasks() {
    const existing = session.id ? store.tasks().filter((t) => t.parentId === session.id) : [];
    $("#subtask-list").replaceChildren(
      ...existing.map((task) =>
        h(
          "li",
          { class: task.completedAt ? "done" : "" },
          h(
            "button",
            {
              type: "button",
              class: "check p4",
              "aria-label": `${task.completedAt ? "Reopen" : "Complete"} subtask: ${task.title}`,
              "aria-pressed": String(Boolean(task.completedAt)),
              onclick: () => {
                if (task.completedAt) store.reopen(task.id);
                else store.complete(task.id);
                renderSubtasks();
              },
            },
            icon("check"),
          ),
          h("span", {}, task.title),
        ),
      ),
      ...session.pending.map((name) =>
        h("li", { class: "pending" }, h("span", { class: "dot" }), h("span", {}, name), h("em", {}, "added on save")),
      ),
    );
  }

  function assistMessage(text, ...extra) {
    const box = $("#assist-output");
    box.hidden = false;
    box.replaceChildren(h("p", {}, text), ...extra);
  }

  const hideAssist = () => {
    $("#assist-output").hidden = true;
    $("#assist-output").replaceChildren();
  };

  const button = (label, onclick, kind = "") =>
    h("button", { type: "button", class: `button small ${kind}`, onclick }, label);

  function previewRewrite(result) {
    const newTitle = h("input", { "aria-label": "Suggested name", value: result.title, maxlength: "500" });
    const newNotes = h("textarea", { "aria-label": "Suggested notes", rows: "3" });
    newNotes.value = result.notes;
    assistMessage(
      "Suggested rewrite. Edit it, then apply.",
      newTitle,
      newNotes,
      h(
        "div",
        { class: "button-row" },
        button("Apply", () => {
          session.literal = true;
          title.value = newTitle.value;
          notes.value = newNotes.value;
          applyParse();
          hideAssist();
          title.focus();
        }, "primary"),
        button("Discard", hideAssist, "quiet"),
      ),
    );
    newTitle.focus();
  }

  function previewBreakdown(result) {
    const list = h("ul", { class: "preview-list" });
    result.subtasks.forEach((text, index) => {
      const item = h("li", {});
      item.append(
        h("input", { "aria-label": `Subtask ${index + 1}`, value: text, maxlength: "500" }),
        h(
          "button",
          {
            type: "button",
            class: "icon-button",
            "aria-label": `Remove subtask ${index + 1}`,
            onclick: () => item.remove(),
          },
          icon("close"),
        ),
      );
      list.append(item);
    });
    assistMessage(
      "Suggested subtasks. Edit or remove any, then apply.",
      list,
      h(
        "div",
        { class: "button-row" },
        button("Apply", () => {
          session.pending.push(
            ...[...list.querySelectorAll("input")].map((i) => i.value.trim()).filter(Boolean),
          );
          hideAssist();
          renderSubtasks();
          $("#task-save").focus();
        }, "primary"),
        button("Discard", hideAssist, "quiet"),
      ),
    );
    list.querySelector("input")?.focus();
  }

  async function assist(action) {
    const ai = settings.get().ai;
    if (!ai.model) {
      assistMessage(
        "Local AI is not set up. Choose Ollama or LM Studio and a model on this computer first.",
        button("Open AI settings", (event) => openSettings(event.currentTarget)),
      );
      return;
    }
    const name = session.literal ? title.value : parsed().title;
    if (!name.trim()) {
      assistMessage("Give the task a name first.");
      return;
    }
    const request = {};
    session.request = request;
    const current = session;
    const stale = () => current !== session || session.request !== request || !dialog.open;
    assistMessage(
      `Asking ${ai.model} on this computer…`,
      button("Stop waiting", () => {
        session.request = null;
        hideAssist();
      }, "quiet"),
    );
    try {
      const result = await aiAssist(ai, action, { title: name, notes: notes.value });
      if (stale()) return;
      if (action === "rewrite") previewRewrite(result);
      else previewBreakdown(result);
    } catch (error) {
      if (!stale()) assistMessage(`${error.message}. Your task is unchanged.`.replace("..", "."));
    }
  }

  function showError(message) {
    $("#editor-error").hidden = !message;
    $("#editor-error").textContent = message;
    title.setAttribute("aria-invalid", String(Boolean(message)));
  }

  function values() {
    const result = session.literal ? null : parsed();
    const date = inputs.date.value || (inputs.time.value ? toISO(new Date()) : "");
    const reminder = inputs.reminder.value;
    return {
      title: result ? result.title : title.value,
      notes: notes.value,
      due: date ? { date, time: inputs.time.value || null } : null,
      priority: Number(inputs.priority.value),
      project: inputs.project.value,
      projectId: null,
      reminder: reminder === "" ? null : reminder === "none" ? "none" : Number(reminder),
    };
  }

  function save() {
    const fields = values();
    if (!fields.title.trim()) {
      showError("Give the task a name.");
      title.focus();
      return;
    }
    if (fields.project.trim().toLowerCase() === "inbox") fields.project = "";
    try {
      const change = session.id ? store.update(session.id, fields) : store.add(fields);
      const extra = session.pending.length ? store.addSubtasks(change.task.id, session.pending) : null;
      toast(session.id ? "Changes saved" : `Added to ${projectName(change.task.projectId) || "Inbox"}`, {
        undo: () => {
          extra?.undo();
          change.undo();
        },
      });
      closeDialog(dialog);
    } catch (error) {
      showError(error.message);
    }
  }

  function requestClose() {
    if (session && snapshot() !== session.initial) openDialog(confirm);
    else closeDialog(dialog);
  }

  wireDialog(dialog, requestClose);
  wireDialog(confirm);
  $("#confirm-discard").addEventListener("click", async () => {
    await closeDialog(confirm, { restore: false });
    closeDialog(dialog);
  });

  form.addEventListener("submit", (event) => {
    event.preventDefault();
    save();
  });
  form.addEventListener("keydown", (event) => {
    if (event.key === "Enter" && (event.metaKey || event.ctrlKey)) {
      event.preventDefault();
      save();
    }
  });
  title.addEventListener("input", () => {
    showError("");
    applyParse();
  });
  FIELDS.forEach((name) => {
    inputs[name].setAttribute("data-field", LABELS[name]);
    inputs[name].addEventListener("input", () => session.touched.add(name));
  });
  dialog.querySelectorAll("[data-assist]").forEach((node) => {
    node.addEventListener("click", () => assist(node.dataset.assist));
  });
  $("#assist-setup").addEventListener("click", (event) => openSettings(event.currentTarget));
  $("#task-delete").addEventListener("click", async () => {
    const change = store.remove(session.id);
    await closeDialog(dialog);
    toast("Task deleted", { undo: change.undo });
  });

  return function open({ id = null, date = "", project = "", opener } = {}) {
    if (dialog.open) return;
    const task = id ? store.get(id) : null;
    if (id && !task) return toast("That task no longer exists.");
    session = {
      id,
      literal: Boolean(task),
      ignore: new Set(),
      touched: new Set(),
      pending: [],
      defaults: { date, project },
    };
    form.reset();
    showError("");
    hideAssist();
    $("#project-options").replaceChildren(...store.projects().map((p) => h("option", { value: p.name })));
    $("#editor-heading").textContent = task ? "Edit task" : "Add task";
    $("#task-save").textContent = task ? "Save changes" : "Add task";
    $("#task-delete").hidden = !task;
    $("#quick-hint").hidden = Boolean(task);
    dialog.classList.toggle("quick", !task);
    title.value = task?.title || "";
    notes.value = task?.notes || "";
    if (task) {
      setField("date", task.due?.date || "");
      setField("time", task.due?.time || "");
      setField("priority", String(task.priority));
      setField("project", projectName(task.projectId));
      setField("reminder", task.reminder === null ? "" : String(task.reminder));
      $("#token-chips").replaceChildren();
    } else {
      applyParse();
    }
    renderSubtasks();
    session.initial = snapshot();
    openDialog(dialog, { opener, focus: title });
  };
}
