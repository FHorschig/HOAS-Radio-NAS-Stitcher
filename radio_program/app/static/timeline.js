import { clearEl, el, formatHHMM } from "./dom.js";
import { t } from "./i18n.js";
import { clampSlotRange, expandTimelineItems } from "./timeline_layout.js";

const COMPACT_PX_HR = 60;
const DETAIL_PX_HR = 180;

export function renderTimeline(root, opts) {
  clearEl(root);
  const pxPerHr = opts.detailed ? DETAIL_PX_HR : COMPACT_PX_HR;
  const pxPerMin = pxPerHr / 60;
  const totalHeight = pxPerHr * 24;
  const hoursCol = buildHoursColumn(pxPerHr, totalHeight);
  const lane = buildTimelineLane(opts, pxPerHr, pxPerMin, totalHeight);
  const canvas = el("div", { className: "timeline-canvas" }, [hoursCol, lane]);
  const scroller = el("div", { className: "timeline-scroll" }, [canvas]);
  root.appendChild(buildTimelineToolbar(opts));
  root.appendChild(scroller);
}

function buildTimelineToolbar(opts) {
  return el("div", { className: "toolbar" }, [
    el("strong", { text: t("schedule_heading") }),
    el("div", { className: "row" }, [
      el("button", {
        className: opts.detailed ? "" : "btn-active",
        text: t("zoom_compact"),
        onClick: () => opts.onZoom(false),
      }),
      el("button", {
        className: opts.detailed ? "btn-active" : "",
        text: t("zoom_detail"),
        onClick: () => opts.onZoom(true),
      }),
      el("button", {
        className: "btn-primary",
        text: t("add_slot"),
        onClick: () => opts.onCreateSlot(480),
      }),
    ]),
  ]);
}

function buildHoursColumn(pxPerHr, totalHeight) {
  const labels = [];
  for (let h = 0; h <= 24; h += 1) {
    const lbl = el("div", {
      className: "hour-label",
      text: `${String(h).padStart(2, "0")}:00`,
    });
    lbl.style.top = `${h * pxPerHr}px`;
    labels.push(lbl);
  }
  const col = el("div", { className: "timeline-hours" }, labels);
  col.style.height = `${totalHeight}px`;
  return col;
}

function buildTimelineLane(opts, pxPerHr, pxPerMin, totalHeight) {
  const lane = el("div", { className: "timeline-lane" }, [
    el("div", {
      className: "lane-default-tag",
      text: t("default_lane", { name: opts.defaultSourceName }),
    }),
  ]);
  lane.style.height = `${totalHeight}px`;
  lane.style.setProperty("--hour-px", `${pxPerHr}px`);
  lane.addEventListener("click", (evt) => {
    if (evt.target !== lane) {
      return;
    }
    const rect = lane.getBoundingClientRect();
    const rawMin = (evt.clientY - rect.top) / pxPerMin;
    const snap = opts.detailed ? 1 : 5;
    const snapped = Math.floor(rawMin / snap) * snap;
    opts.onCreateSlot(Math.max(0, Math.min(1425, snapped)));
  });
  const items = expandTimelineItems(opts.slots);
  items.forEach((item) => {
    lane.appendChild(renderSlotChip(item, opts, pxPerMin));
  });
  return lane;
}

function renderSlotChip(item, opts, pxPerMin) {
  const cls = [
    "slot-chip",
    item.hourly ? "slot-hourly" : "",
    item.slot.enabled ? "" : "slot-disabled",
  ].join(" ");
  const prefix = item.hourly ? "↻ " : "";
  const rangeTxt = `${formatHHMM(item.start)}–${formatHHMM(item.end)}`;
  const topHandle = el("div", { className: "slot-handle slot-handle-top" });
  const botHandle = el("div", { className: "slot-handle slot-handle-bottom" });
  const chip = el("div", { className: cls }, [
    topHandle,
    el("div", { text: `${prefix}${item.slot.name} (${rangeTxt})` }),
    botHandle,
  ]);
  positionChip(chip, item, pxPerMin);
  bindPointerDrag(chip, item, opts, pxPerMin);
  return chip;
}

function positionChip(chip, item, pxPerMin) {
  const widthPct = 100 / item.colCount;
  chip.style.top = `${item.start * pxPerMin}px`;
  chip.style.height = `${Math.max(24, (item.end - item.start) * pxPerMin)}px`;
  chip.style.left = `calc(${item.col * widthPct}% + 4px)`;
  chip.style.width = `calc(${widthPct}% - 8px)`;
}

function bindPointerDrag(chip, item, opts, pxPerMin) {
  chip.addEventListener("pointerdown", (evt) => {
    evt.stopPropagation();
    const mode = detectDragMode(evt.target);
    const startY = evt.clientY;
    const origStart = item.slot.start_minute;
    const origEnd = item.slot.end_minute;
    let moved = false;
    chip.setPointerCapture(evt.pointerId);
    const onMove = (me) => {
      const dy = me.clientY - startY;
      if (Math.abs(dy) > 4) {
        moved = true;
      }
      if (!moved) {
        return;
      }
      const delta = snapMinutes(dy / pxPerMin, opts.detailed);
      const next = computeDraggedRange(
        mode,
        item.slot,
        origStart,
        origEnd,
        delta
      );
      opts.onUpdateSlotTime(item.slotIndex, next.start_minute, next.end_minute);
    };
    const onUp = () => {
      chip.removeEventListener("pointermove", onMove);
      chip.removeEventListener("pointerup", onUp);
      if (!moved) {
        opts.onSelectSlot(item.slotIndex);
      } else {
        opts.onFinishDrag();
      }
    };
    chip.addEventListener("pointermove", onMove);
    chip.addEventListener("pointerup", onUp);
  });
}

function detectDragMode(target) {
  if (target.classList.contains("slot-handle-top")) {
    return "top";
  }
  if (target.classList.contains("slot-handle-bottom")) {
    return "bottom";
  }
  return "move";
}

function snapMinutes(rawDelta, detailed) {
  const step = detailed ? 1 : 5;
  return Math.round(rawDelta / step) * step;
}

function computeDraggedRange(mode, slot, origStart, origEnd, delta) {
  const dur = origEnd - origStart;
  if (mode === "top") {
    return clampSlotRange(slot, origStart + delta, origEnd);
  }
  if (mode === "bottom") {
    return clampSlotRange(slot, origStart, origEnd + delta);
  }
  if (slot.repeat_hourly) {
    const startInHr = Math.max(0, Math.min(60 - dur, (origStart % 60) + delta));
    return { start_minute: startInHr, end_minute: startInHr + dur };
  }
  const s = Math.max(0, Math.min(1440 - dur, origStart + delta));
  return { start_minute: s, end_minute: s + dur };
}
