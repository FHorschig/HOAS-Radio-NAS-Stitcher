import { t } from "./i18n.js";
import { songsApi } from "./songs_api.js";
import { syncPreviewBarDom } from "./song_preview_bar.js";

function bindPreviewEvents(ctx, audio) {
  const { state, notify, render } = ctx;
  if (!audio || audio._songsPreviewBound) return;
  audio._songsPreviewBound = true;
  audio.addEventListener("timeupdate", () => {
    state.songPreview.currentTime = audio.currentTime || 0;
    if (Number.isFinite(audio.duration) && audio.duration > 0) {
      state.songPreview.duration = audio.duration;
    }
    syncPreviewBarDom(state);
  });
  audio.addEventListener("loadedmetadata", () => {
    if (Number.isFinite(audio.duration) && audio.duration > 0) {
      state.songPreview.duration = audio.duration;
    }
    syncPreviewBarDom(state);
  });
  audio.addEventListener("ended", () => {
    state.songPreview.playing = false;
    state.songPreview.currentTime = 0;
    syncPreviewBarDom(state);
  });
  audio.addEventListener("error", () => {
    if (!state.songPreview.filePath) return;
    state.songPreview.playing = false;
    notify(t("songs_preview_error"), true);
    render.main();
  });
}

function pauseLiveIfPlaying(state, previewAudio) {
  if (!state.listening) return false;
  previewAudio.pause();
  previewAudio.removeAttribute("src");
  previewAudio.load();
  state.listening = false;
  return true;
}

function resumeLiveIfNeeded(state, previewAudio) {
  if (state.listening) return;
  previewAudio.src = `./stream.mp3?t=${Date.now()}`;
  previewAudio.play().catch(() => {});
  state.listening = true;
}

export function stopSongPreviewNow(ctx, restoreLive = true) {
  const { state, previewAudio, songPreviewAudio, render } = ctx;
  const pv = state.songPreview;
  if (!pv || (!pv.filePath && !pv.pausedLive)) return;
  const shouldResume = Boolean(restoreLive && pv.pausedLive);
  if (songPreviewAudio) {
    songPreviewAudio.pause();
    songPreviewAudio.removeAttribute("src");
    songPreviewAudio.load();
  }
  pv.sourceId = "";
  pv.filePath = "";
  pv.title = "";
  pv.playing = false;
  pv.currentTime = 0;
  pv.duration = 0;
  pv.pausedLive = false;
  if (shouldResume) {
    resumeLiveIfNeeded(state, previewAudio);
    render.header();
  }
}

export function buildSongPreviewActions(ctx) {
  const { state, previewAudio, songPreviewAudio, render } = ctx;
  bindPreviewEvents(ctx, songPreviewAudio);

  return {
    toggleSongPreview: (song) => {
      if (!songPreviewAudio) return;
      const pv = state.songPreview;
      const sid = state.songsData?.source_id || state.songsSourceId;
      if (pv.filePath === song.file_path && pv.sourceId === sid) {
        if (pv.playing) {
          songPreviewAudio.pause();
          pv.playing = false;
        } else {
          if (pauseLiveIfPlaying(state, previewAudio)) pv.pausedLive = true;
          songPreviewAudio.play().catch(() => {});
          pv.playing = true;
        }
      } else {
        if (pauseLiveIfPlaying(state, previewAudio)) pv.pausedLive = true;
        pv.sourceId = sid;
        pv.filePath = song.file_path;
        pv.title = song.title || song.file_path;
        pv.currentTime = 0;
        pv.duration = song.duration_sec || 0;
        pv.playing = true;
        songPreviewAudio.src = songsApi.songPreviewUrl(sid, song.file_path);
        songPreviewAudio.play().catch(() => {});
      }
      render.header();
      render.main();
      if (state.modal?.kind === "song_details") render.modal();
    },
    seekSongPreview: (sec) => {
      if (!songPreviewAudio || !Number.isFinite(sec)) return;
      songPreviewAudio.currentTime = Math.max(0, sec);
      state.songPreview.currentTime = Math.max(0, sec);
      syncPreviewBarDom(state);
    },
    stopSongPreview: (restoreLive = true) => {
      stopSongPreviewNow(ctx, restoreLive);
      if (state.view === "songs") render.main();
      if (state.modal?.kind === "song_details") render.modal();
    },
  };
}
