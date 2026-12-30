// Pieces shared by the saved-portfolio screens.
import { $, h } from "./dom.js";
import { closeDialog, openDialog } from "./layers.js";

export const OFFLINE = "Divvy is not answering on this computer. Check it is still running, then try again.";

/** POST JSON to the local server. Failures carry the server's status and row errors. */
export async function post(path, body) {
  let response;
  let payload;
  try {
    response = await fetch(path, {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify(body),
    });
    payload = await response.json();
  } catch {
    throw Object.assign(new Error(OFFLINE), { offline: true, errors: [] });
  }
  if (!response.ok) {
    throw Object.assign(new Error(payload.error || "The request failed"), {
      status: response.status,
      errors: payload.errors || [],
    });
  }
  return payload;
}

export const button = (label, onclick, extra = {}) =>
  h("button", { type: "button", class: "button small", onclick, ...extra }, label);

export const tag = (text, tone = "ok") => h("span", { class: `tag ${tone}` }, text);
export const note = (text) => h("p", { class: "note" }, text);
export const empty = (text) => h("p", { class: "preview-empty" }, text);
export const heading = (text) => h("h2", {}, text);
export const field = (label, control) => h("label", { class: "field" }, label, control);

export function select(id, options, value, onchange) {
  const element = h(
    "select",
    { id, onchange: (event) => onchange(event.target.value) },
    ...options.map(([key, label]) => h("option", { value: key }, label)),
  );
  element.value = value;
  return element;
}

export function input(id, value, onchange, extra = {}) {
  return h("input", {
    id,
    value,
    autocomplete: "off",
    oninput: (event) => onchange(event.target.value),
    ...extra,
  });
}

/** A file input that remembers what was read, since the screen redraws. */
export function fileField(id, label, chosen, onread, { accept, binary = false } = {}) {
  const control = h("input", {
    id,
    type: "file",
    accept,
    class: "visually-hidden",
    "aria-label": label,
    onchange: async (event) => {
      const file = event.target.files[0];
      if (!file) return;
      onread({ name: file.name, content: binary ? await base64(file) : await file.text() });
    },
  });
  return h(
    "div",
    { class: "file-field" },
    h("span", { class: "file-title" }, label),
    h(
      "div",
      { class: "file-row" },
      h("label", { class: "button file-label" }, h("span", {}, "Choose file"), control),
      h("span", { class: "note" }, chosen ? `Selected: ${chosen.name}` : "No file chosen"),
    ),
  );
}

function base64(file) {
  return new Promise((resolve, reject) => {
    const reader = new FileReader();
    reader.onload = () => resolve(reader.result.slice(reader.result.indexOf(",") + 1));
    reader.onerror = () => reject(reader.error);
    reader.readAsDataURL(file);
  });
}

/** A table that turns into labelled cards on narrow screens. */
export function table(label, columns, rows) {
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

export function figures(items) {
  return h(
    "dl",
    { class: "figures" },
    ...items.map(([name, value]) => h("div", {}, h("dt", {}, name), h("dd", {}, value))),
  );
}

export function errorBox(error) {
  return h(
    "div",
    { class: "status error", role: "alert" },
    h("p", {}, `Error: ${error.message}`),
    error.errors?.length ? h("ul", {}, ...error.errors.map((item) => h("li", {}, item.message))) : null,
  );
}

/** Show what is about to change and wait for the user to commit or back out. */
export function review({ title, lines, confirm, ask, apply, note: text }) {
  const dialog = $("#review-dialog");
  const error = h("p", { class: "form-error", role: "alert", hidden: true });
  const control = ask && h("input", { id: "review-input", autocomplete: "off", value: ask.value || "", type: ask.type || "text" });
  dialog.replaceChildren(
    h(
      "form",
      {
        novalidate: true,
        onsubmit: (event) => {
          event.preventDefault();
          if (control && !ask.valid(control.value.trim())) {
            error.textContent = ask.hint;
            error.hidden = false;
            control.focus();
            return;
          }
          closeDialog(dialog, { restore: false });
          apply(control?.value.trim());
        },
      },
      h("h2", { id: "review-heading" }, title),
      text && h("p", { class: "note" }, text),
      h("dl", { class: "review-lines" }, ...lines.map(([name, value]) => h("div", {}, h("dt", {}, name), h("dd", {}, value)))),
      control && h("label", { class: "field" }, ask.label, control),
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
  openDialog(dialog, { focus: control || dialog.querySelector("[data-close]") });
}
