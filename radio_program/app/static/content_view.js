import {
  contentItemsOnly,
  formatContentSummary,
  rootSourcesOnly,
} from "./content_summary.js";
import { clearEl, el } from "./dom.js";
import { t } from "./i18n.js";
import {
  addIcon,
  deleteIcon,
  downloadIcon,
  editIcon,
  scheduleIcon,
} from "./icons_actions.js";
import {
  buildSourceFilterBar,
  defaultSourceFilter,
  filterAndSortSources,
  sourceTypeLabel,
} from "./source_filter.js";

export function renderContentView(root, state, actions) {
  clearEl(root);
  const filter = state.contentFilter || defaultSourceFilter();
  state.contentFilter = filter;
  const listRoot = el("div", { className: "card-grid" });
  const hasRoots = rootSourcesOnly(state.sources).length > 0;
  const redraw = () => populateContentGrid(listRoot, state, filter, actions);
  root.appendChild(
    el("div", { className: "toolbar" }, [
      el("h2", { text: t("content_heading") }),
      el("div", { className: "row" }, [
        el(
          "button",
          {
            className: "header-icon-btn btn-primary",
            disabled: !hasRoots,
            title: t("new_content"),
            "aria-label": t("new_content"),
            onClick: () => actions.openContentForm(null),
          },
          [addIcon()]
        ),
      ]),
    ])
  );
  root.appendChild(buildSourceFilterBar(filter, redraw, true, false));
  root.appendChild(listRoot);
  redraw();
}

function populateContentGrid(listRoot, state, filter, actions) {
  clearEl(listRoot);
  const allContents = contentItemsOnly(state.sources);
  const srcMap = new Map(state.sources.map((s) => [s.id, s]));
  const shown = filterAndSortSources(allContents, filter);
  if (!shown.length) {
    const key = allContents.length ? "no_matching_content" : "content_empty";
    listRoot.appendChild(el("div", { className: "muted", text: t(key) }));
    return;
  }
  for (const item of shown) {
    listRoot.appendChild(renderContentCard(item, srcMap, actions));
  }
}

function cardIconBtn(svg, label, onClick, cls = "header-icon-btn") {
  return el(
    "button",
    { className: cls, title: label, "aria-label": label, onClick },
    [svg]
  );
}

function renderContentCard(item, srcMap, actions) {
  const hasRadioWin =
    item.type === "radio" && Boolean(item.content_config?.radio_window);
  const btns = [];
  if (hasRadioWin) {
    btns.push(
      cardIconBtn(
        scheduleIcon(),
        t("quick_add_schedule"),
        () => actions.quickAddContentSlot(item),
        "header-icon-btn btn-primary"
      )
    );
  }
  if (item.type === "podcast" && item.content_config?.precache_episodes) {
    btns.push(
      cardIconBtn(downloadIcon(), t("precache_now"), () =>
        actions.precacheContent(item)
      )
    );
  }
  btns.push(
    cardIconBtn(editIcon(), t("edit"), () => actions.openContentForm(item)),
    cardIconBtn(
      deleteIcon(),
      t("delete"),
      () => actions.deleteContent(item),
      "header-icon-btn btn-danger"
    )
  );
  return el("article", { className: "card" }, [
    el("div", { className: "toolbar" }, [
      el("strong", { text: item.name }),
      el("div", { className: "row" }, [
        el("span", {
          className: "badge badge-content",
          text: t("content_badge"),
        }),
        el("span", {
          className: `badge badge-${item.type}`,
          text: sourceTypeLabel(item.type),
        }),
      ]),
    ]),
    el("div", {
      className: "muted",
      text: formatContentSummary(item, srcMap),
    }),
    el("div", { className: "card-actions" }, btns),
  ]);
}
