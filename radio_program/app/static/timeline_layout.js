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

export function clampSlotRange(slot, nextStart, nextEnd) {
  if (slot.repeat_hourly) {
    const startInHr = Math.max(0, Math.min(58, nextStart % 60));
    const rawDur = Math.max(1, Math.min(59, nextEnd - nextStart));
    const maxDur = Math.min(59, 60 - startInHr);
    const dur = Math.max(1, Math.min(rawDur, maxDur));
    return { start_minute: startInHr, end_minute: startInHr + dur };
  }
  const start = Math.max(0, Math.min(1439, nextStart));
  const end = Math.max(start + 1, Math.min(1440, nextEnd));
  return { start_minute: start, end_minute: end };
}
