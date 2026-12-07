export function chooseColumnCount(width) {
  if (width >= 960) {
    return 4;
  }
  if (width >= 600) {
    return 2;
  }
  return 1;
}

export function getTimelineBands(colCount) {
  const count = colCount === 4 ? 4 : colCount === 2 ? 2 : 1;
  const span = 1440 / count;
  const bands = [];
  for (let i = 0; i < count; i += 1) {
    bands.push({ index: i, start: i * span, end: (i + 1) * span });
  }
  return bands;
}

export function expandTimelineItems(slots) {
  const daily = [];
  const hourly = [];
  slots.forEach((slot, idx) => {
    if (slot.repeat_hourly) {
      expandHourlySlot(slot, idx, hourly);
    } else {
      daily.push({
        slot,
        slotIndex: idx,
        start: slot.start_minute,
        end: slot.end_minute,
        hourly: false,
      });
    }
  });
  assignOverlapColumns(daily);
  hourly.forEach((item) => {
    item.col = 0;
    item.colCount = 1;
  });
  return [...hourly, ...daily];
}

function expandHourlySlot(slot, idx, out) {
  const offset = slot.start_minute % 60;
  const dur = Math.max(1, Math.min(59, slot.end_minute - slot.start_minute));
  for (let hr = 0; hr < 24; hr += 1) {
    const start = hr * 60 + offset;
    out.push({
      slot,
      slotIndex: idx,
      start,
      end: Math.min(1440, start + dur),
      hourly: true,
    });
  }
}

function assignOverlapColumns(items) {
  items.sort((a, b) => a.start - b.start || a.end - b.end);
  const clusters = buildOverlapClusters(items);
  for (const cluster of clusters) {
    layoutCluster(cluster);
  }
}

function buildOverlapClusters(sorted) {
  const clusters = [];
  let cur = [];
  let maxEnd = -1;
  for (const item of sorted) {
    if (cur.length === 0 || item.start < maxEnd) {
      cur.push(item);
      maxEnd = Math.max(maxEnd, item.end);
    } else {
      clusters.push(cur);
      cur = [item];
      maxEnd = item.end;
    }
  }
  if (cur.length > 0) {
    clusters.push(cur);
  }
  return clusters;
}

function layoutCluster(cluster) {
  const colEnds = [];
  for (const item of cluster) {
    let col = colEnds.findIndex((endMin) => endMin <= item.start);
    if (col === -1) {
      col = colEnds.length;
      colEnds.push(item.end);
    } else {
      colEnds[col] = item.end;
    }
    item.col = col;
  }
  const total = Math.max(1, colEnds.length);
  for (const item of cluster) {
    item.colCount = total;
  }
}

export function sliceItemsForBand(items, band) {
  return items
    .filter((item) => item.start < band.end && item.end > band.start)
    .map((item) => ({
      ...item,
      segStart: Math.max(item.start, band.start),
      segEnd: Math.min(item.end, band.end),
      continuesBefore: item.start < band.start,
      continuesAfter: item.end > band.end,
    }));
}

export function snapMinute(value, detailed) {
  const step = detailed ? 1 : 5;
  return Math.round(value / step) * step;
}

export function clampSlotRange(slot, nextStart, nextEnd) {
  if (slot.repeat_hourly) {
    const s = Math.max(0, Math.min(59, Math.round(nextStart)));
    let e = Math.max(s + 1, Math.min(60, Math.round(nextEnd)));
    if (e - s > 59) {
      e = s + 59;
    }
    if (e > 60) {
      return { start_minute: 58, end_minute: 60 };
    }
    return { start_minute: s, end_minute: e };
  }
  const start = Math.max(0, Math.min(1439, Math.round(nextStart)));
  const end = Math.max(start + 1, Math.min(1440, Math.round(nextEnd)));
  return { start_minute: start, end_minute: end };
}

export function computePointerDragRange(drag, targetMin, deltaMin, detailed) {
  if (drag.slot.repeat_hourly) {
    return computeHourlyDragRange(drag, deltaMin, detailed);
  }
  return computeDailyDragRange(drag, targetMin, detailed);
}

function computeHourlyDragRange(drag, deltaMin, detailed) {
  const origS = drag.origStart % 60;
  const dur = Math.max(1, Math.min(59, drag.origEnd - drag.origStart));
  const origE = Math.min(60, origS + dur);
  const delta = snapMinute(deltaMin, detailed);
  if (drag.mode === "top") {
    let s = Math.max(0, Math.min(origE - 1, origS + delta));
    if (origE - s > 59) {
      s = origE - 59;
    }
    return { start_minute: s, end_minute: origE };
  }
  if (drag.mode === "bottom") {
    let e = Math.max(origS + 1, Math.min(60, origE + delta));
    if (e - origS > 59) {
      e = origS + 59;
    }
    return { start_minute: origS, end_minute: e };
  }
  const s = Math.max(0, Math.min(60 - dur, origS + delta));
  return { start_minute: s, end_minute: s + dur };
}

function computeDailyDragRange(drag, targetMin, detailed) {
  const dur = drag.origEnd - drag.origStart;
  if (drag.mode === "top") {
    const s = Math.max(
      0,
      Math.min(drag.origEnd - 1, snapMinute(targetMin, detailed))
    );
    return { start_minute: s, end_minute: drag.origEnd };
  }
  if (drag.mode === "bottom") {
    const e = Math.max(
      drag.origStart + 1,
      Math.min(1440, snapMinute(targetMin, detailed))
    );
    return { start_minute: drag.origStart, end_minute: e };
  }
  const rawStart = snapMinute(targetMin - drag.grabOffsetMin, detailed);
  const s = Math.max(0, Math.min(1440 - dur, rawStart));
  return { start_minute: s, end_minute: s + dur };
}
