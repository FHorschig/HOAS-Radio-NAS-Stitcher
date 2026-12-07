import { api } from "./api.js";
import { setLang, t } from "./i18n.js";

export function createActions(ctx) {
  const { state, runAction, refreshCatalog, render } = ctx;
  return {
    ...buildNavActions(ctx),
    ...buildSlotActions(state, render),
    ...buildSourceActions(state, runAction, refreshCatalog, render),
    ...buildPlaybackActions(ctx),
  };
}

function buildNavActions(ctx) {
  const { state, runAction, refreshCatalog, refreshStatus, render } = ctx;
  return {
    goPrograms: async () => {
      window.location.hash = "#programs";
      state.view = "programs";
      state.editorProgram = null;
      await runAction(refreshCatalog);
      render.all();
    },
    openProgram: async (id) => {
      window.location.hash = `#program/${encodeURIComponent(id)}`;
      state.view = "editor";
      await runAction(async () => {
        await refreshCatalog();
        state.editorProgram = await api.getProgram(id);
      });
      render.all();
    },
    activateProgram: (id) =>
      runAction(async () => {
        await api.activateProgram(id);
        await refreshCatalog();
        await refreshStatus();
        render.all();
      }),
    deleteProgram: (prog) => {
      if (!window.confirm(t("confirm_delete_program", { name: prog.name }))) {
        return;
      }
      runAction(async () => {
        await api.deleteProgram(prog.id);
        await refreshCatalog();
        await refreshStatus();
        render.all();
      });
    },
    openNewProgramModal: () => {
      state.modal = { kind: "new_program" };
      render.modal();
    },
    createProgram: (payload) =>
      runAction(async () => {
        const created = await api.createProgram(payload);
        state.modal = null;
        window.location.hash = `#program/${encodeURIComponent(created.id)}`;
      }, t("saved_ok")),
    saveProgram: () =>
      runAction(async () => {
        const p = state.editorProgram;
        state.editorProgram = await api.updateProgram(p.id, {
          name: p.name,
          default_source_id: p.default_source_id,
          fallback_source_id: p.fallback_source_id,
          crossfade_ms: p.crossfade_ms,
          slots: p.slots,
        });
        await refreshCatalog();
        await refreshStatus();
        render.all();
      }, t("saved_ok")),
  };
}

function buildSlotActions(state, render) {
  return {
    setTimelineZoom: (detailed) => {
      state.timelineDetailed = detailed;
      render.main();
    },
    createSlotAt: (startMin) => {
      const defId = state.sources[0]?.id;
      if (!defId) {
        return;
      }
      const endMin = Math.min(1440, startMin + 15);
      const newSlot = {
        id: null,
        name: "Slot",
        enabled: true,
        selection_mode: "queue",
        start_minute: startMin,
        end_minute: endMin > startMin ? endMin : startMin + 1,
        repeat_hourly: false,
        weekdays: [0, 1, 2, 3, 4, 5, 6],
        end_on_episode_conclude: true,
        sort_order: state.editorProgram.slots.length,
        source_ids: [defId],
      };
      state.modal = { kind: "slot", slotIndex: -1, newSlot };
      render.modal();
    },
    openSlotModal: (slotIndex) => {
      state.modal = { kind: "slot", slotIndex };
      render.modal();
    },
    updateSlotTime: (idx, startMin, endMin) => {
      const slot = state.editorProgram.slots[idx];
      if (slot) {
        slot.start_minute = startMin;
        slot.end_minute = endMin;
      }
    },
    saveSlot: (idx, updated) => {
      if (idx < 0) {
        state.editorProgram.slots.push(updated);
      } else {
        state.editorProgram.slots[idx] = updated;
      }
      state.modal = null;
      render.all();
    },
    deleteSlot: (idx) => {
      if (idx >= 0) {
        state.editorProgram.slots.splice(idx, 1);
      }
      state.modal = null;
      render.all();
    },
    renderMainOnly: () => render.main(),
  };
}

function buildSourceActions(state, runAction, refreshCatalog, render) {
  return {
    openSourcesModal: () => {
      state.modal = { kind: "sources_list" };
      render.modal();
    },
    openSourceForm: (source) => {
      state.modal = { kind: "source_form", source, draft: null };
      render.modal();
      api
        .listMediaFolders()
        .then((res) => {
          state.mediaFolders = res.folders;
          const m = state.modal;
          if (m?.kind === "source_form" && m.draft?.type === "file") {
            render.modal();
          }
        })
        .catch(() => {});
    },
    saveSource: (id, payload) =>
      runAction(async () => {
        if (id) {
          await api.updateSource(id, payload);
        } else {
          await api.createSource(payload);
        }
        await refreshCatalog();
        state.modal = null;
        render.all();
      }, t("saved_ok")),
    deleteSource: (src) => {
      if (!window.confirm(t("confirm_delete_source", { name: src.name }))) {
        return;
      }
      runAction(async () => {
        await api.deleteSource(src.id);
        await refreshCatalog();
        render.all();
      });
    },
    closeModal: () => {
      state.modal = null;
      render.modal();
    },
  };
}

function buildPlaybackActions(ctx) {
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
        audio.src = `./stream.mp3?t=${Date.now()}`;
        audio.play().catch(() => {});
        state.listening = true;
      }
      render.header();
    },
    toggleCast: async () => {
      state.castOpen = !state.castOpen;
      if (state.castOpen) {
        await runAction(async () => {
          state.castData = await api.listCastDevices();
        });
      }
      render.header();
      render.cast();
    },
    refreshCast: () =>
      runAction(async () => {
        state.castData = await api.discoverCast();
        render.cast();
      }),
    castPlay: (id) =>
      runAction(async () => {
        await api.castPlay(id);
        state.castData = await api.listCastDevices();
        render.cast();
      }),
    castStop: (id) =>
      runAction(async () => {
        await api.castStop(id);
        state.castData = await api.listCastDevices();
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
