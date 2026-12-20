import { api } from "./api.js";
import { buildPlaybackActions } from "./app_playback_actions.js";
import { t } from "./i18n.js";
import { sortSlotsWithIndex } from "./slot_list.js";
import { programSnapshot, setModalGuarded } from "./unsaved.js";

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
    goPrograms: () => ctx.navigateTo("#programs"),
    goSongs: () => ctx.navigateTo("#songs"),
    goSources: () => ctx.navigateTo("#sources"),
    openProgram: (id) => ctx.navigateTo(`#program/${encodeURIComponent(id)}`),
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
    openNewProgramModal: () =>
      setModalGuarded(state, render, { kind: "new_program" }),
    createProgram: (payload) =>
      runAction(async () => {
        const created = await api.createProgram(payload);
        state.modal = null;
        window.location.hash = `#program/${encodeURIComponent(created.id)}`;
      }, t("saved_ok")),
    saveProgram: () =>
      runAction(async () => {
        const p = state.editorProgram;
        const sortedSlots = sortSlotsWithIndex(p.slots).map(
          ({ slot }, idx) => ({ ...slot, sort_order: idx })
        );
        const saved = await api.updateProgram(p.id, {
          name: p.name,
          source_ids: p.source_ids,
          crossfade_ms: p.crossfade_ms,
          slots: sortedSlots,
        });
        state.editorProgram = saved;
        state.editorBaseline = programSnapshot(saved);
        await refreshCatalog();
        await refreshStatus();
        render.all();
      }, t("saved_ok")),
  };
}

function buildSlotActions(state, render) {
  return {
    createSlotAt: (startMin = 480) => {
      if (!state.sources.length) {
        return;
      }
      const endMin = Math.min(1440, startMin + 15);
      const newSlot = {
        id: null,
        name: "",
        enabled: true,
        selection_mode: "queue",
        start_minute: startMin,
        end_minute: endMin > startMin ? endMin : startMin + 1,
        repeat_hourly: false,
        repeat_until_minute: null,
        weekdays: [0, 1, 2, 3, 4, 5, 6],
        soft_end: true,
        source_fill_modes: {},
        sort_order: state.editorProgram.slots.length,
        source_ids: [],
      };
      state.modal = { kind: "slot", slotIndex: -1, newSlot };
      render.modal();
    },
    openSlotModal: (slotIndex) => {
      state.modal = { kind: "slot", slotIndex };
      render.modal();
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
    openSourceForm: async (source) => {
      const next = { kind: "source_form", source, draft: null };
      if (!(await setModalGuarded(state, render, next))) {
        return;
      }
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
    closeModal: () => setModalGuarded(state, render, null),
  };
}
