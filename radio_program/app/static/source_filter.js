import { api } from "./api.js";
import { clearEl, el } from "./dom.js";
import { t } from "./i18n.js";

export function defaultSourceFilter() {
  return { query: "", type: "all", sort: "name_asc" };
}

export function sourceTypeLabel(type) {
  if (type === "file") {
    return t("type_file");
  }
  if (type === "podcast") {
    return t("type_podcast");
  }
  return t("type_radio");
}

export function filterAndSortSources(sources, filter) {
  const q = (filter.query || "").trim().toLowerCase();
  const typeFilter = filter.type || "all";
  const matched = sources.filter((src) => {
    if (typeFilter !== "all" && src.type !== typeFilter) {
      return false;
    }
    if (!q) {
      return true;
    }
    const hay = `${src.name} ${src.url || ""} ${src.path || ""} ${src.type}`;
    return hay.toLowerCase().includes(q);
  });
  return sortSources(matched, filter.sort || "name_asc");
}

function sortSources(list, sortKey) {
  const cmpName = (a, b) =>
    a.name.localeCompare(b.name, undefined, { sensitivity: "base" });
  return [...list].sort((a, b) => {
    if (sortKey === "name_desc") {
      return cmpName(b, a);
    }
    if (sortKey === "type") {
      return a.type.localeCompare(b.type) || cmpName(a, b);
    }
    if (sortKey === "newest") {
      return (b.created_at || "").localeCompare(a.created_at || "") ||
        cmpName(a, b);
    }
    return cmpName(a, b);
  });
}

export function buildSourceFilterBar(filter, onUpdate, includeType = true) {
  const searchIn = el("input", {
    type: "search",
    className: "filter-search",
    value: filter.query || "",
    placeholder: t("search_sources"),
    onInput: (e) => {
      filter.query = e.target.value;
      onUpdate();
    },
  });
  const children = [searchIn];
  if (includeType) {
    children.push(buildTypeFilterSelect(filter, onUpdate));
  }
  children.push(buildSortSelect(filter, onUpdate));
  return el("div", { className: "filter-bar" }, children);
}

function buildTypeFilterSelect(filter, onUpdate) {
  const pairs = [
    ["all", t("filter_type_all")],
    ["radio", t("type_radio")],
    ["file", t("type_file")],
    ["podcast", t("type_podcast")],
  ];
  return makeSelect(pairs, filter.type || "all", (v) => {
    filter.type = v;
    onUpdate();
  });
}

function buildSortSelect(filter, onUpdate) {
  const pairs = [
    ["name_asc", t("sort_name_asc")],
    ["name_desc", t("sort_name_desc")],
    ["type", t("sort_type")],
    ["newest", t("sort_newest")],
  ];
  return makeSelect(pairs, filter.sort || "name_asc", (v) => {
    filter.sort = v;
    onUpdate();
  });
}

export function buildSearchableSourceSelect(sources, selected, onChange) {
  const filter = { query: "", type: "all", sort: "name_asc" };
  let current = selected;
  const sel = el("select", {
    onChange: (e) => {
      current = e.target.value;
      onChange(current);
    },
  });
  const populate = () => fillSourceOptions(sel, sources, filter, current);
  populate();
  const bar = buildSourceFilterBar(filter, populate, false);
  bar.className = "filter-bar source-select-bar";
  return el("div", { className: "source-select-wrap" }, [bar, sel]);
}

function fillSourceOptions(sel, sources, filter, current) {
  clearEl(sel);
  const filtered = filterAndSortSources(sources, filter);
  const keep = sources.find((s) => s.id === current);
  if (keep && !filtered.some((s) => s.id === current)) {
    filtered.unshift(keep);
  }
  for (const s of filtered) {
    const label = `${s.name} (${sourceTypeLabel(s.type)})`;
    sel.appendChild(el("option", { value: s.id, text: label }));
  }
  sel.value = current;
}

export function makeSelect(pairs, selected, onChange) {
  const sel = el(
    "select",
    { onChange: (e) => onChange(e.target.value) },
    pairs.map(([val, label]) => el("option", { value: val, text: label }))
  );
  sel.value = selected;
  return sel;
}

export function buildRescanButton(src) {
  const btn = el("button", {
    text: t("rescan_folder"),
    onClick: async () => {
      btn.disabled = true;
      btn.textContent = t("rescanning");
      try {
        const res = await api.rescanSource(src.id);
        btn.textContent = t("rescanned_files", { count: res.file_count });
      } catch (err) {
        btn.textContent = err.message || t("rescan_folder");
      } finally {
        btn.disabled = false;
      }
    },
  });
  return btn;
}
