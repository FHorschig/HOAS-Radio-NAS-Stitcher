import { api } from "./api.js";
import { t } from "./i18n.js";
import { syncQueueNowDom } from "./queue_now_modal.js";
import { guardModalClose } from "./unsaved.js";

const LIMIT = 30;
const CATALOG_LIMIT = 200;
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
  return buildActions({
    state, runAction, refreshStatus, render, applyData, runMut,
  });
}

function buildManualActions(ctx) {
  const { state, runAction, refreshStatus, render, runMut } = ctx;
  const sync = () => syncQueueNowDom(state, actionsRef.cur);
  const actionsRef = { cur: null };
  const loadCatalog = async (refresh = false) => {
    const m = state.modal;
    if (!m || m.kind !== "queue_now") return;
    const seq = (m.reqSeq || 0) + 1;
    m.reqSeq = seq;
    m.loading = true;
    sync();
    await runAction(async () => {
      const res = await api.getQueueCatalog(
        m.query || "", m.type || "all", refresh, CATALOG_LIMIT
      );
      if (state.modal?.kind !== "queue_now" || state.modal.reqSeq !== seq) {
        return;
      }
      state.modal.items = res.items || [];
      state.modal.count = res.manual_queue_count || 0;
      state.modal.limit = res.manual_queue_limit || 5;
    });
    if (state.modal?.kind === "queue_now" && state.modal.reqSeq === seq) {
      state.modal.loading = false;
      sync();
    }
  };
  const out = {
    openQueueNow: async (returnToUpcoming = false) => {
      if (!(await guardModalClose(state))) return;
      state.modal = {
        kind: "queue_now",
        returnToUpcoming: Boolean(returnToUpcoming),
        query: "",
        type: "all",
        items: [],
        loading: true,
        busy: false,
        reqSeq: 0,
        count: state.upcomingData?.manual_queue_count || 0,
        limit: state.upcomingData?.manual_queue_limit || 5,
      };
      render.header();
      render.modal();
      await loadCatalog(false);
    },
    searchQueueCatalog: (refresh = false) => loadCatalog(refresh),
    refreshQueueCatalog: () => loadCatalog(true),
    addManualUpcoming: async (item) => {
      const m = state.modal;
      if (m?.kind === "queue_now") {
        m.busy = true;
        sync();
      }
      await runAction(async () => {
        const res = await api.addManualUpcoming({
          source_id: item.source_id,
          file_path: item.file_path || null,
          episode_guid: item.episode_guid || null,
          limit: LIMIT,
        });
        state.upcomingData = res;
        if (state.modal?.kind === "queue_now") {
          state.modal.count = res.manual_queue_count || 0;
          state.modal.limit = res.manual_queue_limit || 5;
        }
        await refreshStatus();
      }, t("queue_now_added", { title: item.title }));
      if (state.modal?.kind === "queue_now") {
        state.modal.busy = false;
        sync();
      }
    },
    removeManualUpcoming: (manualId) =>
      runMut(() =>
        api.removeManualUpcoming({ manual_id: manualId, limit: LIMIT })
      ),
  };
  actionsRef.cur = out;
  return out;
}

function buildActions(ctx) {
  const { state, refreshStatus, render, applyData, runMut } = ctx;
  const openUpcoming = async () => {
    if (!(await guardModalClose(state))) return;
    state.modal = { kind: "upcoming" };
    render.header();
    return runMut(() => api.getUpcoming(LIMIT));
  };
  const manual = buildManualActions(ctx);
  return {
    ...manual,
    openUpcoming,
    closeQueueNow: async () => {
      const back = Boolean(state.modal?.returnToUpcoming);
      state.modal = null;
      render.modal();
      render.header();
      if (back) await openUpcoming();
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
