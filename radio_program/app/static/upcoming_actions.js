import { api } from "./api.js";
import { t } from "./i18n.js";
import { guardModalClose } from "./unsaved.js";

const LIMIT = 30;
const HTTP_CONFLICT = 409;

export function createUpcomingActions(ctx) {
  const { state, runAction, refreshStatus, render } = ctx;
  const applyData = (data) => {
    state.upcomingData = data;
    state.upcomingBusy = false;
    if (state.modal?.kind === "upcoming") {
      render.modal();
    }
  };
  const runMut = async (fn, okMsg = "") => {
    state.upcomingBusy = true;
    render.modal();
    try {
      await runAction(async () => {
        try {
          applyData(await fn());
        } catch (err) {
          if (err.status === HTTP_CONFLICT) {
            api.getUpcoming(LIMIT).then(applyData).catch(() => {});
          }
          throw err;
        }
      }, okMsg);
    } finally {
      state.upcomingBusy = false;
      if (state.modal?.kind === "upcoming") {
        render.modal();
      }
    }
  };
  return buildActions({ state, refreshStatus, render, applyData, runMut });
}

function buildActions({ state, refreshStatus, render, applyData, runMut }) {
  return {
    openUpcoming: async () => {
      if (!(await guardModalClose(state))) {
        return;
      }
      state.modal = { kind: "upcoming" };
      render.header();
      return runMut(() => api.getUpcoming(LIMIT));
    },
    refreshUpcoming: () => runMut(() => api.getUpcoming(LIMIT)),
    refreshUpcomingQuiet: () => {
      if (state.modal?.kind !== "upcoming" || state.upcomingBusy) {
        return Promise.resolve();
      }
      return api.getUpcoming(LIMIT).then(applyData).catch(() => {});
    },
    reshuffleUpcoming: () =>
      runMut(
        () => api.reshuffleUpcoming({ limit: LIMIT }),
        t("upcoming_reshuffled")
      ),
    moveUpcoming: (entry, toIndex) =>
      runMut(() =>
        api.moveUpcoming({
          source_id: entry.source_id,
          file_path: entry.file_path,
          from_index: entry.deck_index,
          to_index: toIndex,
          limit: LIMIT,
        })
      ),
    removeUpcoming: (entry) =>
      runMut(() =>
        api.removeUpcoming({
          source_id: entry.source_id,
          file_path: entry.file_path,
          deck_index: entry.deck_index,
          limit: LIMIT,
        })
      ),
    skipUpcomingSlot: (entry) =>
      runMut(async () => {
        const res = await api.skipUpcomingSlot({
          slot_id: entry.slot_id,
          slot_window_start: entry.slot_window_start,
          limit: LIMIT,
        });
        await refreshStatus();
        return res;
      }),
    restoreSkippedSlots: () =>
      runMut(() => api.restoreSkippedSlots({ limit: LIMIT })),
  };
}
