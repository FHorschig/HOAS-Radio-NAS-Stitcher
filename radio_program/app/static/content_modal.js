import { api } from "./api.js";
import {
  buildMusicContentEditor,
  buildRadioWindowEditor,
  validateRadioWindow,
} from "./content_modal_editors.js";
import {
  contentDraftSnapshot,
  initContentDraft,
  rootSourcesOnly,
} from "./content_summary.js";
import { clearEl, el } from "./dom.js";
import { t } from "./i18n.js";
import { buildPodcastContentEditor } from "./podcast_content_editor.js";
import { makeSelect, sourceTypeLabel } from "./source_filter.js";

export function renderContentFormModal(root, state, actions) {
  const modal = state.modal;
  const editing = modal.content;
  const roots = rootSourcesOnly(state.sources);
  if (!modal.draft) {
    modal.draft = initContentDraft(editing, modal.presetParentId);
    modal.baseline = contentDraftSnapshot(modal.draft);
  }
  const draft = modal.draft;
  const rootMap = new Map(roots.map((s) => [s.id, s]));
  const errEl = el("div", { className: "badge badge-err", hidden: true });

  const loadEps = (fresh) =>
    fetchParentData(modal, draft, "podcast", fresh, redraw);
  const loadFiles = (fresh) =>
    fetchParentData(modal, draft, "file", fresh, redraw);

  function redraw() {
    clearEl(root);
    const parent = rootMap.get(draft.parent_source_id) || roots[0];
    if (parent && draft.parent_source_id !== parent.id) {
      draft.parent_source_id = parent.id;
    }
    const title = editing ? t("content_edit_title") : t("content_new_title");
    const parentPairs = roots.map((s) => [
      s.id,
      `${s.name} (${sourceTypeLabel(s.type)})`,
    ]);
    const parentSel = makeSelect(parentPairs, draft.parent_source_id, (v) => {
      draft.parent_source_id = v;
      modal.treeUi = null;
      modal.loadError = "";
      redraw();
      maybeAutoload(rootMap.get(v), draft, modal, loadEps, loadFiles);
    });
    const subEditor = buildSubEditor(
      parent, draft, modal, loadEps, loadFiles, redraw
    );
    root.appendChild(
      el("div", { className: "modal-box content-modal" }, [
        el("h3", { text: title }),
        el("div", { className: "form-grid" }, [
          el("div", { className: "field" }, [
            el("label", { text: t("content_name") }),
            el("input", {
              type: "text",
              value: draft.name,
              onInput: (e) => {
                draft.name = e.target.value;
              },
            }),
          ]),
          el("div", { className: "field" }, [
            el("label", { text: t("content_parent") }),
            parentSel,
          ]),
        ]),
        subEditor,
        errEl,
        el("div", { className: "row" }, [
          el("button", {
            className: "btn-primary",
            text: t("save"),
            onClick: () =>
              submitContent(editing, parent, draft, errEl, actions),
          }),
          el("button", { text: t("cancel"), onClick: actions.closeModal }),
        ]),
      ])
    );
  }

  redraw();
  maybeAutoload(
    rootMap.get(draft.parent_source_id),
    draft,
    modal,
    loadEps,
    loadFiles
  );
}

function maybeAutoload(parent, draft, modal, loadEps, loadFiles) {
  if (!parent) {
    return;
  }
  if (parent.type === "file" && !modal.fileCache.has(parent.id)) {
    loadFiles(false);
  }
  if (
    parent.type === "podcast" &&
    draft.podcast_mode === "episodes" &&
    !modal.epCache.has(parent.id)
  ) {
    loadEps(false);
  }
}

async function fetchParentData(modal, draft, kind, fresh, redraw) {
  const pid = draft.parent_source_id;
  if (!pid) {
    return;
  }
  modal.loadingParentId = pid;
  modal.loadError = "";
  redraw();
  try {
    if (kind === "podcast") {
      const res = await api.listSourceEpisodes(pid, fresh);
      modal.epCache.set(pid, res.episodes || []);
    } else {
      const res = await api.listSourceFiles(pid, fresh);
      modal.fileCache.set(pid, res.files || []);
    }
  } catch (err) {
    modal.loadError = err.message || t("err_internal_error");
  } finally {
    if (modal.loadingParentId === pid) {
      modal.loadingParentId = null;
    }
    redraw();
  }
}

function buildSubEditor(parent, draft, modal, loadEps, loadFiles, redraw) {
  if (!parent) {
    return null;
  }
  if (parent.type === "radio") {
    return buildRadioWindowEditor(draft, redraw);
  }
  if (parent.type === "podcast") {
    return buildPodcastContentEditor(draft, modal, loadEps, redraw);
  }
  return buildMusicContentEditor(draft, modal, loadFiles);
}

function submitContent(editing, parent, draft, errEl, actions) {
  const name = draft.name.trim();
  if (!name || !parent) {
    errEl.textContent = t("err_validation_error");
    errEl.hidden = false;
    return;
  }
  const cfg = buildConfigPayload(parent.type, draft, errEl);
  if (cfg === undefined) {
    return;
  }
  errEl.hidden = true;
  actions.saveContent(editing?.id || null, {
    name,
    type: parent.type,
    parent_source_id: parent.id,
    podcast_order: draft.podcast_order,
    podcast_age_filter: draft.podcast_age_filter,
    content_config: cfg,
  });
}

function buildConfigPayload(type, draft, errEl) {
  if (type === "radio") {
    const res = validateRadioWindow(draft);
    if (draft.hasWindow && !res.win) {
      errEl.textContent = t(res.errorKey);
      errEl.hidden = false;
      return undefined;
    }
    return { radio_window: res.win };
  }
  if (type === "podcast") {
    return {
      podcast_mode: draft.podcast_mode,
      episode_guids:
        draft.podcast_mode === "episodes" ? [...draft.episode_guids] : [],
      precache_episodes: Boolean(draft.precache_episodes),
    };
  }
  return {
    selected_dirs: [...draft.selected_dirs],
    selected_files: [...draft.selected_files],
    excluded_files: [...draft.excluded_files],
  };
}
