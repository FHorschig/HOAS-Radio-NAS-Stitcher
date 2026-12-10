import { api } from "./api.js";
import { countChildContents, rootSourcesOnly } from "./content_summary.js";
import { clearEl, el } from "./dom.js";
import { t } from "./i18n.js";
import { exportIcon } from "./icons.js";
import {
  addIcon,
  deleteIcon,
  editIcon,
  playlistAddIcon,
} from "./icons_actions.js";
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
        el(
          "button",
          {
            className: "header-icon-btn btn-primary",
            title: t("add_source"),
            "aria-label": t("add_source"),
            onClick: () => actions.openSourceForm(null),
          },
          [addIcon()]
        ),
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
  const statusEl = el("div", { className: "badge", hidden: true });
  const onRescan = (ok, msg) => {
    statusEl.className = ok ? "badge badge-ok" : "badge badge-err";
    statusEl.textContent = msg;
    statusEl.hidden = false;
  };
  const btns = src.type === "file" ? [buildRescanButton(src, onRescan)] : [];
  btns.push(
    el(
      "button",
      {
        className: "header-icon-btn",
        title: t("add_content_short"),
        "aria-label": t("add_content_short"),
        onClick: () => actions.openContentForm(null, src.id),
      },
      [playlistAddIcon()]
    ),
    el(
      "button",
      {
        className: "header-icon-btn",
        title: t("edit"),
        "aria-label": t("edit"),
        onClick: () => actions.openSourceForm(src),
      },
      [editIcon()]
    ),
    el(
      "button",
      {
        className: "header-icon-btn btn-danger",
        title: t("delete"),
        "aria-label": t("delete"),
        onClick: () => actions.deleteSource(src),
      },
      [deleteIcon()]
    )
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
    statusEl,
    el("div", { className: "card-actions" }, btns),
  ]);
}
