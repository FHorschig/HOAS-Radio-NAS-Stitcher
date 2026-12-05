import { clearEl, el } from "./dom.js";
import { t } from "./i18n.js";

const MAX_FOLDER_OPTIONS = 250;

export function buildSearchableFolderField(draft, folders, filterState) {
  const list = folders && folders.length ? folders : [""];
  const sel = el("select", {
    onChange: (e) => {
      draft.path = e.target.value;
    },
  });
  const countEl = el("div", { className: "muted" });
  const populate = () =>
    updateFolderOptions(sel, countEl, list, draft, filterState);
  populate();
  const bar = buildFolderFilterBar(filterState, populate);
  return el("div", { className: "field" }, [
    el("label", { text: t("source_folder") }),
    bar,
    sel,
    countEl,
  ]);
}

function buildFolderFilterBar(filterState, onUpdate) {
  const searchIn = el("input", {
    type: "search",
    className: "filter-search",
    value: filterState.query || "",
    placeholder: t("search_folders"),
    onInput: (e) => {
      filterState.query = e.target.value;
      onUpdate();
    },
  });
  const sortSel = el(
    "select",
    {
      onChange: (e) => {
        filterState.sort = e.target.value;
        onUpdate();
      },
    },
    [
      el("option", { value: "name_asc", text: t("sort_name_asc") }),
      el("option", { value: "name_desc", text: t("sort_name_desc") }),
    ]
  );
  sortSel.value = filterState.sort || "name_asc";
  return el("div", { className: "filter-bar" }, [searchIn, sortSel]);
}

function updateFolderOptions(sel, countEl, list, draft, filterState) {
  clearEl(sel);
  const matched = filterAndSortFolders(list, filterState);
  const shown = matched.slice(0, MAX_FOLDER_OPTIONS);
  if (list.includes(draft.path) && !shown.includes(draft.path)) {
    shown.unshift(draft.path);
  }
  for (const f of shown) {
    const label = f === "" ? t("folder_root") : f;
    sel.appendChild(el("option", { value: f, text: label }));
  }
  sel.value = list.includes(draft.path) ? draft.path : "";
  countEl.textContent = formatFolderCount(matched.length, shown.length);
}

function filterAndSortFolders(list, filterState) {
  const q = (filterState.query || "").trim().toLowerCase();
  const rootLabel = t("folder_root").toLowerCase();
  const filtered = q
    ? list.filter((f) =>
        (f === "" ? rootLabel : f.toLowerCase()).includes(q)
      )
    : [...list];
  const desc = filterState.sort === "name_desc";
  return filtered.sort((a, b) => {
    if (a === "") {
      return -1;
    }
    if (b === "") {
      return 1;
    }
    const cmp = a.localeCompare(b, undefined, { sensitivity: "base" });
    return desc ? -cmp : cmp;
  });
}

function formatFolderCount(total, shown) {
  if (shown < total) {
    return t("folders_shown", { shown, total });
  }
  return t("folders_count", { total });
}
