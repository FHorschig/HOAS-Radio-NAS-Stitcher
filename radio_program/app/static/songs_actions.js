import { api } from "./api.js";
import { t } from "./i18n.js";
import { songsApi } from "./songs_api.js";
import {
  buildSongPreviewActions,
  stopSongPreviewNow,
} from "./song_preview_ctrl.js";

function patchSongInState(state, voteRes) {
  const list = state.songsData?.songs;
  if (!list) return;
  const item = list.find((s) => s.file_path === voteRes.file_path);
  if (!item) return;
  item.vote = voteRes.vote;
  item.like_count = voteRes.like_count;
  item.hotness = voteRes.hotness;
  item.effective_weight = voteRes.effective_weight;
}

function defaultFileSourceId(state) {
  const roots = (state.sources || []).filter(
    (s) => s.type === "file" && !s.parent_source_id
  );
  if (state.songsSourceId && roots.some((s) => s.id === state.songsSourceId)) {
    return state.songsSourceId;
  }
  return roots[0]?.id || "";
}

export function buildSongActions(ctx) {
  const { state, runAction, notify, refreshStatus, render } = ctx;
  const preview = buildSongPreviewActions(ctx);

  const loadSongsView = async (refresh = false) => {
    state.songsLoading = true;
    state.songsError = "";
    if (!state.songsSourceId) {
      state.songsSourceId = defaultFileSourceId(state);
    }
    if (state.view === "songs") render.main();
    try {
      const res = await songsApi.getSongTree(state.songsSourceId, refresh);
      state.songsData = res;
      if (res.source_id) state.songsSourceId = res.source_id;
    } catch (err) {
      state.songsError = err.message || t("songs_load_error");
    } finally {
      state.songsLoading = false;
      if (state.view === "songs") render.main();
    }
  };

  const rateSongLevel = async (sourceId, filePath, level) => {
    if (state.modal) {
      state.modal.busy = true;
      render.modal();
    }
    await runAction(async () => {
      const res = await songsApi.rateSong({
        source_id: sourceId,
        file_path: filePath,
        level,
      });
      patchSongInState(state, res);
      if (state.modal?.kind === "song_details" && state.modal.details) {
        Object.assign(state.modal.details, {
          vote: res.vote,
          like_count: res.like_count,
          hotness: res.hotness,
          effective_weight: res.effective_weight,
        });
      }
      if (state.modal?.kind === "song_rate") state.modal = null;
      await refreshStatus();
      render.main();
    }, t("saved_ok"));
    if (state.modal) state.modal.busy = false;
    render.modal();
  };

  const rateFolderLevel = async (
    sourceId,
    folderPath,
    level,
    overwriteRated
  ) => {
    const overwrite = Boolean(overwriteRated);
    if (state.modal) {
      state.modal.busy = true;
      render.modal();
    }
    let summary = "";
    const ok = await runAction(async () => {
      const res = await songsApi.rateFolder({
        source_id: sourceId,
        folder_path: folderPath,
        level,
        overwrite_rated: overwrite,
      });
      for (const vr of res.updated_votes || []) patchSongInState(state, vr);
      summary = overwrite
        ? t("songs_rate_folder_done_all", { rated: res.rated_count })
        : t("songs_rate_folder_done", {
            rated: res.rated_count,
            skipped: res.skipped_count,
          });
      state.modal = null;
      await refreshStatus();
      render.main();
    });
    if (ok && summary) notify(summary);
    if (state.modal) state.modal.busy = false;
    render.modal();
  };

  return {
    ...preview,
    loadSongsView,
    selectSongsSource: async (sourceId) => {
      stopSongPreviewNow(ctx, true);
      state.songsSourceId = sourceId;
      state.songsUi.expanded.clear();
      await loadSongsView(false);
    },
    openSongDetails: async (song) => {
      const sid = state.songsData?.source_id || state.songsSourceId;
      state.modal = {
        kind: "song_details",
        sourceId: sid,
        song,
        details: null,
        loading: true,
        busy: false,
      };
      render.modal();
      await runAction(async () => {
        const d = await songsApi.getSongDetails(sid, song.file_path);
        if (state.modal?.kind !== "song_details") return;
        state.modal.details = d;
        state.modal.loading = false;
      });
      if (state.modal?.kind === "song_details") {
        state.modal.loading = false;
        render.modal();
      }
    },
    openSongRate: (song) => {
      const sid = state.songsData?.source_id || state.songsSourceId;
      state.modal = { kind: "song_rate", sourceId: sid, song, busy: false };
      render.modal();
    },
    openFolderRate: (node) => {
      const sid = state.songsData?.source_id || state.songsSourceId;
      state.modal = {
        kind: "folder_rate",
        sourceId: sid,
        folderPath: node.path,
        folderName: node.name,
        unrated: node.stats.unrated,
        total: node.stats.total,
        overwriteRated: node.stats.unrated === 0,
        busy: false,
      };
      render.modal();
    },
    setFolderRateScope: (overwriteRated) => {
      if (state.modal?.kind !== "folder_rate") return;
      state.modal.overwriteRated = Boolean(overwriteRated);
      render.modal();
    },
    closeSongModal: () => {
      state.modal = null;
      render.modal();
    },
    rateSongLevel,
    rateFolderLevel,
    queueBrowserSong: (song) =>
      runAction(async () => {
        const sid = state.songsData?.source_id || state.songsSourceId;
        const res = await api.addManualUpcoming({
          source_id: sid,
          file_path: song.file_path,
          limit: 30,
        });
        state.upcomingData = res;
        if (state.songsData) {
          state.songsData.manual_queue_count = res.manual_queue_count || 0;
          state.songsData.manual_queue_limit = res.manual_queue_limit || 5;
        }
        await refreshStatus();
        render.main();
        if (state.modal?.kind === "song_details") render.modal();
      }, t("queue_now_added", { title: song.title })),
  };
}
