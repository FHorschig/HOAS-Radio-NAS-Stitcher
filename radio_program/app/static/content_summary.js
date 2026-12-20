import { t } from "./i18n.js";

export function isContentItem(src) {
  return Boolean(src?.parent_source_id);
}

export function rootSourcesOnly(sources) {
  return (sources || []).filter((s) => !s.parent_source_id);
}

export function contentItemsOnly(sources) {
  return (sources || []).filter((s) => Boolean(s.parent_source_id));
}

export function countChildContents(sources, parentId) {
  return (sources || []).filter((s) => s.parent_source_id === parentId).length;
}

export function formatMin(min) {
  const safe = Math.max(0, Math.min(1440, Number(min) || 0));
  const h = Math.floor(safe / 60);
  const m = safe % 60;
  return `${String(h).padStart(2, "0")}:${String(m).padStart(2, "0")}`;
}

export function parseMin(raw) {
  const m = /^(\d{1,2}):(\d{2})$/.exec((raw || "").trim());
  if (!m) {
    return null;
  }
  const hh = Number(m[1]);
  const mm = Number(m[2]);
  if (hh === 24 && mm === 0) {
    return 1440;
  }
  if (hh < 0 || hh > 23 || mm < 0 || mm > 59) {
    return null;
  }
  return hh * 60 + mm;
}

function formatWeekdaysShort(days) {
  const sorted = [...(days || [])].sort((a, b) => a - b);
  if (sorted.length === 7) {
    return t("days_daily");
  }
  const names = t("weekdays");
  if (sorted.length === 5 && sorted[0] === 0 && sorted[4] === 4) {
    return `${names[0]}–${names[4]}`;
  }
  return sorted.map((d) => names[d] || "").join(",");
}

export function formatRadioWindowSummary(win) {
  if (!win) {
    return t("radio_window_always");
  }
  const range = `${formatMin(win.start_minute)}–${formatMin(win.end_minute)}`;
  const parts = [range];
  if (win.repeat_hourly) {
    parts.push(
      win.repeat_until_minute != null
        ? t("window_hourly_until", {
            until: formatMin(win.repeat_until_minute),
          })
        : t("window_hourly")
    );
  }
  parts.push(formatWeekdaysShort(win.weekdays));
  return parts.join(" · ");
}

export function formatContentSummary(item, srcMap) {
  const parent = srcMap?.get(item.parent_source_id);
  const pName = parent ? parent.name : item.parent_source_id || "";
  const cfg = item.content_config || {};
  let detail = "";
  if (item.type === "radio") {
    detail = formatRadioWindowSummary(cfg.radio_window);
  } else if (item.type === "podcast") {
    if (cfg.podcast_mode === "episodes") {
      detail = t("content_eps_count", {
        count: (cfg.episode_guids || []).length,
      });
    } else {
      detail = ageFilterLabel(item.podcast_age_filter);
    }
    if (cfg.precache_episodes) {
      detail = `${detail} · ${t("precache_badge")}`;
    }
  } else {
    detail = t("content_music_summary", {
      dirs: (cfg.selected_dirs || []).length,
      files: (cfg.selected_files || []).length,
    });
  }
  return pName ? `${pName} · ${detail}` : detail;
}

export function ageFilterLabel(val) {
  const map = {
    today: "filter_today",
    this_week: "filter_week",
    this_month: "filter_month",
    this_year: "filter_year",
    all: "filter_all",
  };
  return t(map[val] || "filter_all");
}

export function buildQuickSlotFromContent(content, sortOrder = 0) {
  const w = content.content_config?.radio_window;
  const start = w ? w.start_minute : 420;
  const end = w ? w.end_minute : 430;
  return {
    id: null,
    name: content.name,
    enabled: true,
    selection_mode: "queue",
    start_minute: start,
    end_minute: end > start ? end : Math.min(1440, start + 10),
    repeat_hourly: Boolean(w?.repeat_hourly),
    repeat_until_minute: w?.repeat_hourly
      ? (w.repeat_until_minute ?? null)
      : null,
    weekdays: w?.weekdays?.length ? [...w.weekdays] : [0, 1, 2, 3, 4, 5, 6],
    soft_end: true,
    source_fill_modes:
      content.type === "podcast" ? { [content.id]: "next_source" } : {},
    sort_order: sortOrder,
    source_ids: [content.id],
  };
}

function clampPickerMin(m) {
  return formatMin(Math.max(0, Math.min(1439, m)));
}

export function initContentDraft(item, defaultParentId) {
  const cfg = item?.content_config || {};
  const win = cfg.radio_window || null;
  return {
    name: item?.name || "",
    parent_source_id: item?.parent_source_id || defaultParentId || "",
    podcast_order: item?.podcast_order || "newest_first",
    podcast_age_filter: item?.podcast_age_filter || "today",
    hasWindow: Boolean(win),
    startText: clampPickerMin(win ? win.start_minute : 420),
    endText: formatMin(win ? win.end_minute : 430),
    repeat_hourly: Boolean(win?.repeat_hourly),
    repeatUntilText:
      win?.repeat_until_minute != null
        ? formatMin(win.repeat_until_minute)
        : "",
    weekdays: win?.weekdays?.length
      ? [...win.weekdays]
      : [0, 1, 2, 3, 4, 5, 6],
    podcast_mode: cfg.podcast_mode || "filter",
    episode_guids: [...(cfg.episode_guids || [])],
    precache_episodes: Boolean(cfg.precache_episodes),
    selected_dirs: [...(cfg.selected_dirs || [])],
    selected_files: [...(cfg.selected_files || [])],
    excluded_files: [...(cfg.excluded_files || [])],
  };
}

export function contentDraftSnapshot(d) {
  if (!d) {
    return "";
  }
  return JSON.stringify({
    name: d.name ?? "",
    parent_source_id: d.parent_source_id ?? "",
    podcast_order: d.podcast_order || "newest_first",
    podcast_age_filter: d.podcast_age_filter || "all",
    hasWindow: Boolean(d.hasWindow),
    startText: d.startText ?? "",
    endText: d.endText ?? "",
    repeat_hourly: Boolean(d.repeat_hourly),
    repeatUntilText: d.repeatUntilText ?? "",
    weekdays: [...(d.weekdays || [])].sort((a, b) => a - b),
    podcast_mode: d.podcast_mode || "filter",
    episode_guids: [...(d.episode_guids || [])].sort(),
    precache_episodes: Boolean(d.precache_episodes),
    selected_dirs: [...(d.selected_dirs || [])].sort(),
    selected_files: [...(d.selected_files || [])].sort(),
    excluded_files: [...(d.excluded_files || [])].sort(),
  });
}
