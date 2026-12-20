import {
  formatContentSummary,
  isContentItem,
} from "./content_summary.js";
import { clearEl, el } from "./dom.js";
import { t } from "./i18n.js";
import { addIcon, checkIcon, closeIcon } from "./icons_actions.js";
import {
  buildSourceFilterBar,
  defaultSourceFilter,
  filterAndSortSources,
  sourceTypeLabel,
} from "./source_filter.js";
import { startRowDrag } from "./source_order_drag.js";

export function buildSourceOrderList(opts) {
  const { ids, sources, showRoleBadges, onChange } = opts;
  const collapsible = Boolean(opts.collapsiblePicker);
  const filter = opts.filter || defaultSourceFilter();
  if (collapsible && filter._pickerOpen === undefined) {
    filter._pickerOpen = Boolean(opts.initialPickerOpen);
  }
  const byId = new Map(sources.map((s) => [s.id, s]));
  const orderEl = el("div", { className: "order-list" });
  const listEl = el("div", { className: "picker-list" });
  const ctx = {
    ids,
    sources,
    filter,
    byId,
    showRoleBadges,
    orderEl,
    listEl,
    renderRowExtra: opts.renderRowExtra || null,
    onAdd: opts.onAdd || null,
    onRemove: opts.onRemove || null,
  };
  ctx.onChange = onChange || (() => {});
  ctx.sync = (changed) => {
    renderSelected(ctx);
    renderCandidates(ctx);
    if (changed) {
      ctx.onChange();
    }
  };
  ctx.sync(false);
  const pickerBox = el(
    "div",
    {
      className: "picker-panel",
      hidden: collapsible && !filter._pickerOpen,
    },
    [
      buildSourceFilterBar(filter, () => renderCandidates(ctx), true, true),
      listEl,
    ]
  );
  const nodes = [orderEl];
  if (collapsible) {
    nodes.push(buildPickerToggleRow(filter, pickerBox, ctx));
  }
  nodes.push(pickerBox);
  return el("div", { className: "order-editor" }, nodes);
}

function buildPickerToggleRow(filter, pickerBox, ctx) {
  const btn = el("button", { type: "button", className: "header-icon-btn" });
  const syncBtn = () => {
    const open = Boolean(filter._pickerOpen);
    pickerBox.hidden = !open;
    const lbl = t(open ? "close" : "add_source");
    btn.className = open ? "header-icon-btn btn-active" : "header-icon-btn";
    btn.title = lbl;
    btn.setAttribute("aria-label", lbl);
    btn.setAttribute("aria-expanded", String(open));
    clearEl(btn);
    btn.appendChild(open ? closeIcon() : addIcon());
  };
  btn.addEventListener("click", () => {
    filter._pickerOpen = !filter._pickerOpen;
    syncBtn();
    if (filter._pickerOpen) {
      renderCandidates(ctx);
    }
  });
  syncBtn();
  return el("div", { className: "row picker-toggle-row" }, [btn]);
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

function buildOrderRow(ctx, id, pos, label, typeText, isContent) {
  const meta = roleMeta(pos, ctx.showRoleBadges);
  const extra = ctx.renderRowExtra ? ctx.renderRowExtra(id) : null;
  const handle = el("span", {
    className: "drag-handle",
    text: "⋮⋮",
    title: t("drag_to_reorder"),
  });
  const head = el("div", { className: "order-item-head" }, [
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
      typeText ? el("span", { className: "muted", text: typeText }) : null,
    ]),
    el(
      "button",
      {
        className: "btn-danger btn-icon",
        title: t("delete"),
        "aria-label": t("delete"),
        onClick: () => {
          const idx = ctx.ids.indexOf(id);
          if (idx >= 0) {
            ctx.ids.splice(idx, 1);
            if (ctx.onRemove) ctx.onRemove(id);
            ctx.sync(true);
          }
        },
      },
      [closeIcon()]
    ),
  ]);
  const cls = extra
    ? "list-item order-item order-item-wrap"
    : "list-item order-item";
  const row = el("div", { className: cls }, extra ? [head, extra] : [head]);
  row.dataset.sourceId = id;
  row.classList.toggle("order-item-default", ctx.showRoleBadges && pos === 0);
  row.addEventListener("pointerdown", (e) =>
    startRowDrag(e, row, id, ctx, roleMeta)
  );
  return row;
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
  const lbl = t(isAdded ? "added_badge" : "add_short");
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
    el(
      "button",
      {
        className: "header-icon-btn",
        disabled: isAdded,
        title: lbl,
        "aria-label": lbl,
        onClick: () => {
          if (!ctx.ids.includes(src.id)) {
            ctx.ids.push(src.id);
            if (ctx.onAdd) ctx.onAdd(src.id);
            ctx.sync(true);
          }
        },
      },
      [isAdded ? checkIcon() : addIcon()]
    ),
  ]);
}
