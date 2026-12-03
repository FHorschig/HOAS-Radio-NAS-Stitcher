import { DE } from "./i18n_de.js";
import { EN } from "./i18n_en.js";

export const TRANSLATIONS = { de: DE, en: EN };
const STORAGE_KEY = "radio_program_lang";

let currentLang = loadInitialLang();

function loadInitialLang() {
  try {
    const saved = window.localStorage.getItem(STORAGE_KEY);
    return saved === "en" ? "en" : "de";
  } catch {
    return "de";
  }
}

export function getLang() {
  return currentLang;
}

export function setLang(lang) {
  const normalized = lang === "en" ? "en" : "de";
  currentLang = normalized;
  document.documentElement.lang = normalized;
  document.title = t("app_title");
  try {
    window.localStorage.setItem(STORAGE_KEY, normalized);
  } catch {
    // Ignore storage unavailability in sandboxed contexts.
  }
}

export function t(key, vars = {}) {
  const dict = TRANSLATIONS[currentLang] || DE;
  let template = dict[key] ?? DE[key] ?? key;
  if (typeof template !== "string") {
    return template;
  }
  for (const [k, v] of Object.entries(vars)) {
    template = template.replaceAll(`{${k}}`, String(v ?? ""));
  }
  return template;
}

export function weekdayLabels() {
  return (TRANSLATIONS[currentLang] || DE).weekdays;
}

export function formatError(code, detail = "") {
  const key = `err_${code}`;
  const dict = TRANSLATIONS[currentLang] || DE;
  const base = dict[key] || DE[key] || code || t("err_internal_error");
  return detail ? `${base} (${detail})` : base;
}

export function formatNote(code) {
  if (!code) {
    return "";
  }
  const key = `note_${code}`;
  const dict = TRANSLATIONS[currentLang] || DE;
  return dict[key] || DE[key] || code;
}

export function formatTestPreview(res) {
  if (!res.ok) {
    return formatError(res.code, res.detail || "");
  }
  const p = res.preview || {};
  if (res.code === "test_ok_files") {
    return t("preview_files", { count: p.file_count ?? 0 });
  }
  if (res.code === "test_ok_radio") {
    return t("preview_radio");
  }
  if (res.code === "test_ok_podcast" && p.next_episode) {
    const rawDate = p.next_episode.published_at || "–";
    const date = rawDate.slice(0, 10);
    return t("preview_podcast", {
      count: p.matched_episodes ?? 0,
      title: p.next_episode.title,
      date,
    });
  }
  return t("preview_podcast_empty");
}
