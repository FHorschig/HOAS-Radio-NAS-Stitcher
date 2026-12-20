import { clearEl, el } from "./dom.js";
import { t } from "./i18n.js";
import {
  refreshIcon,
  starRateIcon,
  unfoldLessIcon,
  unfoldMoreIcon,
} from "./icons_actions.js";
import { renderSongPreviewBar } from "./song_preview_bar.js";
import {
  buildSongDirTree,
  filterSongTree,
  hasAnyExpandedSongDir,
  setAllSongDirsExpanded,
} from "./songs_tree_model.js";
import { appendSongNodes } from "./songs_tree_rows.js";
import { makeSelect } from "./source_filter.js";

function buildSourcePicker(state, actions) {
  const roots = (state.sources || []).filter(
    (s) => s.type === "file" && !s.parent_source_id
  );
  if (roots.length <= 1) return null;
  return makeSelect(
    roots.map((s) => [s.id, s.name]),
    state.songsSourceId || roots[0].id,
    (v) => actions.selectSongsSource(v)
  );
}

function buildToolbar(state, actions, fullRoot, redraw) {
  const toggleBtn = fullRoot.dirs.size
    ? el("button", {
        type: "button",
        className: "header-icon-btn songs-expand-btn",
        onClick: () => {
          const open = !hasAnyExpandedSongDir(
            fullRoot,
            state.songsUi.expanded
          );
          setAllSongDirsExpanded(fullRoot, state.songsUi.expanded, open);
          redraw();
        },
      })
    : null;
  const refreshBtn = el(
    "button",
    {
      type: "button",
      className: "header-icon-btn",
      title: t("refresh_short"),
      "aria-label": t("refresh_short"),
      disabled: Boolean(state.songsLoading),
      onClick: () => actions.loadSongsView(true),
    },
    [refreshIcon()]
  );
  return {
    toggleBtn,
    el: el("div", { className: "toolbar" }, [
      el("h2", { text: t("songs_heading") }),
      el("div", { className: "row" }, [
        buildSourcePicker(state, actions),
        toggleBtn,
        refreshBtn,
      ]),
    ]),
  };
}

function buildFilterBar(ui, redraw) {
  const searchIn = el("input", {
    type: "search",
    className: "filter-search",
    value: ui.query || "",
    placeholder: t("songs_search_placeholder"),
    onInput: (e) => {
      ui.query = e.target.value;
      redraw();
    },
  });
  const filterSel = makeSelect(
    [
      ["all", t("songs_filter_all")],
      ["unrated", t("songs_filter_unrated")],
      ["liked", t("songs_filter_liked")],
      ["disliked", t("songs_filter_disliked")],
    ],
    ui.filter || "all",
    (v) => {
      ui.filter = v;
      redraw();
    }
  );
  const sortSel = makeSelect(
    [
      ["name_asc", t("songs_sort_name_asc")],
      ["name_desc", t("songs_sort_name_desc")],
      ["rating_desc", t("songs_sort_rating_desc")],
      ["unrated_first", t("songs_sort_unrated_first")],
      ["plays_desc", t("songs_sort_plays_desc")],
    ],
    ui.sort || "name_asc",
    (v) => {
      ui.sort = v;
      redraw();
    }
  );
  return el("div", { className: "filter-bar" }, [
    searchIn,
    filterSel,
    sortSel,
  ]);
}

function syncExpandBtn(btn, fullRoot, expanded) {
  if (!btn) return;
  const anyOpen = hasAnyExpandedSongDir(fullRoot, expanded);
  const lbl = t(anyOpen ? "collapse_all" : "expand_all");
  btn.title = lbl;
  btn.setAttribute("aria-label", lbl);
  clearEl(btn);
  btn.appendChild(anyOpen ? unfoldLessIcon() : unfoldMoreIcon());
}

export function renderSongsView(root, state, actions) {
  const prevList = root.querySelector?.(".songs-tree-list");
  const prevScroll = prevList ? prevList.scrollTop : 0;
  clearEl(root);
  const songs = state.songsData?.songs || [];
  const fullRoot = buildSongDirTree(songs);
  const listEl = el("div", { className: "songs-tree-list" });
  const pvEl = el("div", { className: "song-preview-host" });
  const tb = buildToolbar(state, actions, fullRoot, () => redraw());
  const redraw = () => {
    syncExpandBtn(tb.toggleBtn, fullRoot, state.songsUi.expanded);
    const keep = listEl.scrollTop || 0;
    const frag = document.createDocumentFragment();
    const force =
      Boolean((state.songsUi.query || "").trim()) ||
      state.songsUi.filter !== "all";
    const shown = filterSongTree(
      fullRoot,
      state.songsUi.query,
      state.songsUi.filter
    );
    if (!shown || (!shown.dirs.size && !shown.files.length)) {
      frag.appendChild(
        el("div", { className: "muted", text: t("songs_no_matches") })
      );
    } else {
      appendSongNodes({ state, actions, redraw }, shown, 0, force, frag);
    }
    listEl.replaceChildren(frag);
    listEl.scrollTop = keep;
  };
  root.appendChild(tb.el);
  if (state.songsError) {
    root.appendChild(
      el("div", { className: "info-callout", text: state.songsError })
    );
    return;
  }
  if (state.songsLoading && !state.songsData) {
    root.appendChild(
      el("div", { className: "muted", text: t("loading_items") })
    );
    return;
  }
  if (!state.songsData?.source_id) {
    root.appendChild(
      el("div", { className: "muted", text: t("songs_no_sources") })
    );
    return;
  }
  const st = fullRoot.stats;
  const qCnt = state.songsData.manual_queue_count || 0;
  const qLim = state.songsData.manual_queue_limit || 5;
  root.appendChild(buildFilterBar(state.songsUi, redraw));
  root.appendChild(
    el("div", { className: "toolbar songs-summary-bar" }, [
      el("div", { className: "row" }, [
        el("span", {
          className: "muted",
          text: t("songs_summary", { total: st.total, unrated: st.unrated }),
        }),
        el("span", {
          className: qCnt >= qLim ? "badge badge-warn" : "badge badge-manual",
          text: t("queue_now_limit", { count: qCnt, max: qLim }),
        }),
      ]),
      el(
        "button",
        {
          type: "button",
          className: "row",
          disabled: st.unrated === 0,
          onClick: () =>
            actions.openFolderRate({
              path: "",
              name: state.songsData.source_name,
              stats: st,
            }),
        },
        [starRateIcon(), el("span", { text: t("songs_rate_root_folder") })]
      ),
    ])
  );
  renderSongPreviewBar(pvEl, state, actions);
  root.appendChild(pvEl);
  if (!songs.length) {
    root.appendChild(el("div", { className: "muted", text: t("songs_empty") }));
    return;
  }
  redraw();
  listEl.scrollTop = prevScroll;
  root.appendChild(listEl);
}
