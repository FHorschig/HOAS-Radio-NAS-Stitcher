import { el } from "./dom.js";
import { t } from "./i18n.js";

export function buildSourcesSection(draft, sources, actions, rerender) {
  const byId = new Map(sources.map((s) => [s.id, s]));
  const rows = draft.source_ids.map((id, pos) =>
    buildSourceItemRow(draft, id, pos, byId.get(id)?.name || id, rerender)
  );
  const picker = buildAddSourcePicker(draft, sources, rerender);
  return el("div", { className: "field" }, [
    el("label", { text: t("slot_sources") }),
    ...rows,
    el("div", { className: "row" }, [
      picker,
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
  const used = new Set(draft.source_ids);
  const options = [
    el("option", { value: "", text: t("slot_add_source_pick") }),
    ...sources.map((s) =>
      el("option", { value: s.id, text: s.name, disabled: used.has(s.id) })
    ),
  ];
  return el(
    "select",
    {
      onChange: (e) => {
        if (e.target.value && !used.has(e.target.value)) {
          draft.source_ids.push(e.target.value);
          rerender();
        }
      },
    },
    options
  );
}
