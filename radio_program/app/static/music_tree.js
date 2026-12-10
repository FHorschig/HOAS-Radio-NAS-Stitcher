import { clearEl, el } from "./dom.js";
import { t } from "./i18n.js";
import {
  refreshIcon,
  unfoldLessIcon,
  unfoldMoreIcon,
} from "./icons_actions.js";
import {
  buildDirTree,
  countSelectedFiles,
  dirSelectionState,
  filterTreeNode,
  hasAnyExpandedDir,
  isFileSelected,
  setAllExpanded,
  sortTreeItems,
  toggleDir,
  toggleFile,
} from "./music_tree_model.js";
import { makeSelect } from "./source_filter.js";

export { countSelectedFiles, isFileSelected };

export function buildMusicTree(opts) {
  const { files, cfg, ui, onChange, onRefresh } = opts;
  const fullRoot = buildDirTree(files);
  const countEl = el("div", { className: "muted" });
  const listEl = el("div", { className: "music-tree-list" });
  const toggleBtn = fullRoot.dirs.size
    ? el("button", {
        type: "button",
        className: "header-icon-btn",
        onClick: () => {
          if (hasAnyExpandedDir(fullRoot, ui.expanded)) {
            ui.expanded.clear();
          } else {
            setAllExpanded(fullRoot, ui.expanded, true);
          }
          redraw();
        },
      })
    : null;
  const ctx = {
    files, cfg, ui, fullRoot, countEl, listEl, toggleBtn, onChange,
  };
  const redraw = () => renderTreeBody(ctx);
  const bar = buildTreeToolbar(ctx, onRefresh, redraw);
  redraw();
  return el("div", { className: "music-tree" }, [bar, countEl, listEl]);
}

function buildTreeToolbar(ctx, onRefresh, redraw) {
  const searchIn = el("input", {
    type: "search",
    className: "filter-search",
    value: ctx.ui.query || "",
    placeholder: t("search_music_files"),
    onInput: (e) => {
      ctx.ui.query = e.target.value;
      redraw();
    },
  });
  const sortSel = makeSelect(
    [
      ["name_asc", t("sort_name_asc")],
      ["name_desc", t("sort_name_desc")],
      ["selected", t("sort_selected_first")],
    ],
    ctx.ui.sort || "name_asc",
    (v) => {
      ctx.ui.sort = v;
      redraw();
    }
  );
  const refreshBtn = onRefresh
    ? el(
        "button",
        {
          type: "button",
          className: "header-icon-btn",
          title: t("refresh_short"),
          "aria-label": t("refresh_short"),
          onClick: onRefresh,
        },
        [refreshIcon()]
      )
    : null;
  return el("div", { className: "filter-bar" }, [
    searchIn, sortSel, ctx.toggleBtn, refreshBtn,
  ]);
}

function syncExpandToggle(ctx) {
  if (!ctx.toggleBtn) {
    return;
  }
  const anyOpen = hasAnyExpandedDir(ctx.fullRoot, ctx.ui.expanded);
  const lbl = t(anyOpen ? "collapse_all" : "expand_all");
  ctx.toggleBtn.title = lbl;
  ctx.toggleBtn.setAttribute("aria-label", lbl);
  ctx.toggleBtn.setAttribute("aria-pressed", String(anyOpen));
  clearEl(ctx.toggleBtn);
  ctx.toggleBtn.appendChild(anyOpen ? unfoldLessIcon() : unfoldMoreIcon());
}

export function renderTreeBody(ctx) {
  syncExpandToggle(ctx);
  const prevScroll = ctx.listEl.scrollTop || 0;
  const modalBox = ctx.listEl.closest?.(".modal-box");
  const prevModal = modalBox ? modalBox.scrollTop : 0;
  const selCount = countSelectedFiles(ctx.files, ctx.cfg);
  ctx.countEl.textContent = t("music_selected_count", {
    selected: selCount,
    total: ctx.files.length,
  });
  const q = (ctx.ui.query || "").trim().toLowerCase();
  const shown = filterTreeNode(ctx.fullRoot, q);
  const frag = document.createDocumentFragment();
  if (!shown || (!shown.dirs.size && !shown.files.length)) {
    frag.appendChild(
      el("div", { className: "muted", text: t("no_matching_files") })
    );
  } else {
    appendChildren(ctx, shown, 0, Boolean(q), frag);
  }
  if (ctx.listEl.replaceChildren) {
    ctx.listEl.replaceChildren(frag);
  } else {
    clearEl(ctx.listEl);
    ctx.listEl.appendChild(frag);
  }
  ctx.listEl.scrollTop = prevScroll;
  if (modalBox) {
    modalBox.scrollTop = prevModal;
  }
}

function appendChildren(ctx, node, depth, forceOpen, target) {
  const dirs = sortTreeItems([...node.dirs.values()], ctx.ui.sort, (d) => {
    const st = dirSelectionState(d, ctx.cfg);
    return st.checked || st.partial;
  });
  for (const d of dirs) {
    const open = forceOpen || ctx.ui.expanded.has(d.path);
    target.appendChild(renderDirRow(ctx, d, depth, open));
    if (open) {
      appendChildren(ctx, d, depth + 1, forceOpen, target);
    }
  }
  const files = sortTreeItems(node.files, ctx.ui.sort, (f) =>
    isFileSelected(f.path, ctx.cfg)
  );
  for (const f of files) {
    target.appendChild(renderFileRow(ctx, f, depth));
  }
}

function renderDirRow(ctx, node, depth, open) {
  const st = dirSelectionState(node, ctx.cfg);
  const cb = el("input", {
    type: "checkbox",
    checked: st.checked,
    onChange: () => {
      toggleDir(node.path, !st.checked, ctx.cfg);
      renderTreeBody(ctx);
      ctx.onChange?.();
    },
  });
  cb.indeterminate = st.partial;
  const toggleBtn = el("button", {
    className: "tree-chevron",
    text: open ? "▾" : "▸",
    onClick: () => {
      if (ctx.ui.expanded.has(node.path)) {
        ctx.ui.expanded.delete(node.path);
      } else {
        ctx.ui.expanded.add(node.path);
      }
      renderTreeBody(ctx);
    },
  });
  return el(
    "div",
    {
      className: "tree-row tree-dir",
      style: `padding-left:${depth * 18 + 6}px`,
    },
    [
      toggleBtn,
      cb,
      el("strong", { className: "tree-label", text: node.name }),
      el("span", { className: "muted", text: `(${st.sel}/${st.total})` }),
    ]
  );
}

function renderFileRow(ctx, file, depth) {
  const checked = isFileSelected(file.path, ctx.cfg);
  const cb = el("input", {
    type: "checkbox",
    checked,
    onChange: () => {
      toggleFile(file.path, cb.checked, ctx.cfg);
      renderTreeBody(ctx);
      ctx.onChange?.();
    },
  });
  return el(
    "label",
    {
      className: "tree-row tree-file",
      style: `padding-left:${depth * 18 + 28}px`,
    },
    [cb, el("span", { className: "tree-label", text: file.name })]
  );
}
