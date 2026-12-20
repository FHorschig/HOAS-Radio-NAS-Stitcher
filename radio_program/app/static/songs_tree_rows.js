import { el } from "./dom.js";
import { t } from "./i18n.js";
import { pauseIcon, playIcon } from "./icons.js";
import {
  folderIcon,
  infoIcon,
  playlistAddIcon,
  starRateIcon,
} from "./icons_actions.js";
import {
  formatSongDuration,
  songRatingLevel,
  sortSongDirs,
  sortSongFiles,
} from "./songs_tree_model.js";

function ratingPill(song) {
  const lvl = songRatingLevel(song);
  if (lvl < 0) {
    return el("span", { className: "badge rating-pill-dislike", text: "👎" });
  }
  if (lvl === 0) return null;
  return el("span", {
    className: "badge rating-pill-like",
    text: `👍${lvl}`,
  });
}

function renderDirRow(ctx, node, depth, open) {
  const { state, actions, redraw } = ctx;
  const st = node.stats;
  const unratedBadge =
    st.unrated > 0
      ? el("span", {
          className: "badge badge-warn",
          text: t("songs_unrated_badge", { count: st.unrated }),
        })
      : null;
  const rateLbl =
    st.unrated > 0 ? t("songs_rate_folder") : t("songs_all_rated");
  const rateBtn = el(
    "button",
    {
      type: "button",
      className: "header-icon-btn",
      title: rateLbl,
      "aria-label": rateLbl,
      disabled: st.unrated === 0,
      onClick: () => actions.openFolderRate(node),
    },
    [starRateIcon()]
  );
  const chev = el("button", {
    type: "button",
    className: "tree-chevron",
    text: open ? "▾" : "▸",
    onClick: () => {
      if (state.songsUi.expanded.has(node.path)) {
        state.songsUi.expanded.delete(node.path);
      } else {
        state.songsUi.expanded.add(node.path);
      }
      redraw();
    },
  });
  return el(
    "div",
    {
      className: "tree-row song-dir-row",
      style: `padding-left:${depth * 16 + 6}px`,
    },
    [
      chev,
      folderIcon(),
      el("strong", { className: "tree-label", text: node.name }),
      el("span", { className: "muted", text: String(st.total) }),
      unratedBadge,
      rateBtn,
    ]
  );
}

function renderSongRow(ctx, song, depth) {
  const { state, actions } = ctx;
  const pv = state.songPreview;
  const isPv = pv?.filePath === song.file_path && pv?.playing;
  const fullQ =
    (state.songsData?.manual_queue_count || 0) >=
    (state.songsData?.manual_queue_limit || 5);
  const dur = formatSongDuration(song.duration_sec);
  const plays = song.play_count > 0 ? `${song.play_count}×` : "";
  const meta = el("div", { className: "song-meta-row" }, [
    ratingPill(song),
    dur ? el("span", { className: "muted", text: dur }) : null,
    plays ? el("span", { className: "muted", text: plays }) : null,
  ]);
  const mainBtn = el(
    "button",
    {
      type: "button",
      className: "song-title-btn",
      onClick: () => actions.openSongDetails(song),
    },
    [el("span", { className: "song-title-text", text: song.title }), meta]
  );
  const pvLbl = t(isPv ? "songs_preview_pause" : "songs_preview_play");
  const rowCls = isPv
    ? "tree-row song-row song-row-playing"
    : "tree-row song-row";
  return el(
    "div",
    { className: rowCls, style: `padding-left:${depth * 16 + 10}px` },
    [
      el(
        "button",
        {
          type: "button",
          className: isPv ? "header-icon-btn btn-active" : "header-icon-btn",
          title: pvLbl,
          "aria-label": pvLbl,
          onClick: () => actions.toggleSongPreview(song),
        },
        [isPv ? pauseIcon() : playIcon()]
      ),
      mainBtn,
      el(
        "button",
        {
          type: "button",
          className: "header-icon-btn",
          title: t("songs_rate_btn"),
          "aria-label": t("songs_rate_btn"),
          onClick: () => actions.openSongRate(song),
        },
        [starRateIcon()]
      ),
      el(
        "button",
        {
          type: "button",
          className: "header-icon-btn",
          title: t("songs_details_btn"),
          "aria-label": t("songs_details_btn"),
          onClick: () => actions.openSongDetails(song),
        },
        [infoIcon()]
      ),
      el(
        "button",
        {
          type: "button",
          className: "header-icon-btn btn-primary",
          title: t("queue_now"),
          "aria-label": t("queue_now"),
          disabled: fullQ,
          onClick: () => actions.queueBrowserSong(song),
        },
        [playlistAddIcon()]
      ),
    ]
  );
}

export function appendSongNodes(ctx, node, depth, forceOpen, target) {
  const dirs = sortSongDirs([...node.dirs.values()], ctx.state.songsUi.sort);
  for (const d of dirs) {
    const open = forceOpen || ctx.state.songsUi.expanded.has(d.path);
    target.appendChild(renderDirRow(ctx, d, depth, open));
    if (open) appendSongNodes(ctx, d, depth + 1, forceOpen, target);
  }
  const files = sortSongFiles(node.files, ctx.state.songsUi.sort);
  for (const f of files) target.appendChild(renderSongRow(ctx, f, depth));
}
