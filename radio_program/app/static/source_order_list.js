import {
  formatContentSummary,
  isContentItem,
} from "./content_summary.js";
import { clearEl, el } from "./dom.js";
import { t } from "./i18n.js";
import {
  buildSourceFilterBar,
  defaultSourceFilter,
  filterAndSortSources,
  sourceTypeLabel,
} from "./source_filter.js";

export function buildSourceOrderList(opts) {
  const { ids, sources, showRoleBadges, onChange } = opts;
  const filter = opts.filter || defaultSourceFilter();
  const byId = new Map(sources.map((s) => [s.id, s]));
  const orderEl = el("div", { className: "order-list" });
  const listEl = el("div", { className: "picker-list" });
  const ctx = { ids, sources, filter, byId, showRoleBadges, orderEl, listEl };
  ctx.onChange = onChange || (() => {});
  ctx.sync = (changed) => {
    renderSelected(ctx);
    renderCandidates(ctx);
    if (changed) {
      ctx.onChange();
    }
  };
  ctx.sync(false);
  return el("div", { className: "order-editor" }, [
    orderEl,
    buildSourceFilterBar(filter, () => renderCandidates(ctx), true, true),
    listEl,
  ]);
}

function renderSelected(ctx) {
  clearEl(ctx.orderEl);
  if (!ctx.ids.length) {
    ctx.orderEl.appendChild(
      el("div", { className: "muted order-hint", text: t("slot_need_source") })
    );
    return;
  }
  ctx.ids.forEach((id, pos) => {
    const src = ctx.byId.get(id);
    const label = src ? src.name : id;
    const typeText = src ? ` · ${sourceTypeLabel(src.type)}` : "";
    ctx.orderEl.appendChild(
      buildOrderRow(ctx, id, pos, label, typeText, isContentItem(src))
    );
  });
}

function roleMeta(pos, showRoleBadges) {
  if (!showRoleBadges) {
    return { cls: "badge", text: `#${pos + 1}` };
  }
  if (pos === 0) {
    return { cls: "badge badge-ok", text: t("default_badge") };
  }
  return {
    cls: "badge badge-warn",
    text: t("fallback_n", { n: pos }),
  };
}

function refreshRowBadges(ctx) {
  const rows = [...ctx.orderEl.children];
  rows.forEach((row, pos) => {
    const badge = row.querySelector(".order-role-badge");
    const meta = roleMeta(pos, ctx.showRoleBadges);
    if (badge) {
      badge.className = `order-role-badge ${meta.cls}`;
      badge.textContent = meta.text;
    }
    row.classList.toggle("order-item-default", ctx.showRoleBadges && pos === 0);
  });
}

function buildOrderRow(ctx, id, pos, label, typeText, isContent) {
  const meta = roleMeta(pos, ctx.showRoleBadges);
  const handle = el("span", {
    className: "drag-handle",
    text: "⋮⋮",
    title: t("drag_to_reorder"),
  });
  const row = el("div", { className: "list-item order-item" }, [
    el("div", { className: "list-item-main order-row-main" }, [
      handle,
      el("span", {
        className: `order-role-badge ${meta.cls}`,
        text: meta.text,
      }),
      isContent
        ? el("span", {
            className: "badge badge-content",
            text: t("content_badge"),
          })
        : null,
      el("strong", { text: label }),
      typeText
        ? el("span", { className: "muted", text: typeText })
        : null,
    ]),
    el("button", {
      className: "btn-danger btn-icon",
      text: "×",
      onClick: () => {
        const idx = ctx.ids.indexOf(id);
        if (idx >= 0) {
          ctx.ids.splice(idx, 1);
          ctx.sync(true);
        }
      },
    }),
  ]);
  row.dataset.sourceId = id;
  row.classList.toggle("order-item-default", ctx.showRoleBadges && pos === 0);
  row.addEventListener("pointerdown", (e) => startRowDrag(e, row, id, ctx));
  return row;
}

function startRowDrag(evt, row, itemId, ctx) {
  if (evt.target?.closest("button")) {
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
  const drag = { moved: false, itemId, row, ctx };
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
  const { ctx, row, itemId } = drag;
  let stepped = true;
  while (stepped) {
    stepped = stepDragOnce(evt.clientY, row, itemId, ctx);
    if (stepped) {
      drag.moved = true;
      refreshRowBadges(ctx);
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

function renderCandidates(ctx) {
  clearEl(ctx.listEl);
  const used = new Set(ctx.ids);
  const shown = filterAndSortSources(ctx.sources, ctx.filter);
  if (!shown.length) {
    ctx.listEl.appendChild(
      el("div", { className: "muted", text: t("no_matching_sources") })
    );
    return;
  }
  for (const src of shown) {
    ctx.listEl.appendChild(buildCandidateRow(src, used.has(src.id), ctx));
  }
}

function buildCandidateRow(src, isAdded, ctx) {
  const content = isContentItem(src);
  const sub = content ? formatContentSummary(src, ctx.byId) : "";
  return el("div", { className: "list-item" }, [
    el("div", { className: "list-item-main" }, [
      el("div", { className: "row" }, [
        content
          ? el("span", {
              className: "badge badge-content",
              text: t("content_badge"),
            })
          : null,
        el("strong", { text: src.name }),
        el("span", {
          className: "muted",
          text: `· ${sourceTypeLabel(src.type)}`,
        }),
      ]),
      sub ? el("div", { className: "muted list-sub", text: sub }) : null,
    ]),
    el("button", {
      disabled: isAdded,
      text: isAdded ? t("added_badge") : t("add_short"),
      onClick: () => {
        if (!ctx.ids.includes(src.id)) {
          ctx.ids.push(src.id);
          ctx.sync(true);
        }
      },
    }),
  ]);
}
