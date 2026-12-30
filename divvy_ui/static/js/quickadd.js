// Natural language quick add. Pure functions: no DOM, no storage.

const WEEKDAYS = ["sunday", "monday", "tuesday", "wednesday", "thursday", "friday", "saturday"];
const MONTHS = ["jan", "feb", "mar", "apr", "may", "jun", "jul", "aug", "sep", "oct", "nov", "dec"];
const MONTH =
  "(jan(?:uary)?|feb(?:ruary)?|mar(?:ch)?|apr(?:il)?|may|june?|july?|aug(?:ust)?|sep(?:t(?:ember)?)?|oct(?:ober)?|nov(?:ember)?|dec(?:ember)?)";

export function toISO(date) {
  const pad = (n) => String(n).padStart(2, "0");
  return `${date.getFullYear()}-${pad(date.getMonth() + 1)}-${pad(date.getDate())}`;
}

export function addDays(date, days) {
  return new Date(date.getFullYear(), date.getMonth(), date.getDate() + days);
}

function addMonths(date, months) {
  const first = new Date(date.getFullYear(), date.getMonth() + months, 1);
  const last = new Date(first.getFullYear(), first.getMonth() + 1, 0).getDate();
  return new Date(first.getFullYear(), first.getMonth(), Math.min(date.getDate(), last));
}

function calendarDate(year, month, day) {
  const date = new Date(year, month, day);
  return date.getMonth() === month && date.getDate() === day ? date : null;
}

/** The next time this day and month happens, today included. */
function upcoming(now, month, day, year) {
  if (year) return calendarDate(Number(year), month, day);
  const thisYear = calendarDate(now.getFullYear(), month, day);
  if (thisYear && thisYear >= addDays(now, 0)) return thisYear;
  return calendarDate(now.getFullYear() + 1, month, day);
}

function weekday(now, name) {
  const target = WEEKDAYS.findIndex((day) => day.startsWith(name.toLowerCase().slice(0, 3)));
  return addDays(now, (target - now.getDay() + 7) % 7 || 7);
}

const monthIndex = (name) => MONTHS.indexOf(name.toLowerCase().slice(0, 3));

// Each rule is [pattern, resolver]. A resolver returning null leaves the text alone.
const DATE_RULES = [
  ["(\\d{4})-(\\d{2})-(\\d{2})", (m, now) => calendarDate(+m[1], m[2] - 1, +m[3])],
  ["today", (m, now) => addDays(now, 0)],
  ["tomorrow|tmr", (m, now) => addDays(now, 1)],
  ["next week", (m, now) => weekday(now, "monday")],
  [
    "in (\\d{1,3}) (day|week|month)s?",
    (m, now) => {
      const count = Number(m[1]);
      const unit = m[2].toLowerCase();
      if (unit === "month") return addMonths(now, count);
      return addDays(now, unit === "week" ? count * 7 : count);
    },
  ],
  // Short day names need "on" or "next": "sat exam" and "sun screen" are not dates.
  ["(?:on |next )(mon|tue|wed|thu|fri|sat|sun)", (m, now) => weekday(now, m[1])],
  [`(?:on |next )?(${WEEKDAYS.join("|")})`, (m, now) => weekday(now, m[1])],
  [
    `(?:on )?(\\d{1,2})(?:st|nd|rd|th)? ${MONTH}(?: (\\d{4}))?`,
    (m, now) => upcoming(now, monthIndex(m[2]), +m[1], m[3]),
  ],
  [
    `(?:on )?${MONTH} (\\d{1,2})(?:st|nd|rd|th)?(?: (\\d{4}))?`,
    (m, now) => upcoming(now, monthIndex(m[1]), +m[2], m[3]),
  ],
  // Day/month, as written in Australia.
  ["(?:on )?(\\d{1,2})/(\\d{1,2})(?:/(\\d{4}))?", (m, now) => upcoming(now, m[2] - 1, +m[1], m[3])],
];

function clock(hour, minute) {
  if (hour > 23 || minute > 59) return null;
  return `${String(hour).padStart(2, "0")}:${String(minute).padStart(2, "0")}`;
}

const TIME_RULES = [
  ["(?:at )?noon", () => "12:00"],
  [
    "(?:at )?(\\d{1,2})(?::(\\d{2}))? ?(am|pm)",
    (m) => {
      const hour = Number(m[1]);
      if (hour < 1 || hour > 12) return null;
      return clock((hour % 12) + (m[3].toLowerCase() === "pm" ? 12 : 0), Number(m[2] || 0));
    },
  ],
  ["(?:at )?(\\d{1,2}):(\\d{2})", (m) => clock(Number(m[1]), Number(m[2]))],
];

const REMINDER_UNITS = { m: 1, h: 60, d: 1440 };
const OTHER_RULES = {
  priority: [["p([1-4])", (m) => Number(m[1])]],
  project: [["#([\\p{L}\\p{N}_-]{1,40})", (m) => m[1]]],
  reminder: [
    ["!(\\d{1,4}) ?(m|h|d)(?:in)?", (m) => Number(m[1]) * REMINDER_UNITS[m[2].toLowerCase()]],
    ["!0", () => 0],
  ],
};

function firstMatch(text, rules, now, ignore, taken) {
  for (const [pattern, resolve] of rules) {
    const regex = new RegExp(`(?<=^|\\s)(?:${pattern})(?=$|\\s|[,;.](?:\\s|$))`, "giu");
    for (const match of text.matchAll(regex)) {
      const start = match.index;
      const end = start + match[0].length;
      if (ignore.has(match[0].toLowerCase())) continue;
      if (taken.some((t) => start < t.end && end > t.start)) continue;
      const value = resolve(match, now);
      if (value === null) continue;
      return { start, end, text: match[0], value };
    }
  }
  return null;
}

export function parseQuickAdd(input, { now = new Date(), ignore = new Set() } = {}) {
  const taken = [];
  const found = {};
  const groups = { date: DATE_RULES, time: TIME_RULES, ...OTHER_RULES };
  for (const [type, rules] of Object.entries(groups)) {
    const match = firstMatch(input, rules, now, ignore, taken);
    if (!match) continue;
    taken.push(match);
    found[type] = { type, ...match };
  }

  let title = input;
  for (const span of [...taken].sort((a, b) => b.start - a.start)) {
    title = title.slice(0, span.start) + title.slice(span.end);
  }
  title = title.replace(/\s+/g, " ").trim();

  const time = found.time ? found.time.value : null;
  let date = found.date ? toISO(found.date.value) : null;
  if (!date && time) {
    const [hour, minute] = time.split(":").map(Number);
    const passed = hour * 60 + minute <= now.getHours() * 60 + now.getMinutes();
    date = toISO(addDays(now, passed ? 1 : 0));
  }
  return {
    title,
    due: date ? { date, time } : null,
    priority: found.priority ? found.priority.value : 4,
    project: found.project ? found.project.value : null,
    reminder: found.reminder ? found.reminder.value : null,
    tokens: Object.values(found).sort((a, b) => a.start - b.start),
  };
}
