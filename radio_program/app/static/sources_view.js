import { api } from "./api.js";
import { countChildContents, rootSourcesOnly } from "./content_summary.js";
import { clearEl, el } from "./dom.js";
import { t } from "./i18n.js";
import { exportIcon } from "./icons.js";
import {
  buildRescanButton, buildSourceFilterBar, defaultSourceFilter,
  filterAndSortSources, sourceTypeLabel,
} from "./source_filter.js";

function triggerSourcesExport() {
  const link = el("a", {
    href: api.exportSourcesUrl(),
    download: "radio-sources.json",
  });
  document.body.appendChild(link);
  link.click();
  link.remove();
}

export function renderSourcesView(root, state, actions) {
  clearEl(root);
  const filter = state.sourcesFilter || defaultSourceFilter();
  state.sourcesFilter = filter;
  const listEl = el("div", { className: "card-grid" });
  const redraw = () => populateSourceCards(listEl, state, filter, actions);
  root.appendChild(
    el("div", { className: "toolbar" }, [
      el("h2", { text: t("sources_tab") }),
      el("div", { className: "row" }, [
        el(
          "button",
          {
            className: "header-icon-btn",
            title: t("export_sources"),
            "aria-label": t("export_sources"),
            onClick: triggerSourcesExport,
          },
          [exportIcon()]
        ),
        el("button", {
          className: "btn-primary",
          text: t("add_source"),
          onClick: () => actions.openSourceForm(null),
        }),
      ]),
    ])
  );
  root.appendChild(buildSourceFilterBar(filter, redraw));
  root.appendChild(listEl);
  redraw();
}

function populateSourceCards(listEl, state, filter, actions) {
  clearEl(listEl);
  const roots = rootSourcesOnly(state.sources);
  const shown = filterAndSortSources(roots, filter);
  if (!shown.length) {
    listEl.appendChild(
      el("div", { className: "muted", text: t("no_matching_sources") })
    );
    return;
  }
  for (const src of shown) {
    const cnt = countChildContents(state.sources, src.id);
    listEl.appendChild(buildSourceCard(src, cnt, actions));
  }
}

function buildSourceCard(src, childCount, actions) {
  const detail = src.type === "file" ? src.path || "/" : src.url || "";
  const sub = detail
    ? `${sourceTypeLabel(src.type)} · ${detail}`
    : sourceTypeLabel(src.type);
  const btns = src.type === "file" ? [buildRescanButton(src)] : [];
  btns.push(
    el("button", {
      text: t("add_content_short"),
      onClick: () => actions.openContentForm(null, src.id),
    }),
    el("button", {
      text: t("edit"),
      onClick: () => actions.openSourceForm(src),
    }),
    el("button", {
      className: "btn-danger",
      text: t("delete"),
      onClick: () => actions.deleteSource(src),
    })
  );
  return el("article", { className: "card" }, [
    el("div", { className: "toolbar" }, [
      el("strong", { text: src.name }),
      childCount > 0
        ? el("span", {
            className: "badge badge-content",
            text: t("content_count_badge", { count: childCount }),
          })
        : null,
    ]),
    el("div", { className: "muted list-sub", text: sub }),
    el("div", { className: "card-actions" }, btns),
  ]);
}
