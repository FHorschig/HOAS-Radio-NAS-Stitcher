import { api } from "./api.js";
import {
  buildQuickSlotFromContent,
  rootSourcesOnly,
} from "./content_summary.js";
import { t } from "./i18n.js";
import { setModalGuarded } from "./unsaved.js";

export function buildContentActions(ctx) {
  const { state, runAction, refreshCatalog, render, navigateTo } = ctx;
  return {
    goContent: () => navigateTo("#content"),
    openContentForm: async (content, presetParentId = null) => {
      const roots = rootSourcesOnly(state.sources);
      if (!roots.length) {
        return;
      }
      const parentId =
        presetParentId || content?.parent_source_id || roots[0].id;
      const next = {
        kind: "content_form",
        content: content || null,
        presetParentId: parentId,
        draft: null,
        epCache: new Map(),
        fileCache: new Map(),
        loadingParentId: null,
        loadError: "",
      };
      await setModalGuarded(state, render, next);
    },
    saveContent: (id, payload) =>
      runAction(async () => {
        if (id) {
          await api.updateContent(id, payload);
        } else {
          await api.createContent(payload);
        }
        await refreshCatalog();
        state.modal = null;
        render.all();
      }, t("saved_ok")),
    deleteContent: (item) => {
      if (!window.confirm(t("confirm_delete_content", { name: item.name }))) {
        return;
      }
      runAction(async () => {
        await api.deleteContent(item.id);
        await refreshCatalog();
        render.all();
      });
    },
    quickAddContentSlot: async (content) => {
      const progId = state.activeProgramId || state.programs[0]?.id;
      if (!progId) {
        return;
      }
      await navigateTo(`#program/${encodeURIComponent(progId)}`);
      if (!state.editorProgram) {
        return;
      }
      const slot = buildQuickSlotFromContent(
        content,
        state.editorProgram.slots.length
      );
      state.modal = { kind: "slot", slotIndex: -1, newSlot: slot };
      render.modal();
    },
    precacheContent: (item) =>
      runAction(async () => {
        const res = await api.precacheContent(item.id);
        let msg = t("precache_done", {
          downloaded: res.downloaded_count,
          cached: res.cached_count,
        });
        if (res.failed_count > 0) {
          msg += t("precache_failed_suffix", { failed: res.failed_count });
        }
        ctx.notify?.(msg);
      }),
  };
}
