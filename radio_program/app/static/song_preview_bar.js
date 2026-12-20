import { clearEl, el } from "./dom.js";
import { t } from "./i18n.js";
import { pauseIcon, playIcon } from "./icons.js";
import {
  closeIcon,
  playlistAddIcon,
  starRateIcon,
} from "./icons_actions.js";
import { formatSongDuration } from "./songs_tree_model.js";

function clockText(cur, dur) {
  const c = formatSongDuration(cur) || "0:00";
  const d = formatSongDuration(dur) || "–:––";
  return `${c} / ${d}`;
}

export function renderSongPreviewBar(container, state, actions) {
  clearEl(container);
  const pv = state.songPreview;
  if (!pv || !pv.filePath) {
    container.hidden = true;
    return;
  }
  container.hidden = false;
  const playLbl = t(pv.playing ? "songs_preview_pause" : "songs_preview_play");
  const playBtn = el(
    "button",
    {
      type: "button",
      className: "header-icon-btn btn-primary pv-play-btn",
      title: playLbl,
      "aria-label": playLbl,
      onClick: () =>
        actions.toggleSongPreview({
          file_path: pv.filePath,
          title: pv.title,
        }),
    },
    [pv.playing ? pauseIcon() : playIcon()]
  );
  const songObj = (state.songsData?.songs || []).find(
    (s) => s.file_path === pv.filePath
  ) || { file_path: pv.filePath, title: pv.title, vote: 0, like_count: 0 };
  const maxDur = Math.max(1, Math.floor(pv.duration || 0));
  const seek = el("input", {
    type: "range",
    className: "song-preview-seek",
    min: "0",
    max: String(maxDur),
    step: "1",
    value: String(Math.floor(pv.currentTime || 0)),
    disabled: !(pv.duration > 0),
    onInput: (e) => actions.seekSongPreview(Number(e.target.value)),
  });
  const head = el("div", { className: "song-preview-head" }, [
    playBtn,
    el("span", { className: "song-preview-title", text: pv.title }),
    el("span", {
      className: "muted song-preview-time",
      text: clockText(pv.currentTime, pv.duration),
    }),
    el(
      "button",
      {
        type: "button",
        className: "header-icon-btn",
        title: t("songs_rate_btn"),
        "aria-label": t("songs_rate_btn"),
        onClick: () => actions.openSongRate(songObj),
      },
      [starRateIcon()]
    ),
    el(
      "button",
      {
        type: "button",
        className: "header-icon-btn",
        title: t("queue_now"),
        "aria-label": t("queue_now"),
        disabled:
          (state.songsData?.manual_queue_count || 0) >=
          (state.songsData?.manual_queue_limit || 5),
        onClick: () => actions.queueBrowserSong(songObj),
      },
      [playlistAddIcon()]
    ),
    el(
      "button",
      {
        type: "button",
        className: "header-icon-btn",
        title: t("close"),
        "aria-label": t("close"),
        onClick: () => actions.stopSongPreview(true),
      },
      [closeIcon()]
    ),
  ]);
  container.appendChild(el("div", { className: "song-preview-bar" }, [
    head,
    seek,
  ]));
}

export function syncPreviewBarDom(state) {
  const pv = state.songPreview;
  const bar = document.querySelector(".song-preview-bar");
  if (!bar || !pv || !pv.filePath) return;
  const timeEl = bar.querySelector(".song-preview-time");
  if (timeEl) timeEl.textContent = clockText(pv.currentTime, pv.duration);
  const seek = bar.querySelector(".song-preview-seek");
  if (seek) {
    seek.max = String(Math.max(1, Math.floor(pv.duration || 0)));
    seek.disabled = !(pv.duration > 0);
    if (document.activeElement !== seek) {
      seek.value = String(Math.floor(pv.currentTime || 0));
    }
  }
  const btn = bar.querySelector(".pv-play-btn");
  if (btn) {
    const lbl = t(pv.playing ? "songs_preview_pause" : "songs_preview_play");
    btn.title = lbl;
    btn.setAttribute("aria-label", lbl);
    clearEl(btn);
    btn.appendChild(pv.playing ? pauseIcon() : playIcon());
  }
}
