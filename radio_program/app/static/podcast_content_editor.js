import { clearEl, el } from "./dom.js";
import { t } from "./i18n.js";
import { refreshIcon } from "./icons_actions.js";
import { makeSelect } from "./source_filter.js";

export function buildPodcastContentEditor(draft, modal, loadEps, rerender) {
  const modeSel = makeSelect(
    [
      ["filter", t("podcast_mode_filter")],
      ["episodes", t("podcast_mode_episodes")],
    ],
    draft.podcast_mode,
    (v) => {
      draft.podcast_mode = v;
      rerender();
      if (v === "episodes") {
        loadEps(false);
      }
    }
  );
  const orders = [
    ["newest_first", t("order_newest")],
    ["oldest_first", t("order_oldest")],
  ];
  const filters = [
    ["today", t("filter_today")],
    ["this_week", t("filter_week")],
    ["this_month", t("filter_month")],
    ["this_year", t("filter_year")],
    ["all", t("filter_all")],
  ];
  const body =
    draft.podcast_mode === "episodes"
      ? buildEpisodeChecklist(draft, modal, loadEps)
      : el("div", { className: "field" }, [
          el("label", { text: t("podcast_filter") }),
          makeSelect(filters, draft.podcast_age_filter, (v) => {
            draft.podcast_age_filter = v;
          }),
        ]);
  const precacheCb = el("input", {
    type: "checkbox",
    checked: Boolean(draft.precache_episodes),
    onChange: () => {
      draft.precache_episodes = precacheCb.checked;
    },
  });
  return el("div", { className: "field content-sub-box" }, [
    el("div", { className: "form-grid" }, [
      el("div", { className: "field" }, [
        el("label", { text: t("podcast_content_mode") }),
        modeSel,
      ]),
      el("div", { className: "field" }, [
        el("label", { text: t("podcast_order") }),
        makeSelect(orders, draft.podcast_order, (v) => {
          draft.podcast_order = v;
        }),
      ]),
    ]),
    body,
    el("label", { className: "check-row" }, [
      precacheCb,
      el("span", { text: t("precache_episodes_label") }),
    ]),
    el("div", { className: "muted", text: t("precache_episodes_hint") }),
  ]);
}

function buildEpisodeChecklist(draft, modal, loadEps) {
  const pid = draft.parent_source_id;
  if (modal.loadingParentId === pid) {
    return el("div", { className: "muted", text: t("loading_items") });
  }
  if (modal.loadError) {
    return el("div", { className: "badge badge-err", text: modal.loadError });
  }
  const eps = modal.epCache.get(pid) || [];
  const listEl = el("div", { className: "list-scroll" });
  const countEl = el("div", { className: "muted" });
  const draw = () => renderEpisodeRows(draft, modal, eps, listEl, countEl);
  draw();
  return el("div", { className: "field" }, [
    el("div", { className: "filter-bar" }, [
      el("input", {
        type: "search",
        className: "filter-search",
        value: modal.epQuery || "",
        placeholder: t("search_episodes"),
        onInput: (e) => {
          modal.epQuery = e.target.value;
          draw();
        },
      }),
      el(
        "button",
        {
          type: "button",
          className: "header-icon-btn",
          title: t("refresh_short"),
          "aria-label": t("refresh_short"),
          onClick: () => loadEps(true),
        },
        [refreshIcon()]
      ),
    ]),
    countEl,
    listEl,
  ]);
}

function renderEpisodeRows(draft, modal, eps, listEl, countEl) {
  const prevScroll = listEl.scrollTop || 0;
  const modalBox = listEl.closest?.(".modal-box");
  const prevModal = modalBox ? modalBox.scrollTop : 0;
  const q = (modal.epQuery || "").trim().toLowerCase();
  const sel = new Set(draft.episode_guids);
  countEl.textContent = t("episodes_selected_count", {
    selected: sel.size,
    total: eps.length,
  });
  const shown = q
    ? eps.filter((ep) => ep.title.toLowerCase().includes(q))
    : eps;
  const frag = document.createDocumentFragment();
  for (const ep of shown) {
    const cb = el("input", {
      type: "checkbox",
      checked: sel.has(ep.guid),
      onChange: () => {
        if (cb.checked) {
          if (!draft.episode_guids.includes(ep.guid)) {
            draft.episode_guids.push(ep.guid);
          }
        } else {
          draft.episode_guids = draft.episode_guids.filter(
            (g) => g !== ep.guid
          );
        }
        renderEpisodeRows(draft, modal, eps, listEl, countEl);
      },
    });
    const dt = ep.published_at ? ep.published_at.slice(0, 10) : "";
    frag.appendChild(
      el("label", { className: "list-item ep-row" }, [
        cb,
        el("div", { className: "list-item-main" }, [
          el("div", { text: ep.title }),
          dt ? el("div", { className: "muted list-sub", text: dt }) : null,
        ]),
      ])
    );
  }
  if (listEl.replaceChildren) {
    listEl.replaceChildren(frag);
  } else {
    clearEl(listEl);
    listEl.appendChild(frag);
  }
  listEl.scrollTop = prevScroll;
  if (modalBox) modalBox.scrollTop = prevModal;
}
