import { clearEl, el, formatHHMM } from "./dom.js";
import { t, weekdayLabels } from "./i18n.js";
import { startSlotDrag } from "./timeline_drag.js";
import {
  chooseColumnCount,
  expandTimelineItems,
  getTimelineBands,
  sliceItemsForBand,
} from "./timeline_layout.js";

const COMPACT_PX_HR = 60;
const DETAIL_PX_HR = 180;
let activeResizeObserver = null;

export function renderTimeline(root, opts) {
  if (activeResizeObserver) {
    activeResizeObserver.disconnect();
    activeResizeObserver = null;
  }
  clearEl(root);
  const colCount = chooseColumnCount(root.clientWidth || window.innerWidth);
  const pxPerHr = opts.detailed ? DETAIL_PX_HR : COMPACT_PX_HR;
  const pxPerMin = pxPerHr / 60;
  const lanes = buildGridAndLanes(root, opts, colCount, pxPerHr, pxPerMin);
  const uiState = { draggingSlotIndex: -1, suppressLaneClick: false };
  const redrawSlots = () => renderAllSlots(lanes, opts, pxPerMin, uiState);
  bindLaneClicks(lanes, opts, pxPerMin, uiState);
  redrawSlots();
  attachResizeWatcher(root, opts, colCount, uiState);
}

function buildGridAndLanes(root, opts, colCount, pxPerHr, pxPerMin) {
  const grid = el("div", { className: "timeline-grid" });
  grid.style.gridTemplateColumns = `repeat(${colCount}, minmax(0, 1fr))`;
  const lanes = getTimelineBands(colCount).map((band) => {
    const built = buildBandColumn(band, pxPerHr, pxPerMin);
    grid.appendChild(built.bandEl);
    return built.laneEntry;
  });
  root.appendChild(buildTimelineToolbar(opts));
  root.appendChild(el("div", { className: "timeline-scroll" }, [grid]));
  return lanes;
}

