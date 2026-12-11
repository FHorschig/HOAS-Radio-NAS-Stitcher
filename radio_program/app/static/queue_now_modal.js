import { clearEl, el } from "./dom.js";
import { t } from "./i18n.js";
import { addIcon, closeIcon, refreshIcon } from "./icons_actions.js";

const RENDER_LIMIT = 120;
const DEBOUNCE_MS = 220;

export function renderQueueNowModal(root, state, actions) {
  const m = state.modal;
  if (!m || m.kind !== "queue_now") return;
  clearEl(root);
  const listEl = el("div", { className: "queue-now-list" });
  const box = el("div", { className: "modal-box upcoming-modal" }, [
    buildHeadRow(actions),
    buildMetaRow(m, actions),
    buildSearchBar(m, actions),
    listEl,
  ]);
  root.appendChild(box);
  renderCatalogRows(listEl, m, actions);
}

export function syncQueueNowDom(state, actions) {
  const m = state.modal;
  if (!m || m.kind !== "queue_now") return;
  const badge = document.querySelector(".queue-now-count");
  if (badge) {
    const full = m.count >= m.limit;
    badge.className = full
      ? "badge badge-warn queue-now-count"
      : "badge badge-manual queue-now-count";
    badge.textContent = t("queue_now_limit", { count: m.count, max: m.limit });
  }
  const refBtn = document.querySelector(".queue-now-refresh");
  if (refBtn) refBtn.disabled = Boolean(m.loading);
  const listEl = document.querySelector(".queue-now-list");
  if (listEl) renderCatalogRows(listEl, m, actions);
}

function buildHeadRow(actions) {
  return el("div", { className: "upcoming-head" }, [
    el("h3", { className: "upcoming-heading", text: t("queue_now") }),
    el(
      "button",
      {
        type: "button",
        className: "header-icon-btn",
        title: t("close"),
        "aria-label": t("close"),
        onClick: actions.closeQueueNow,
      },
      [closeIcon()]
    ),
  ]);
}

function buildMetaRow(m, actions) {
  const full = m.count >= m.limit;
  const cls = full
    ? "badge badge-warn queue-now-count"
    : "badge badge-manual queue-now-count";
  const countText = t("queue_now_limit", { count: m.count, max: m.limit });
  return el("div", { className: "upcoming-controls" }, [
    el("span", { className: cls, text: countText }),
    el(
      "button",
      {
        type: "button",
        className: "header-icon-btn queue-now-refresh",
        title: t("cast_refresh"),
        "aria-label": t("cast_refresh"),
        disabled: Boolean(m.loading),
        onClick: actions.refreshQueueCatalog,
      },
      [refreshIcon()]
    ),
  ]);
}

function buildSearchBar(m, actions) {
  let timer = null;
  const searchIn = el("input", {
    type: "search",
    className: "filter-search",
    value: m.query || "",
    placeholder: t("queue_now_search"),
    onInput: (e) => {
      m.query = e.target.value;
      clearTimeout(timer);
      timer = setTimeout(() => actions.searchQueueCatalog(false), DEBOUNCE_MS);
    },
  });
  const typeSel = el(
    "select",
    {
      onChange: (e) => {
        m.type = e.target.value;
        actions.searchQueueCatalog(false);
      },
    },
    [
      el("option", { value: "all", text: t("queue_now_all") }),
      el("option", { value: "file", text: t("type_file") }),
      el("option", { value: "podcast", text: t("type_podcast") }),
    ]
  );
  typeSel.value = m.type || "all";
  return el("div", { className: "filter-bar" }, [searchIn, typeSel]);
}

function renderCatalogRows(listEl, m, actions) {
  const prevScroll = listEl.scrollTop || 0;
  const frag = document.createDocumentFragment();
  if (m.loading && !(m.items || []).length) {
    frag.appendChild(
      el("div", { className: "muted", text: t("loading_items") })
    );
    listEl.replaceChildren(frag);
    return;
  }
  const shown = (m.items || []).slice(0, RENDER_LIMIT);
  if (!shown.length) {
    frag.appendChild(
      el("div", { className: "muted", text: t("queue_now_empty") })
    );
    listEl.replaceChildren(frag);
    return;
  }
  const full = m.count >= m.limit;
  for (const item of shown) {
    frag.appendChild(buildCatalogRow(item, full || Boolean(m.busy), actions));
  }
  listEl.replaceChildren(frag);
  listEl.scrollTop = prevScroll;
}

function buildCatalogRow(item, disabled, actions) {
  const isPod = item.source_type === "podcast";
  const badgeCls = isPod ? "badge badge-podcast" : "badge badge-file";
  const typeLbl = t(isPod ? "type_podcast" : "type_file");
  const dur = formatDur(item.duration_sec);
  const meta = [
    el("span", { className: badgeCls, text: typeLbl }),
    el("span", { className: "muted", text: item.source_name }),
    dur ? el("span", { className: "badge", text: dur }) : null,
  ];
  const sub =
    !isPod && item.subtitle && item.subtitle !== item.title
      ? el("div", { className: "muted list-sub", text: item.subtitle })
      : null;
  const addBtn = el(
    "button",
    {
      type: "button",
      className: "header-icon-btn btn-primary",
      title: t("queue_now"),
      "aria-label": t("queue_now"),
      disabled,
      onClick: () => actions.addManualUpcoming(item),
    },
    [addIcon()]
  );
  return el("div", { className: "list-item queue-now-row" }, [
    el("div", { className: "list-item-main" }, [
      el("div", { className: "upcoming-title", text: item.title }),
      sub,
      el("div", { className: "row" }, meta),
    ]),
    addBtn,
  ]);
}

function formatDur(sec) {
  if (!sec || sec <= 0) return "";
  const total = Math.round(sec);
  const mins = Math.floor(total / 60);
  const rem = String(total % 60).padStart(2, "0");
  return `${mins}:${rem}`;
}
