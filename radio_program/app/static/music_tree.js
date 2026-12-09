import { clearEl, el } from "./dom.js";
import { t } from "./i18n.js";
import {
  buildDirTree,
  countSelectedFiles,
  dirSelectionState,
  filterTreeNode,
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
  const ctx = { files, cfg, ui, fullRoot, countEl, listEl, onChange };
  const redraw = () => renderTreeBody(ctx);
  const searchIn = el("input", {
    type: "search",
    className: "filter-search",
    value: ui.query || "",
    placeholder: t("search_music_files"),
    onInput: (e) => {
      ui.query = e.target.value;
      redraw();
    },
  });
  const sortSel = makeSelect(
    [
      ["name_asc", t("sort_name_asc")],
      ["name_desc", t("sort_name_desc")],
      ["selected", t("sort_selected_first")],
    ],
    ui.sort || "name_asc",
    (v) => {
      ui.sort = v;
      redraw();
    }
  );
  const bar = el("div", { className: "filter-bar" }, [
    searchIn,
    sortSel,
    el("button", {
      text: t("expand_all"),
      onClick: () => {
        setAllExpanded(fullRoot, ui.expanded, true);
        redraw();
      },
    }),
    el("button", {
      text: t("collapse_all"),
      onClick: () => {
        ui.expanded.clear();
        redraw();
      },
    }),
    onRefresh
      ? el("button", { text: t("refresh_short"), onClick: onRefresh })
      : null,
  ]);
  redraw();
  return el("div", { className: "music-tree" }, [bar, countEl, listEl]);
}

function renderTreeBody(ctx) {
  clearEl(ctx.listEl);
  const selCount = countSelectedFiles(ctx.files, ctx.cfg);
  ctx.countEl.textContent = t("music_selected_count", {
    selected: selCount,
    total: ctx.files.length,
  });
  const q = (ctx.ui.query || "").trim().toLowerCase();
  const shown = filterTreeNode(ctx.fullRoot, q);
  if (!shown || (!shown.dirs.size && !shown.files.length)) {
    ctx.listEl.appendChild(
      el("div", { className: "muted", text: t("no_matching_files") })
    );
    return;
  }
  appendChildren(ctx, shown, 0, Boolean(q));
}

function appendChildren(ctx, node, depth, forceOpen) {
  const dirs = sortTreeItems([...node.dirs.values()], ctx.ui.sort, (d) => {
    const st = dirSelectionState(d, ctx.cfg);
    return st.checked || st.partial;
  });
  for (const d of dirs) {
    const open = forceOpen || ctx.ui.expanded.has(d.path);
    ctx.listEl.appendChild(renderDirRow(ctx, d, depth, open));
    if (open) {
      appendChildren(ctx, d, depth + 1, forceOpen);
    }
  }
  const files = sortTreeItems(node.files, ctx.ui.sort, (f) =>
    isFileSelected(f.path, ctx.cfg)
  );
  for (const f of files) {
    ctx.listEl.appendChild(renderFileRow(ctx, f, depth));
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