function buildTimelineToolbar(opts) {
  const defText = t("default_lane", { name: opts.defaultSourceName });
  return el("div", { className: "toolbar" }, [
    el("div", { className: "row timeline-meta" }, [
      el("strong", { text: t("schedule_heading") }),
      el("span", { className: "badge default-pill", text: defText }),
    ]),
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

function buildBandColumn(band, pxPerHr, pxPerMin) {
  const laneHeight = (band.end - band.start) * pxPerMin;
  const headerText = `${formatHHMM(band.start)} – ${formatHHMM(band.end)}`;
  const hoursCol = buildHoursColumn(band, pxPerHr, laneHeight);
  const slotsEl = el("div", { className: "lane-slots" });
  const lane = el("div", { className: "timeline-lane" }, [slotsEl]);
  lane.style.height = `${laneHeight}px`;
  lane.style.setProperty("--hour-px", `${pxPerHr}px`);
  const canvas = el("div", { className: "timeline-canvas" }, [hoursCol, lane]);
  const bandEl = el("div", { className: "timeline-band" }, [
    el("div", { className: "timeline-band-header", text: headerText }),
    canvas,
  ]);
  const laneEntry = { el: lane, slotsEl, start: band.start, end: band.end };
  return { bandEl, laneEntry };
}

function buildHoursColumn(band, pxPerHr, laneHeight) {
  const startHr = band.start / 60;
  const endHr = band.end / 60;
  const labels = [];
  for (let h = startHr; h <= endHr; h += 1) {
    const cls = ["hour-label"];
    if (h === startHr) {
      cls.push("hour-label-first");
    } else if (h === endHr) {
      cls.push("hour-label-last");
    }
    const lbl = el("div", {
      className: cls.join(" "),
      text: `${String(h).padStart(2, "0")}:00`,
    });
    lbl.style.top = `${(h - startHr) * pxPerHr}px`;
    labels.push(lbl);
  }
  const col = el("div", { className: "timeline-hours" }, labels);
  col.style.height = `${laneHeight}px`;
  return col;
}

function bindLaneClicks(lanes, opts, pxPerMin, uiState) {
  const step = opts.detailed ? 1 : 5;
  for (const laneEntry of lanes) {
    laneEntry.el.addEventListener("click", (evt) => {
      if (uiState.suppressLaneClick || evt.target !== laneEntry.el) {
        return;
      }
      const rect = laneEntry.el.getBoundingClientRect();
      const rawMin = laneEntry.start + (evt.clientY - rect.top) / pxPerMin;
      const snapped = Math.floor(rawMin / step) * step;
      const maxMin = Math.min(1439, laneEntry.end - 1);
      opts.onCreateSlot(Math.max(laneEntry.start, Math.min(maxMin, snapped)));
    });
  }
}

function renderAllSlots(lanes, opts, pxPerMin, uiState) {
  const items = expandTimelineItems(opts.slots);
  const redraw = () => renderAllSlots(lanes, opts, pxPerMin, uiState);
  for (const laneEntry of lanes) {
    clearEl(laneEntry.slotsEl);
    const segments = sliceItemsForBand(items, laneEntry);
    for (const seg of segments) {
      const chip = buildChip(
        seg,
        laneEntry,
        lanes,
        opts,
        pxPerMin,
        uiState,
        redraw
      );
      laneEntry.slotsEl.appendChild(chip);
    }
  }
}

function buildChip(seg, laneEntry, lanes, opts, pxPerMin, uiState, redraw) {
  const cls = chipClasses(seg, uiState);
  const prefix = seg.hourly ? "↻ " : "";
  const rangeTxt = `${formatHHMM(seg.start)}–${formatHHMM(seg.end)}`;
  const label = `${prefix}${seg.slot.name} (${rangeTxt})`;
  const topHandle = seg.continuesBefore
    ? null
    : el("div", { className: "slot-handle slot-handle-top" });
  const botHandle = seg.continuesAfter
    ? null
    : el("div", { className: "slot-handle slot-handle-bottom" });
  const chipAttrs = { className: cls, title: chipTip(seg, rangeTxt) };
  const chip = el("div", chipAttrs, [
    topHandle,
    el("div", { className: "slot-label", text: label }),
    botHandle,
  ]);
  positionChip(chip, seg, laneEntry.start, pxPerMin);
  chip.addEventListener("pointerdown", (evt) =>
    startSlotDrag(evt, {
      item: seg,
      lanes,
      pxPerMin,
      detailed: opts.detailed,
      onDragStart: (idx) => {
        uiState.draggingSlotIndex = idx;
        redraw();
      },
      onDragChange: (idx, startMin, endMin) => {
        opts.onUpdateSlotTime(idx, startMin, endMin);
        redraw();
      },
      onDragEnd: (_moved, isClick, idx) => {
        uiState.draggingSlotIndex = -1;
        uiState.suppressLaneClick = true;
        window.setTimeout(() => {
          uiState.suppressLaneClick = false;
        }, 0);
        redraw();
        if (isClick) {
          opts.onSelectSlot(idx);
        }
      },
    })
  );
  return chip;
}

function chipClasses(seg, uiState) {
  const cls = ["slot-chip"];
  if (seg.hourly) {
    cls.push("slot-hourly");
  }
  if (!seg.slot.enabled) {
    cls.push("slot-disabled");
  }
  if (seg.slotIndex === uiState.draggingSlotIndex) {
    cls.push("slot-dragging");
  }
  if (seg.continuesBefore) {
    cls.push("slot-cont-top");
  }
  if (seg.continuesAfter) {
    cls.push("slot-cont-bottom");
  }
  return cls.join(" ");
}

function chipTip(seg, rangeTxt) {
  const names = weekdayLabels();
  const days = (seg.slot.weekdays || []).map((d) => names[d] ?? d).join(", ");
  return `${seg.slot.name} (${rangeTxt})${days ? ` · ${days}` : ""}`;
}

function positionChip(chip, seg, bandStart, pxPerMin) {
  const widthPct = 100 / seg.colCount;
  const h = Math.max(22, (seg.segEnd - seg.segStart) * pxPerMin);
  chip.style.top = `${(seg.segStart - bandStart) * pxPerMin}px`;
  chip.style.height = `${h}px`;
  chip.style.left = `calc(${seg.col * widthPct}% + 3px)`;
  chip.style.width = `calc(${widthPct}% - 6px)`;
}

function attachResizeWatcher(root, opts, colCount, uiState) {
  if (typeof ResizeObserver === "undefined") {
    return;
  }
  activeResizeObserver = new ResizeObserver(() => {
    if (uiState.draggingSlotIndex !== -1) {
      return;
    }
    const nextCols = chooseColumnCount(root.clientWidth || window.innerWidth);
    if (nextCols !== colCount) {
      renderTimeline(root, opts);
    }
  });
  activeResizeObserver.observe(root);
}
