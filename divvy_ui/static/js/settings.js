// Preferences and the settings sheet: reminders, local AI, keyboard.
import { $, h } from "./dom.js";
import { aiStatus } from "./ai.js";
import { openDialog, toast, wireDialog } from "./layers.js";
import { notificationState } from "./reminders.js";

export const SETTINGS_KEY = "divvy.settings.v1";
const DEFAULTS = {
  notify: false,
  lead: 0,
  dayTime: "09:00",
  shortcuts: true,
  railCollapsed: false,
  ai: { provider: "ollama", port: null, model: "" },
};

export function createSettings(storage) {
  let current = DEFAULTS;
  const load = () => {
    try {
      const saved = JSON.parse(storage?.getItem(SETTINGS_KEY) || "{}");
      current = { ...DEFAULTS, ...saved, ai: { ...DEFAULTS.ai, ...saved.ai } };
    } catch {
      current = DEFAULTS;
    }
  };
  load();
  return {
    load,
    get: () => current,
    set(patch) {
      current = { ...current, ...patch, ai: { ...current.ai, ...patch.ai } };
      try {
        storage?.setItem(SETTINGS_KEY, JSON.stringify(current));
      } catch {
        toast("That setting could not be saved and will reset on reload.");
      }
    },
  };
}

const PORTS = { ollama: 11434, lmstudio: 1234 };

export function wireSettings(settings, { onChange }) {
  const dialog = $("#settings");
  wireDialog(dialog);

  function renderNotify() {
    const state = notificationState();
    const on = settings.get().notify && state === "granted";
    $("#notify-state").textContent = {
      unsupported: "This browser does not support desktop notifications. Reminders show inside divvy.",
      denied:
        "Notifications are blocked for this address. Allow them in your browser’s site settings, then return here. Until then, reminders show inside divvy.",
      default: "Desktop notifications are off. Your browser will ask for permission when you turn them on.",
      granted: on ? "Desktop notifications are on." : "Desktop notifications are off.",
    }[state];
    const toggle = $("#notify-toggle");
    toggle.textContent = on ? "Turn off desktop notifications" : "Turn on desktop notifications";
    toggle.disabled = state === "unsupported" || state === "denied";
  }

  $("#notify-toggle").addEventListener("click", async () => {
    if (settings.get().notify && notificationState() === "granted") {
      settings.set({ notify: false });
    } else {
      // Permission is only ever requested from this click.
      let permission = notificationState();
      if (permission === "default") permission = await Notification.requestPermission();
      settings.set({ notify: permission === "granted" });
    }
    renderNotify();
    onChange();
  });

  $("#notify-test").addEventListener("click", () => {
    if (settings.get().notify && notificationState() === "granted") {
      try {
        new Notification("divvy test reminder", { body: "Desktop notifications are working." });
        toast("Test notification sent. If nothing appeared, check your system’s notification settings.");
        return;
      } catch {
        toast("This browser refused the notification. Reminders will show inside divvy.");
        return;
      }
    }
    toast("Test reminder: this is how reminders appear inside divvy.");
  });

  $("#notify-lead").addEventListener("change", (event) => {
    const value = event.target.value;
    settings.set({ lead: value === "none" ? "none" : Number(value) });
    onChange();
  });
  $("#notify-day-time").addEventListener("change", (event) => {
    if (event.target.value) settings.set({ dayTime: event.target.value });
    onChange();
  });
  $("#single-keys").addEventListener("change", (event) => {
    settings.set({ shortcuts: event.target.checked });
  });

  function fillModels(models) {
    const chosen = settings.get().ai.model;
    const model = models.includes(chosen) ? chosen : models[0] || "";
    $("#ai-model").replaceChildren(...models.map((name) => h("option", { value: name }, name)));
    $("#ai-model").value = model;
    $("#ai-model").disabled = !models.length;
    return model;
  }

  async function check() {
    const state = $("#ai-state");
    state.textContent = "Checking…";
    $("#ai-check").disabled = true;
    try {
      const result = await aiStatus(settings.get().ai);
      const model = fillModels(result.models);
      settings.set({ ai: { model } });
      state.textContent = result.available ? "Connected. Local AI is ready." : result.reason;
    } catch (error) {
      fillModels([]);
      state.textContent = error.message;
    } finally {
      $("#ai-check").disabled = false;
    }
  }

  $("#ai-check").addEventListener("click", check);
  $("#ai-provider").addEventListener("change", (event) => {
    settings.set({ ai: { provider: event.target.value, port: null, model: "" } });
    renderAi();
  });
  $("#ai-port").addEventListener("change", (event) => {
    settings.set({ ai: { port: Number(event.target.value) || null, model: "" } });
    renderAi();
  });
  $("#ai-model").addEventListener("change", (event) => {
    settings.set({ ai: { model: event.target.value } });
  });

  function renderAi() {
    const ai = settings.get().ai;
    $("#ai-provider").value = ai.provider;
    $("#ai-port").value = ai.port || PORTS[ai.provider];
    fillModels(ai.model ? [ai.model] : []);
    $("#ai-state").textContent = ai.model ? `Using ${ai.model}.` : "Not set up. Check the connection to choose a model.";
  }

  return function open(opener) {
    const current = settings.get();
    $("#notify-lead").value = String(current.lead);
    $("#notify-day-time").value = current.dayTime;
    $("#single-keys").checked = current.shortcuts;
    renderNotify();
    renderAi();
    openDialog(dialog, { opener });
  };
}
