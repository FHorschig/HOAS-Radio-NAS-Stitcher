import { api } from "./api.js";
import { setLang } from "./i18n.js";
import { stopSongPreviewNow } from "./song_preview_ctrl.js";

export function buildPlaybackActions(ctx) {
  const { state, previewAudio: audio, runAction, refreshStatus, render } = ctx;
  return {
    vote: (val) =>
      runAction(async () => {
        const st = state.status;
        await api.vote({
          program_id: st.active_program_id,
          file_path: st.current_file_path,
          source_id: st.active_source_id,
          vote: val,
        });
        await refreshStatus();
      }),
    skipSlot: () => runAction(() => api.skipSlot().then(refreshStatus)),
    skipSong: () => runAction(() => api.skipSong().then(refreshStatus)),
    toggleListen: () => {
      if (state.listening) {
        audio.pause();
        audio.removeAttribute("src");
        audio.load();
        state.listening = false;
      } else {
        if (state.songPreview?.filePath) stopSongPreviewNow(ctx, false);
        audio.src = `./stream.mp3?t=${Date.now()}`;
        audio.play().catch(() => {});
        state.listening = true;
      }
      render.header();
      if (state.view === "programs" || state.view === "songs") {
        render.main();
      }
    },
    toggleCast: async () => {
      state.castOpen = !state.castOpen;
      if (state.castOpen) {
        await runAction(async () => {
          state.castData = await api.listCastDevices(true);
        });
      }
      render.header();
      render.cast();
    },
    closeCast: () => {
      if (!state.castOpen) return;
      state.castOpen = false;
      render.header();
      render.cast();
    },
    refreshCast: () =>
      runAction(async () => {
        state.castData = await api.discoverCast();
        render.header();
        render.cast();
      }),
    refreshCastQuiet: async () => {
      try {
        state.castData = await api.listCastDevices();
        render.header();
        if (state.castOpen) {
          render.cast();
        }
      } catch {
        // Ignore quiet cast polling errors when offline.
      }
    },
    castPlay: (id) =>
      runAction(async () => {
        await api.castPlay(id);
        state.castData = await api.listCastDevices();
        render.header();
        render.cast();
      }),
    castStop: (id) =>
      runAction(async () => {
        await api.castStop(id);
        state.castData = await api.listCastDevices();
        render.header();
        render.cast();
      }),
    setLanguage: (lang) =>
      runAction(async () => {
        setLang(lang);
        await api.setLanguage(lang);
        render.all();
      }),
  };
}
