export function refreshRowBadges(ctx, roleMetaFn) {
  const rows = [...ctx.orderEl.children];
  rows.forEach((row, pos) => {
    const badge = row.querySelector(".order-role-badge");
    const meta = roleMetaFn(pos, ctx.showRoleBadges);
    if (badge) {
      badge.className = `order-role-badge ${meta.cls}`;
      badge.textContent = meta.text;
    }
    row.classList.toggle("order-item-default", ctx.showRoleBadges && pos === 0);
  });
}

export function startRowDrag(evt, row, itemId, ctx, roleMetaFn) {
  if (evt.target?.closest("button, select, input, label")) {
    return;
  }
  const onHandle = Boolean(evt.target?.closest(".drag-handle"));
  if (!onHandle && evt.pointerType !== "mouse") {
    return;
  }
  if (evt.pointerType === "mouse" && evt.button !== 0) {
    return;
  }
  evt.preventDefault();
  const drag = { moved: false, itemId, row, ctx, roleMetaFn };
  row.classList.add("order-item-dragging");
  document.body.classList.add("is-dragging");
  attachDragListeners(drag);
}

function attachDragListeners(drag) {
  const onMove = (me) => handleDragMove(me, drag);
  const finish = () => {
    window.removeEventListener("pointermove", onMove);
    window.removeEventListener("pointerup", finish);
    window.removeEventListener("pointercancel", finish);
    drag.row.classList.remove("order-item-dragging");
    document.body.classList.remove("is-dragging");
    if (drag.moved) {
      drag.ctx.sync(true);
    }
  };
  window.addEventListener("pointermove", onMove);
  window.addEventListener("pointerup", finish);
  window.addEventListener("pointercancel", finish);
}

function handleDragMove(evt, drag) {
  const { ctx, row, itemId, roleMetaFn } = drag;
  let stepped = true;
  while (stepped) {
    stepped = stepDragOnce(evt.clientY, row, itemId, ctx);
    if (stepped) {
      drag.moved = true;
      refreshRowBadges(ctx, roleMetaFn);
    }
  }
}

function stepDragOnce(clientY, row, itemId, ctx) {
  const idx = ctx.ids.indexOf(itemId);
  if (idx < 0) {
    return false;
  }
  const prev = row.previousElementSibling;
  if (idx > 0 && prev) {
    const rect = prev.getBoundingClientRect();
    if (clientY < rect.top + rect.height / 2) {
      [ctx.ids[idx - 1], ctx.ids[idx]] = [ctx.ids[idx], ctx.ids[idx - 1]];
      ctx.orderEl.insertBefore(row, prev);
      return true;
    }
  }
  const next = row.nextElementSibling;
  if (idx < ctx.ids.length - 1 && next) {
    const rect = next.getBoundingClientRect();
    if (clientY > rect.top + rect.height / 2) {
      [ctx.ids[idx], ctx.ids[idx + 1]] = [ctx.ids[idx + 1], ctx.ids[idx]];
      ctx.orderEl.insertBefore(next, row);
      return true;
    }
  }
  return false;
}
