import { el } from "./dom.js";
import { t } from "./i18n.js";
import { defaultSourceFilter } from "./source_filter.js";
import { buildSourceOrderList } from "./source_order_list.js";

export function buildSourcesSection(draft, sources, actions, rerender) {
  draft._picker = draft._picker || defaultSourceFilter();
  const byType = new Map(sources.map((s) => [s.id, s.type]));
  let hadPod = draft.source_ids.some((id) => byType.get(id) === "podcast");
  const listWrap = buildSourceOrderList({
    ids: draft.source_ids,
    sources,
    filter: draft._picker,
    showRoleBadges: draft.selection_mode === "queue",
    onChange: () => {
      const hasPod = draft.source_ids.some(
        (id) => byType.get(id) === "podcast"
      );
      if (hasPod !== hadPod) {
        hadPod = hasPod;
        rerender();
      }
    },
  });
  return el("div", { className: "field" }, [
    el("label", { text: t("slot_sources") }),
    listWrap,
    el("div", { className: "row" }, [
      el("button", {
        text: t("add_source"),
        onClick: () => actions.openSourceForm(null),
      }),
    ]),
  ]);
}
