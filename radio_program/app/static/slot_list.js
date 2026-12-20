import { clearEl, el, formatHHMM } from "./dom.js";
import { t, weekdayLabels } from "./i18n.js";
import { addIcon, deleteIcon, editIcon } from "./icons_actions.js";

function slotSortCmp(a, b) {
  if (a.slot.start_minute !== b.slot.start_minute) {
    return a.slot.start_minute - b.slot.start_minute;
  }
  if (a.slot.end_minute !== b.slot.end_minute) {
    return a.slot.end_minute - b.slot.end_minute;
  }
  const na = (a.slot.name || "").toLowerCase();
  const nb = (b.slot.name || "").toLowerCase();
  if (na !== nb) {
    return na < nb ? -1 : 1;
  }
  return a.index - b.index;
}

export function sortSlotsWithIndex(slots) {
  return (slots || [])
    .map((slot, index) => ({ slot, index }))
    .sort(slotSortCmp);
}

function formatWeekdays(days) {
  const sorted = [...(days || [])].sort((a, b) => a - b);
  if (sorted.length === 7) {
    return t("days_daily");
  }
  const labels = weekdayLabels();
  return sorted.map((d) => labels[d] ?? String(d)).join(", ");
}

function formatHourlyBadge(slot) {
  if (!slot.repeat_hourly) {
    return null;
  }
  if (slot.repeat_until_minute != null) {
    return t("window_hourly_until", {
      until: formatHHMM(slot.repeat_until_minute),
    });
  }
  return t("window_hourly");
}

function resolveSourcesText(slot, srcMap) {
  return (slot.source_ids || []).map((id) => srcMap.get(id) || id).join(", ");
}

function renderSlotCard(entry, srcMap, opts) {
  const { slot, index } = entry;
  const startStr = formatHHMM(slot.start_minute);
  const endStr = formatHHMM(slot.end_minute);
  const hourly = formatHourlyBadge(slot);
  const modeKey = slot.selection_mode === "random"
    ? "mode_random"
    : "mode_queue";
  const metaParts = [formatWeekdays(slot.weekdays), t(modeKey)];
  const srcText = resolveSourcesText(slot, srcMap);
  const cls = slot.enabled ? "slot-card" : "slot-card slot-card-disabled";
  return el("article", {
    className: cls,
    onClick: () => opts.onSelectSlot(index),
  }, [
    el("div", { className: "slot-card-head" }, [
      el("div", { className: "row" }, [
        el("span", {
          className: "slot-time-badge",
          text: `${startStr}–${endStr}`,
        }),
        el("strong", { text: slot.name }),
        hourly ? el("span", { className: "badge", text: hourly }) : null,
        slot.soft_end
          ? el("span", { className: "badge", text: t("slot_soft_end_badge") })
          : null,
        slot.enabled
          ? null
          : el("span", {
              className: "badge badge-warn",
              text: t("slot_disabled_badge"),
            }),
      ]),
      el("div", { className: "row" }, [
        el(
          "button",
          {
            className: "header-icon-btn",
            title: t("edit"),
            "aria-label": t("edit"),
            onClick: (e) => {
              e.stopPropagation();
              opts.onSelectSlot(index);
            },
          },
          [editIcon()]
        ),
        el(
          "button",
          {
            className: "header-icon-btn btn-danger",
            title: t("delete"),
            "aria-label": t("delete"),
            onClick: (e) => {
              e.stopPropagation();
              opts.onDeleteSlot(index);
            },
          },
          [deleteIcon()]
        ),
      ]),
    ]),
    el("div", {
      className: "slot-card-meta muted",
      text: `${metaParts.join(" · ")}${srcText ? ` · ${srcText}` : ""}`,
    }),
  ]);
}

export function renderSlotList(root, opts) {
  clearEl(root);
  const srcMap = new Map((opts.sources || []).map((s) => [s.id, s.name]));
  const header = el("div", { className: "toolbar" }, [
    el("div", { className: "row slot-list-meta" }, [
      el("h3", { text: t("schedule_heading") }),
      el("span", {
        className: "badge default-pill",
        text: t("default_lane", { name: opts.defaultSourceName }),
      }),
    ]),
    el(
      "button",
      {
        className: "header-icon-btn btn-primary",
        title: t("add_slot"),
        "aria-label": t("add_slot"),
        onClick: () => opts.onCreateSlot(480),
      },
      [addIcon()]
    ),
  ]);
  root.appendChild(header);
  const sorted = sortSlotsWithIndex(opts.slots);
  if (!sorted.length) {
    root.appendChild(
      el("div", { className: "muted", text: t("no_slots_hint") })
    );
    return;
  }
  const listEl = el(
    "div",
    { className: "slot-list" },
    sorted.map((entry) => renderSlotCard(entry, srcMap, opts))
  );
  root.appendChild(listEl);
}
