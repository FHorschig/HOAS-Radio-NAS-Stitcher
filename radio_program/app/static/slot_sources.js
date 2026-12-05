import { clearEl, el } from "./dom.js";
import { t } from "./i18n.js";
import {
  buildSourceFilterBar,
  filterAndSortSources,
  sourceTypeLabel,
} from "./source_filter.js";

export function buildSourcesSection(draft, sources, actions, rerender) {
  const byId = new Map(sources.map((s) => [s.id, s]));
  const rows = draft.source_ids.map((id, pos) =>
    buildSourceItemRow(draft, id, pos, byId.get(id)?.name || id, rerender)
  );
  const picker = buildAddSourcePicker(draft, sources, rerender);
  return el("div", { className: "field" }, [
    el("label", { text: t("slot_sources") }),
    ...rows,
    picker,
    el("div", { className: "row" }, [
      el("button", {
        text: t("add_source"),
        onClick: () => actions.openSourceForm(null),
      }),
    ]),
  ]);
}

function buildSourceItemRow(draft, id, pos, label, rerender) {
  return el("div", { className: "list-item" }, [
    el("span", { text: `${pos + 1}. ${label}` }),
    el("div", { className: "row" }, [
      el("button", {
        text: "↑",
        disabled: pos === 0,
        onClick: () => moveSource(draft, pos, -1, rerender),
      }),
      el("button", {
        text: "↓",
        disabled: pos === draft.source_ids.length - 1,
        onClick: () => moveSource(draft, pos, 1, rerender),
      }),
      el("button", {
        className: "btn-danger",
        text: "×",
        onClick: () => {
          draft.source_ids.splice(pos, 1);
          rerender();
        },
      }),
    ]),
  ]);
}

function moveSource(draft, pos, delta, rerender) {
  const target = pos + delta;
  const list = draft.source_ids;
  [list[pos], list[target]] = [list[target], list[pos]];
  rerender();
}

function buildAddSourcePicker(draft, sources, rerender) {
  const filter = draft._picker || { query: "", type: "all", sort: "name_asc" };
  draft._picker = filter;
  const listEl = el("div", { className: "picker-list" });
  const renderCandidates = () =>
    fillPickerList(listEl, draft, sources, filter, rerender);
  renderCandidates();
  return el("div", { className: "field" }, [
    el("label", { text: t("slot_add_source_pick") }),
    buildSourceFilterBar(filter, renderCandidates),
    listEl,
  ]);
}

function fillPickerList(listEl, draft, sources, filter, rerender) {
  clearEl(listEl);
  const used = new Set(draft.source_ids);
  const shown = filterAndSortSources(sources, filter);
  if (!shown.length) {
    listEl.appendChild(
      el("div", { className: "muted", text: t("no_matching_sources") })
    );
    return;
  }
  for (const src of shown) {
    const row = buildCandidateRow(src, used.has(src.id), draft, rerender);
    listEl.appendChild(row);
  }
}

function buildCandidateRow(src, isAdded, draft, rerender) {
  const btn = el("button", {
    disabled: isAdded,
    text: isAdded ? t("added_badge") : t("add_short"),
    onClick: () => {
      draft.source_ids.push(src.id);
      rerender();
    },
  });
  return el("div", { className: "list-item" }, [
    el("div", { className: "list-item-main" }, [
      el("strong", { text: src.name }),
      el("span", {
        className: "muted",
        text: ` · ${sourceTypeLabel(src.type)}`,
      }),
    ]),
    btn,
  ]);
}
