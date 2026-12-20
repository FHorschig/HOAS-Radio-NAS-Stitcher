import { clearEl, el } from "./dom.js";
import { t } from "./i18n.js";
import { pauseIcon, playIcon } from "./icons.js";
import { closeIcon, playlistAddIcon } from "./icons_actions.js";
import {
  formatFileSize,
  formatSongDuration,
  songRatingLevel,
} from "./songs_tree_model.js";

const LEVEL_CHOICES = [
  [-1, "👎", "0"],
  [0, "○", "1.0"],
  [1, "👍 1", "2.0"],
  [2, "👍 2", "2.75"],
  [3, "👍 3", "3.5"],
  [4, "👍 4", "4.25"],
];

function levelTitle(level) {
  if (level < 0) return t("songs_rating_dislike");
  if (level === 0) return t("songs_rating_unrated");
  return t("songs_rating_level", { level });
}

function modalHeader(title, onClose) {
  return el("div", { className: "upcoming-head" }, [
    el("h3", { className: "upcoming-heading", text: title }),
    el(
      "button",
      {
        type: "button",
        className: "header-icon-btn",
        title: t("close"),
        "aria-label": t("close"),
        onClick: onClose,
      },
      [closeIcon()]
    ),
  ]);
}

function buildLevelGrid(curLevel, includeZero, busy, onPick) {
  const choices = includeZero
    ? LEVEL_CHOICES
    : LEVEL_CHOICES.filter(([lvl]) => lvl !== 0);
  const btns = choices.map(([lvl, badge, weight]) => {
    const active = curLevel === lvl;
    const cls = active
      ? lvl < 0
        ? "rating-level-btn btn-danger"
        : "rating-level-btn btn-active"
      : "rating-level-btn";
    return el(
      "button",
      {
        type: "button",
        className: cls,
        disabled: Boolean(busy),
        onClick: () => onPick(lvl),
      },
      [
        el("strong", { text: badge }),
        el("span", { className: "rating-level-lbl", text: levelTitle(lvl) }),
        el("span", {
          className: "muted rating-level-wt",
          text: t("songs_rating_weight", { weight }),
        }),
      ]
    );
  });
  return el("div", { className: "rating-level-grid" }, btns);
}

function detailRow(label, value) {
  if (value === null || value === undefined || value === "") return null;
  return el("div", { className: "song-detail-row" }, [
    el("span", { className: "muted", text: label }),
    el("span", { className: "song-detail-val", text: String(value) }),
  ]);
}

