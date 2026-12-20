import { el } from "./dom.js";
import { t } from "./i18n.js";
import { defaultSourceFilter } from "./source_filter.js";
import { buildSourceOrderList } from "./source_order_list.js";

const FILL_OPTIONS = [
  ["next_source", "fill_next_source"],
  ["play_another", "fill_play_another"],
  ["end_early", "fill_end_early"],
];

function buildFillSelect(srcId, draft) {
  const modes = (draft.source_fill_modes = draft.source_fill_modes || {});
  const cur = modes[srcId] || "next_source";
  const sel = el(
    "select",
    {
      className: "slot-fill-select",
      "aria-label": t("slot_podcast_after"),
      onChange: (e) => {
        modes[srcId] = e.target.value;
      },
    },
    FILL_OPTIONS.map(([val, key]) =>
      el("option", { value: val, text: t(key) })
    )
  );
  sel.value = cur;
  return el("div", { className: "slot-fill-row" }, [
    el("label", { className: "muted", text: t("slot_podcast_after") }),
    sel,
  ]);
}

export function buildSourcesSection(draft, sources) {
  draft._picker = draft._picker || defaultSourceFilter();
  draft.source_fill_modes = draft.source_fill_modes || {};
  const byId = new Map(sources.map((s) => [s.id, s]));
  const listWrap = buildSourceOrderList({
    ids: draft.source_ids,
    sources,
    filter: draft._picker,
    showRoleBadges: draft.selection_mode === "queue",
    collapsiblePicker: true,
    initialPickerOpen: !draft.source_ids.length,
    renderRowExtra: (id) =>
      byId.get(id)?.type === "podcast" ? buildFillSelect(id, draft) : null,
    onAdd: (id) => {
      if (byId.get(id)?.type === "podcast" && !draft.source_fill_modes[id]) {
        draft.source_fill_modes[id] = "next_source";
      }
    },
    onRemove: (id) => {
      delete draft.source_fill_modes[id];
    },
  });
  return el("div", { className: "field" }, [
    el("label", { text: t("slot_sources") }),
    listWrap,
  ]);
}
