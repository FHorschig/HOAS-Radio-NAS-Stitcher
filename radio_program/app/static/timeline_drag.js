import { computePointerDragRange } from "./timeline_layout.js";

const DRAG_THRESHOLD_PX = 4;

export function pointerToBandMinute(clientX, clientY, lanes, pxPerMin) {
  const chosen = pickNearestLane(clientX, lanes);
  if (!chosen) {
    return 0;
  }
  const rect = chosen.el.getBoundingClientRect();
  return chosen.start + (clientY - rect.top) / pxPerMin;
}

function pickNearestLane(clientX, lanes) {
  if (!lanes || lanes.length === 0) {
    return null;
  }
  let best = lanes[0];
  let bestDist = Infinity;
  for (const lane of lanes) {
    const rect = lane.el.getBoundingClientRect();
    if (clientX >= rect.left && clientX <= rect.right) {
      return lane;
    }
    const dist =
      clientX < rect.left ? rect.left - clientX : clientX - rect.right;
    if (dist < bestDist) {
      bestDist = dist;
      best = lane;
    }
  }
  return best;
}

export function startSlotDrag(evt, ctx) {
  if (evt.pointerType === "mouse" && evt.button !== 0) {
    return;
  }
  evt.preventDefault();
  evt.stopPropagation();
  const drag = buildDragState(evt, ctx);
  attachWindowListeners(drag, ctx);
}

function buildDragState(evt, ctx) {
  const mode = detectDragMode(evt.target);
  const slot = ctx.item.slot;
  const clickMin = pointerToBandMinute(
    evt.clientX,
    evt.clientY,
    ctx.lanes,
    ctx.pxPerMin
  );
  const dur = slot.end_minute - slot.start_minute;
  const grabOffsetMin = Math.max(
    0,
    Math.min(dur, clickMin - slot.start_minute)
  );
  return {
    mode,
    slot,
    slotIndex: ctx.item.slotIndex,
    origStart: slot.start_minute,
    origEnd: slot.end_minute,
    grabOffsetMin,
    startX: evt.clientX,
    startY: evt.clientY,
    moved: false,
  };
}

function detectDragMode(target) {
  if (target?.classList?.contains("slot-handle-top")) {
    return "top";
  }
  if (target?.classList?.contains("slot-handle-bottom")) {
    return "bottom";
  }
  return "move";
}

function attachWindowListeners(drag, ctx) {
  const onMove = (me) => handleMove(me, drag, ctx);
  const finish = (ue) => {
    window.removeEventListener("pointermove", onMove);
    window.removeEventListener("pointerup", finish);
    window.removeEventListener("pointercancel", finish);
    document.body.classList.remove("is-dragging", "is-resizing");
    const isClick = ue.type === "pointerup" && !drag.moved;
    ctx.onDragEnd(drag.moved, isClick, drag.slotIndex);
  };
  window.addEventListener("pointermove", onMove);
  window.addEventListener("pointerup", finish);
  window.addEventListener("pointercancel", finish);
}

function handleMove(me, drag, ctx) {
  const dist = Math.hypot(me.clientX - drag.startX, me.clientY - drag.startY);
  if (!drag.moved && dist <= DRAG_THRESHOLD_PX) {
    return;
  }
  if (!drag.moved) {
    drag.moved = true;
    document.body.classList.add("is-dragging");
    if (drag.mode !== "move") {
      document.body.classList.add("is-resizing");
    }
    ctx.onDragStart(drag.slotIndex);
  }
  const targetMin = pointerToBandMinute(
    me.clientX,
    me.clientY,
    ctx.lanes,
    ctx.pxPerMin
  );
  const deltaMin = (me.clientY - drag.startY) / ctx.pxPerMin;
  const next = computePointerDragRange(drag, targetMin, deltaMin, ctx.detailed);
  if (
    next.start_minute !== drag.slot.start_minute ||
    next.end_minute !== drag.slot.end_minute
  ) {
    ctx.onDragChange(drag.slotIndex, next.start_minute, next.end_minute);
  }
}
