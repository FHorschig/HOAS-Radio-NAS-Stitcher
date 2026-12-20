import { api } from "./api.js";
import { createActions } from "./app_actions.js";
import { createInitialState, statusChanged } from "./app_state.js";
import { renderBottomNav } from "./bottom_nav.js";
import { renderCastPopover } from "./cast_popover.js";
import { renderClearCacheModal } from "./clear_cache_modal.js";
import { buildContentActions } from "./content_actions.js";
import { renderContentFormModal } from "./content_modal.js";
import { renderContentView } from "./content_view.js";
import { bindDismissals } from "./dismissals.js";
import { clearEl, el } from "./dom.js";
import { renderEditorView } from "./editor_view.js";
import { renderHeader } from "./header.js";
import { getLang, setLang, t } from "./i18n.js";
import { createHashNav } from "./hash_nav.js";
import { renderNewProgramModal, renderProgramsView } from "./programs_view.js";
import {
  clearAuthNotice, createAuthExpiredHandler, registerPwaServiceWorker,
  setAuthExpiredHandler,
} from "./pwa.js";
import { renderQueueNowModal } from "./queue_now_modal.js";
import {
  buildSettingsActions, clearSettingsDraft, guardSettingsLeave,
  isSettingsDirty, loadSettingsView, renderSettingsView,
} from "./settings_view.js";
import { renderSlotModal } from "./slot_modal.js";
import {
  renderFolderRateModal, renderSongDetailsModal, renderSongRateModal,
} from "./song_modals.js";
import { buildSongActions } from "./songs_actions.js";
import { renderSongsView } from "./songs_view.js";
import { renderSourceFormModal } from "./source_modal.js";
import { renderSourcesView } from "./sources_view.js";
import { createUpcomingActions } from "./upcoming_actions.js";
import { renderUpcomingModal } from "./upcoming_modal.js";
import {
  clearDirtyState, guardPageLeave, hasAnyUnsaved, isConfirmOpen,
  programSnapshot,
} from "./unsaved.js";

const headerRoot = document.getElementById("app-header");
const mainRoot = document.getElementById("app-main");
const bottomNavRoot = document.getElementById("app-bottom-nav");
const modalRoot = document.getElementById("modal-root");
const popoverRoot = document.getElementById("popover-root");
const toastRoot = document.getElementById("toast-root");
const previewAudio = document.getElementById("preview-audio");
const songPreviewAudio = document.getElementById("song-preview-audio");

const state = createInitialState();

function notify(msg, isErr = false) {
  const node = el("div", {
    className: isErr ? "toast toast-err" : "toast",
    text: msg,
  });
  toastRoot.appendChild(node);
  window.setTimeout(() => node.remove(), 3500);
}

async function runAction(fn, okMsg = "") {
  try {
    await fn();
    if (okMsg) notify(okMsg);
    return true;
  } catch (err) {
    notify(err.message || t("err_internal_error"), true);
    return false;
  }
}

async function refreshStatus() {
  try {
    const prev = state.status;
    const st = await api.getStatus();
    clearAuthNotice();
    state.status = st;
    state.activeProgramId = st.active_program_id;
    if (st.language && st.language !== getLang()) {
      setLang(st.language);
      render.all();
      return;
    }
    render.header();
    if (prev && prev.listeners !== st.listeners) actions.refreshCastQuiet();
    const up = state.modal?.kind === "upcoming";
    const needUp = statusChanged(prev, st) ||
      state.upcomingData?.probing_remaining > 0;
    if (up && needUp) actions.refreshUpcomingQuiet();
  } catch {
    // Keep polling quietly on transient network hiccups.
  }
}

async function refreshCatalog() {
  const [progs, srcs] = await Promise.all([
    api.listPrograms(),
    api.listSources(),
  ]);
  state.activeProgramId = progs.active_program_id;
  state.programs = progs.programs;
  state.sources = srcs.sources;
}