export function renderSongDetailsModal(root, state, actions) {
  const m = state.modal;
  if (!m || m.kind !== "song_details") return;
  clearEl(root);
  const d = m.details;
  const title = d?.title || m.song.title || m.song.file_path;
  const body = [];
  if (m.loading && !d) {
    body.push(el("div", { className: "muted", text: t("loading_items") }));
  } else if (!d) {
    body.push(el("div", { className: "muted", text: t("songs_load_error") }));
  } else {
    const pvActive =
      state.songPreview?.filePath === d.file_path &&
      state.songPreview?.playing;
    const fullQueue =
      (state.songsData?.manual_queue_count || 0) >=
      (state.songsData?.manual_queue_limit || 5);
    const curLevel = songRatingLevel(d);
    const playText =
      d.play_count > 0
        ? `${d.play_count}× (${(d.last_played_at || "").slice(0, 10)})`
        : t("songs_never_played");
    body.push(
      el("div", { className: "row" }, [
        el(
          "button",
          {
            type: "button",
            className: "btn-primary row",
            onClick: () =>
              actions.toggleSongPreview({
                file_path: d.file_path,
                title: d.title,
              }),
          },
          [
            pvActive ? pauseIcon() : playIcon(),
            el("span", {
              text: t(pvActive ? "songs_preview_pause" : "songs_preview_play"),
            }),
          ]
        ),
        el(
          "button",
          {
            type: "button",
            className: "row",
            disabled: fullQueue,
            onClick: () =>
              actions.queueBrowserSong({
                file_path: d.file_path,
                title: d.title,
              }),
          },
          [playlistAddIcon(), el("span", { text: t("queue_now") })]
        ),
      ]),
      el("div", { className: "song-details-grid" }, [
        detailRow(t("songs_field_artist"), d.artist),
        detailRow(t("songs_field_album"), d.album),
        detailRow(t("songs_field_year"), d.year),
        detailRow(t("songs_field_genre"), d.genre),
        detailRow(
          t("songs_field_duration"),
          formatSongDuration(d.duration_sec)
        ),
        detailRow(t("songs_field_format"), d.format_name),
        detailRow(
          t("songs_field_bitrate"),
          d.bitrate_kbps ? `${d.bitrate_kbps} kbps` : ""
        ),
        detailRow(t("songs_field_size"), formatFileSize(d.file_size_bytes)),
        detailRow(t("songs_field_source"), d.source_name),
        detailRow(t("songs_field_path"), d.file_path),
        detailRow(t("songs_field_plays"), playText),
        detailRow(t("songs_field_rating"), levelTitle(curLevel)),
        detailRow(
          t("songs_field_weight"),
          `${Number(d.effective_weight ?? 1).toFixed(2)}×`
        ),
      ]),
      el("div", { className: "field" }, [
        el("label", { text: t("songs_rate_btn") }),
        buildLevelGrid(curLevel, true, m.busy, (lvl) =>
          actions.rateSongLevel(d.source_id, d.file_path, lvl)
        ),
      ])
    );
  }
  root.appendChild(
    el("div", { className: "modal-box content-modal" }, [
      modalHeader(title, actions.closeSongModal),
      ...body,
    ])
  );
}

export function renderSongRateModal(root, state, actions) {
  const m = state.modal;
  if (!m || m.kind !== "song_rate") return;
  clearEl(root);
  const curLevel = songRatingLevel(m.song);
  root.appendChild(
    el("div", { className: "modal-box confirm-box" }, [
      modalHeader(t("songs_rate_song_title"), actions.closeSongModal),
      el("div", { className: "upcoming-title", text: m.song.title }),
      buildLevelGrid(curLevel, true, m.busy, (lvl) =>
        actions.rateSongLevel(m.sourceId, m.song.file_path, lvl)
      ),
    ])
  );
}

function folderScopeToggle(m, actions) {
  const mk = (active, txt, ov) =>
    el("button", {
      type: "button",
      className: active ? "btn-active" : "",
      "aria-pressed": active ? "true" : "false",
      disabled: Boolean(m.busy),
      onClick: () => actions.setFolderRateScope(ov),
      text: txt,
    });
  return el("div", { className: "folder-scope-toggle", role: "group" }, [
    mk(!m.overwriteRated, `${t("songs_scope_unrated")} (${m.unrated})`, false),
    mk(Boolean(m.overwriteRated), `${t("songs_scope_all")} (${m.total})`, true),
  ]);
}

export function renderFolderRateModal(root, state, actions) {
  const m = state.modal;
  if (!m || m.kind !== "folder_rate") return;
  clearEl(root);
  const ov = Boolean(m.overwriteRated);
  const name = m.folderName || t("folder_root");
  const hint = ov
    ? t("songs_rate_folder_hint_all", { total: m.total })
    : m.unrated === 0
      ? t("songs_all_rated")
      : t("songs_rate_folder_hint", { unrated: m.unrated, total: m.total });
  const off = Boolean(m.busy) || (!ov && m.unrated === 0);
  const title = t("songs_rate_folder_title", { name });
  root.appendChild(
    el("div", { className: "modal-box confirm-box" }, [
      modalHeader(title, actions.closeSongModal),
      folderScopeToggle(m, actions),
      el("p", { className: "info-callout", text: hint }),
      buildLevelGrid(null, ov, off, (lvl) =>
        actions.rateFolderLevel(m.sourceId, m.folderPath, lvl, ov)
      ),
    ])
  );
}
