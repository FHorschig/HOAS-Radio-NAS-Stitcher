import { contentDraftSnapshot } from "./content_summary.js";
import { clearEl, el } from "./dom.js";
import { t } from "./i18n.js";

let confirmOpen = false;

export function isConfirmOpen() {
  return confirmOpen;
}

export function effectiveSourceIds(prog) {
  if (prog.source_ids?.length) {
    return [...prog.source_ids];
  }
  return [prog.default_source_id, prog.fallback_source_id].filter(
    (id, i, arr) => id && arr.indexOf(id) === i
  );
}

function canonicalFillModes(sourceIds, rawModes) {
  const modes = rawModes || {};
  const entries = [...(sourceIds || [])]
    .sort()
    .map((sid) => [sid, modes[sid] || "next_source"]);
  return Object.fromEntries(entries);
}

function canonicalSlot(s) {
  return {
    id: s.id ?? null,
    name: s.name ?? "",
    enabled: Boolean(s.enabled),
    selection_mode: s.selection_mode || "queue",
    start_minute: Number(s.start_minute),
    end_minute: Number(s.end_minute),
    repeat_hourly: Boolean(s.repeat_hourly),
    repeat_until_minute: s.repeat_hourly
      ? (s.repeat_until_minute ?? null)
      : null,
    weekdays: [...(s.weekdays || [])].sort((a, b) => a - b),
    soft_end: s.soft_end !== false,
    source_fill_modes: canonicalFillModes(s.source_ids, s.source_fill_modes),
    source_ids: [...(s.source_ids || [])],
  };
}

export function programSnapshot(prog) {
  if (!prog) return "";
  return JSON.stringify({
    name: prog.name ?? "",
    crossfade_ms: Number(prog.crossfade_ms) || 0,
    source_ids: effectiveSourceIds(prog),
    slots: (prog.slots || []).map(canonicalSlot),
  });
}

export function initSourceDraft(src) {
  return {
    name: src?.name || "",
    type: src?.type || "radio",
    url: src?.url || "",
    path: src?.path ?? "",
    podcast_order: src?.podcast_order || "newest_first",
    podcast_age_filter: src?.podcast_age_filter || "all",
  };
}

export function sourceDraftSnapshot(draft) {
  if (!draft) return "";
  return JSON.stringify({
    name: draft.name ?? "",
    type: draft.type || "radio",
    url: draft.url ?? "",
    path: draft.path ?? "",
    podcast_order: draft.podcast_order || "newest_first",
    podcast_age_filter: draft.podcast_age_filter || "all",
  });
}

export function slotDraftSnapshot(draft) {
  if (!draft) return "";
  return JSON.stringify({
    name: draft.name ?? "",
    enabled: Boolean(draft.enabled),
    startText: draft.startText ?? "",
    endText: draft.endText ?? "",
    selection_mode: draft.selection_mode || "queue",
    repeat_hourly: Boolean(draft.repeat_hourly),
    repeatUntilText: draft.repeat_hourly
      ? (draft.repeatUntilText ?? "")
      : "",
    weekdays: [...(draft.weekdays || [])].sort((a, b) => a - b),
    soft_end: draft.soft_end !== false,
    source_fill_modes: canonicalFillModes(
      draft.source_ids,
      draft.source_fill_modes
    ),
    source_ids: [...(draft.source_ids || [])],
  });
}

export function newProgramSnapshot(form) {
  if (!form) return "";
  return JSON.stringify({
    name: form.name ?? "",
    crossfade_ms: Number(form.crossfade_ms) || 0,
    source_ids: [...(form.source_ids || [])],
  });
}

export function isEditorDirty(state) {
  if (state.view !== "editor" || !state.editorProgram) {
    return false;
  }
  return programSnapshot(state.editorProgram) !== state.editorBaseline;
}

export function isModalDirty(state) {
  const m = state.modal;
  if (!m) {
    return false;
  }
  if (m.kind === "source_form") {
    return Boolean(m.draft) && sourceDraftSnapshot(m.draft) !== m.baseline;
  }
  if (m.kind === "content_form") {
    return Boolean(m.draft) && contentDraftSnapshot(m.draft) !== m.baseline;
  }
  if (m.kind === "slot") {
    return Boolean(m.draft) && slotDraftSnapshot(m.draft) !== m.baseline;
  }
  if (m.kind === "new_program") {
    return Boolean(m.form) && newProgramSnapshot(m.form) !== m.baseline;
  }
  return false;
}

export function hasAnyUnsaved(state) {
  return isModalDirty(state) || isEditorDirty(state);
}

export function canSaveEditor(state) {
  const p = state.editorProgram;
  return Boolean(p && p.name?.trim() && effectiveSourceIds(p).length);
}

export function clearDirtyState(state) {
  state.modal = null;
  state.editorProgram = null;
  state.editorBaseline = "";
}

export function syncEditorDirtyUi(state) {
  const badge = document.querySelector(".unsaved-badge");
  if (badge) badge.hidden = !isEditorDirty(state);
}

export function promptUnsavedChanges({ allowSave = false } = {}) {
  if (confirmOpen) return Promise.resolve("stay");
  const root = document.getElementById("confirm-root");
  if (!root) {
    const ok = window.confirm(t("unsaved_prompt"));
    return Promise.resolve(ok ? "discard" : "stay");
  }
  return showConfirmDialog(root, allowSave);
}

function showConfirmDialog(root, allowSave) {
  confirmOpen = true;
  clearEl(root);
  root.hidden = false;
  return new Promise((resolve) => {
    let settled = false;
    const finish = (choice) => {
      if (settled) return;
      settled = true;
      window.removeEventListener("keydown", onKey, true);
      clearEl(root);
      root.hidden = true;
      confirmOpen = false;
      resolve(choice);
    };
    const onKey = (evt) => {
      if (evt.key === "Escape") {
        evt.preventDefault();
        evt.stopPropagation();
        finish("stay");
      }
    };
    const stayBtn = el("button", {
      text: t("unsaved_stay"),
      onClick: () => finish("stay"),
    });
    const btns = [
      stayBtn,
      el("button", {
        className: "btn-danger",
        text: t("unsaved_discard"),
        onClick: () => finish("discard"),
      }),
    ];
    if (allowSave) {
      btns.push(
        el("button", {
          className: "btn-primary",
          text: t("unsaved_save_leave"),
          onClick: () => finish("save"),
        })
      );
    }
    root.appendChild(
      el("div", { className: "modal-box confirm-box" }, [
        el("h3", { text: t("unsaved_title") }),
        el("div", { className: "muted", text: t("unsaved_prompt") }),
        el("div", { className: "row confirm-actions" }, btns),
      ])
    );
    window.addEventListener("keydown", onKey, true);
    stayBtn.focus();
  });
}

export async function guardModalClose(state) {
  if (!isModalDirty(state)) return true;
  return (await promptUnsavedChanges({ allowSave: false })) === "discard";
}

export async function setModalGuarded(state, render, nextModal) {
  if (!(await guardModalClose(state))) return false;
  state.modal = nextModal;
  render.modal();
  return true;
}

export async function guardPageLeave(state, saveProgramFn) {
  const modalDirty = isModalDirty(state);
  const editorDirty = isEditorDirty(state);
  if (!modalDirty && !editorDirty) return true;
  const allowSave = editorDirty && !modalDirty && canSaveEditor(state);
  const choice = await promptUnsavedChanges({ allowSave });
  if (choice === "stay") return false;
  if (choice === "save") return Boolean(await saveProgramFn());
  return true;
}
