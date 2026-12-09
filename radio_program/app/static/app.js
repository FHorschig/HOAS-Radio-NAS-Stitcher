import { api } from "./api.js";
import { createActions } from "./app_actions.js";
import { renderCastPopover } from "./cast_popover.js";
import { buildContentActions } from "./content_actions.js";
import { renderContentFormModal } from "./content_modal.js";
import { renderContentView } from "./content_view.js";
import { clearEl, el } from "./dom.js";
import { renderEditorView } from "./editor_view.js";
import { renderHeader } from "./header.js";
import { getLang, setLang, t } from "./i18n.js";
import { renderNewProgramModal, renderProgramsView } from "./programs_view.js";
import {
  buildSettingsActions, clearSettingsDraft, guardSettingsLeave,
  isSettingsDirty, loadSettingsView, renderSettingsView,
} from "./settings_view.js";
import { renderSlotModal } from "./slot_modal.js";
import {
  renderSourceFormModal, renderSourcesListModal,
} from "./source_modal.js";
import { createUpcomingActions } from "./upcoming_actions.js";
import { renderUpcomingModal } from "./upcoming_modal.js";
import {
  clearDirtyState, guardPageLeave, hasAnyUnsaved, isConfirmOpen,
  programSnapshot,
} from "./unsaved.js";

const headerRoot = document.getElementById("app-header");
const mainRoot = document.getElementById("app-main");
const modalRoot = document.getElementById("modal-root");
const popoverRoot = document.getElementById("popover-root");
const toastRoot = document.getElementById("toast-root");
const previewAudio = document.getElementById("preview-audio");

const state = {
  view: "programs",
  activeProgramId: "",
  programs: [],
  sources: [],
  mediaFolders: [""],
  editorProgram: null,
  editorBaseline: "",
  settings: null,
  settingsDraft: null,
  settingsBaseline: "",
  currentHash: "",
  timelineDetailed: false,
  status: null,
  listening: false,
  castOpen: false,
  castData: null,
  upcomingData: null,
  upcomingBusy: false,
  modal: null,
};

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

function statusChanged(prev, next) {
  return (
    !prev ||
    prev.current_title !== next.current_title ||
    prev.state !== next.state ||
    prev.active_program_id !== next.active_program_id ||
    prev.active_slot_id !== next.active_slot_id
  );
}

async function refreshStatus() {
  try {
    const prev = state.status;
    const st = await api.getStatus();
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
  main: () => {
    const views = {
      editor: renderEditorView,
      content: renderContentView,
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
    const handlers = {
      new_program: renderNewProgramModal,
      slot: renderSlotModal,
      sources_list: renderSourcesListModal,
      source_form: renderSourceFormModal,
      content_form: renderContentFormModal,
      upcoming: renderUpcomingModal,
    };
    handlers[state.modal.kind]?.(modalRoot, state, actions);
  },
  all: () => {
    render.header();
    render.main();
    render.modal();
    render.cast();
  },
};

const actionCtx = {
  state, previewAudio, runAction, refreshCatalog, refreshStatus, render,
  navigateTo,
};
const baseActions = createActions(actionCtx);
const actions = {
  ...baseActions,
  ...buildContentActions(actionCtx),
  ...buildSettingsActions(actionCtx),
  ...createUpcomingActions({ state, runAction, refreshStatus, render }),
  closeModal: async () => {
    if (await baseActions.closeModal()) render.header();
  },
};

let revertingHash = null;

async function applyHashRoute(targetHash) {
  state.currentHash = targetHash;
  if (targetHash.startsWith("#program/")) {
    const id = decodeURIComponent(targetHash.slice("#program/".length));
    state.view = "editor";
    await runAction(async () => {
      await refreshCatalog();
      state.editorProgram = await api.getProgram(id);
      state.editorBaseline = programSnapshot(state.editorProgram);
    });
  } else if (targetHash === "#settings") {
    state.view = "settings";
    state.editorProgram = null;
    state.editorBaseline = "";
    await runAction(() => loadSettingsView(state));
  } else {
    state.view = targetHash === "#content" ? "content" : "programs";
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

async function navigateTo(targetHash) {
  if (targetHash === state.currentHash && state.view === "editor") {
    if (state.modal) await actions.closeModal();
    return;
  }
  if (!(await leaveAndClear())) return;
  if (window.location.hash !== targetHash) {
    window.location.hash = targetHash;
  } else {
    await applyHashRoute(targetHash);
  }
}

async function handleHashRoute() {
  const targetHash = window.location.hash || "#programs";
  if (revertingHash && targetHash === revertingHash) {
    revertingHash = null;
    return;
  }
  if (isConfirmOpen()) return;
  if (state.currentHash && targetHash !== state.currentHash) {
    if (!(await leaveAndClear())) {
      revertingHash = state.currentHash;
      window.location.hash = state.currentHash;
      return;
    }
  }
  await applyHashRoute(targetHash);
}

async function boot() {
  setLang(getLang());
  window.addEventListener("hashchange", handleHashRoute);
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