const render = {
  header: () => renderHeader(headerRoot, state, actions),
  cast: () => renderCastPopover(popoverRoot, state, actions),
  bottomNav: () => renderBottomNav(bottomNavRoot, state, actions),
  main: () => {
    const views = {
      editor: renderEditorView,
      songs: renderSongsView,
      content: renderContentView,
      sources: renderSourcesView,
      settings: renderSettingsView,
      programs: renderProgramsView,
    };
    (views[state.view] || renderProgramsView)(mainRoot, state, actions);
  },
  modal: () => {
    if (!state.modal) {
      modalRoot.hidden = true;
      clearEl(modalRoot);
      return;
    }
    modalRoot.hidden = false;
    clearEl(modalRoot);
    const handlers = {
      new_program: renderNewProgramModal,
      slot: renderSlotModal,
      source_form: renderSourceFormModal,
      content_form: renderContentFormModal,
      clear_cache: renderClearCacheModal,
      upcoming: renderUpcomingModal,
      queue_now: renderQueueNowModal,
      song_details: renderSongDetailsModal,
      song_rate: renderSongRateModal,
      folder_rate: renderFolderRateModal,
    };
    handlers[state.modal.kind]?.(modalRoot, state, actions);
  },
  all: () => {
    render.header();
    render.main();
    render.bottomNav();
    render.modal();
    render.cast();
  },
};

const actionCtx = {
  state, previewAudio, songPreviewAudio, runAction, notify,
  refreshCatalog, refreshStatus, render,
  navigateTo: (targetHash) => nav.navigateTo(targetHash),
};
const baseActions = createActions(actionCtx);
const actions = {
  ...baseActions,
  ...buildContentActions(actionCtx),
  ...buildSettingsActions(actionCtx),
  ...buildSongActions(actionCtx),
  ...createUpcomingActions({ state, runAction, refreshStatus, render }),
  closeModal: async () => {
    if (await baseActions.closeModal()) render.header();
  },
};

async function applyHashRoute(targetHash) {
  state.currentHash = targetHash;
  if (targetHash !== "#songs") actions.stopSongPreview(true);
  if (targetHash.startsWith("#program/")) {
    const id = decodeURIComponent(targetHash.slice("#program/".length));
    state.view = "editor";
    await runAction(async () => {
      await refreshCatalog();
      state.editorProgram = await api.getProgram(id);
      state.editorBaseline = programSnapshot(state.editorProgram);
    });
  } else if (targetHash === "#songs") {
    state.view = "songs";
    state.editorProgram = null;
    state.editorBaseline = "";
    await runAction(refreshCatalog);
    render.all();
    await actions.loadSongsView(false);
    return;
  } else if (targetHash === "#settings") {
    state.view = "settings";
    state.editorProgram = null;
    state.editorBaseline = "";
    await runAction(() => loadSettingsView(state));
  } else {
    state.view =
      targetHash === "#content"
        ? "content"
        : targetHash === "#sources"
          ? "sources"
          : "programs";
    state.editorProgram = null;
    state.editorBaseline = "";
    await runAction(refreshCatalog);
  }
  render.all();
}

async function leaveAndClear() {
  if (!(await guardPageLeave(state, actions.saveProgram))) return false;
  if (!(await guardSettingsLeave(state, actions.saveSettings))) return false;
  clearDirtyState(state);
  clearSettingsDraft(state);
  return true;
}

const nav = createHashNav({
  state,
  applyHashRoute,
  leaveAndClear,
  closeModal: () => actions.closeModal(),
  isConfirmOpen,
});

async function boot() {
  setLang(getLang());
  setAuthExpiredHandler(
    createAuthExpiredHandler({
      isDirty: () => hasAnyUnsaved(state) || isSettingsDirty(state),
      onDirty: () => notify(t("err_auth_expired"), true),
      reload: () => window.location.reload(),
    })
  );
  registerPwaServiceWorker();
  bindDismissals({ state, actions, popoverRoot, modalRoot });
  window.addEventListener("hashchange", nav.handleHashRoute);
  window.addEventListener("beforeunload", (evt) => {
    if (hasAnyUnsaved(state) || isSettingsDirty(state)) {
      evt.preventDefault();
      evt.returnValue = "";
    }
  });
  const initialHash = window.location.hash || "#programs";
  await Promise.all([refreshStatus(), applyHashRoute(initialHash)]);
  actions.refreshCastQuiet();
  window.setInterval(refreshStatus, 2500);
}

boot();
