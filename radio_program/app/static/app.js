import { api } from "./api.js";
import { createActions } from "./app_actions.js";
import { clearEl, el } from "./dom.js";
import { renderEditorView } from "./editor_view.js";
import { renderCastPopover, renderHeader } from "./header.js";
import { getLang, setLang, t } from "./i18n.js";
import { renderNewProgramModal, renderProgramsView } from "./programs_view.js";
import { renderSlotModal } from "./slot_modal.js";
import {
  renderSourceFormModal,
  renderSourcesListModal,
} from "./source_modal.js";
import { createUpcomingActions } from "./upcoming_actions.js";
import { renderUpcomingModal } from "./upcoming_modal.js";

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
    if (okMsg) {
      notify(okMsg);
    }
  } catch (err) {
    notify(err.message || t("err_internal_error"), true);
  }
}

function statusChanged(prev, next) {
  if (!prev) {
    return true;
  }
  return (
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
    if (
      state.modal?.kind === "upcoming" &&
      (statusChanged(prev, st) || state.upcomingData?.probing_remaining > 0)
    ) {
      actions.refreshUpcomingQuiet();
    }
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
    if (state.view === "editor") {
      renderEditorView(mainRoot, state, actions);
    } else {
      renderProgramsView(mainRoot, state, actions);
    }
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
      upcoming: renderUpcomingModal,
    };
    const fn = handlers[state.modal.kind];
    if (fn) {
      fn(modalRoot, state, actions);
    }
  },
  all: () => {
    render.header();
    render.main();
    render.modal();
    render.cast();
  },
};

const baseActions = createActions({
  state,
  previewAudio,
  runAction,
  refreshCatalog,
  refreshStatus,
  render,
});
const actions = {
  ...baseActions,
  ...createUpcomingActions({ state, runAction, refreshStatus, render }),
  closeModal: () => {
    baseActions.closeModal();
    render.header();
  },
};

async function handleHashRoute() {
  const hash = window.location.hash || "#programs";
  if (hash.startsWith("#program/")) {
    const id = decodeURIComponent(hash.slice("#program/".length));
    state.view = "editor";
    await runAction(async () => {
      await refreshCatalog();
      state.editorProgram = await api.getProgram(id);
    });
  } else {
    state.view = "programs";
    state.editorProgram = null;
    await runAction(refreshCatalog);
  }
  render.all();
}

async function boot() {
  setLang(getLang());
  window.addEventListener("hashchange", handleHashRoute);
  await Promise.all([refreshStatus(), handleHashRoute()]);
  window.setInterval(refreshStatus, 2500);
}

boot();
