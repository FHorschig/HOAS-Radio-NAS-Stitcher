import { clearEl, el } from "./dom.js";
import { t } from "./i18n.js";
import { defaultSourceFilter } from "./source_filter.js";
import { buildSourceOrderList } from "./source_order_list.js";
import { renderTimeline } from "./timeline.js";
import { isEditorDirty, syncEditorDirtyUi } from "./unsaved.js";

export function renderEditorView(root, state, actions) {
  clearEl(root);
  const prog = state.editorProgram;
  if (!prog) {
    root.appendChild(el("div", { className: "muted", text: t("starting") }));
    return;
  }
  if (!prog.source_ids || !prog.source_ids.length) {
    prog.source_ids = [
      prog.default_source_id,
      prog.fallback_source_id,
    ].filter((id, i, arr) => id && arr.indexOf(id) === i);
  }
  const dirtyBadge = el("span", {
    className: "badge badge-warn unsaved-badge",
    text: t("unsaved_badge"),
    hidden: !isEditorDirty(state),
  });
  const saveBtn = el("button", {
    className: "btn-primary",
    text: t("save"),
    onClick: actions.saveProgram,
  });
  const timelineBox = el("section", { className: "timeline-panel" });
  const syncSaveState = () => {
    saveBtn.disabled = !prog.name?.trim() || !prog.source_ids?.length;
    syncEditorDirtyUi(state);
  };
  const onSourcesChanged = () => {
    syncSaveState();
    syncProgramDefaults(prog, state.sources, timelineBox);
  };
  syncSaveState();
  root.appendChild(buildTopToolbar(actions, dirtyBadge, saveBtn));
  root.appendChild(
    buildSettingsForm(prog, state, actions, syncSaveState, onSourcesChanged)
  );
  root.appendChild(timelineBox);
  renderEditorTimeline(timelineBox, prog, state, actions);
}

function syncProgramDefaults(prog, sources, timelineBox) {
  const first = prog.source_ids[0] || "";
  prog.default_source_id = first;
  prog.fallback_source_id = prog.source_ids[1] || first;
  const pill = timelineBox.querySelector(".default-pill");
  if (pill) {
    const defSrc = sources.find((s) => s.id === first);
    pill.textContent = t("default_lane", {
      name: defSrc ? defSrc.name : first,
    });
  }
}

function renderEditorTimeline(timelineBox, prog, state, actions) {
  const defId = prog.source_ids[0] || prog.default_source_id;
  const defSrc = state.sources.find((s) => s.id === defId);
  renderTimeline(timelineBox, {
    slots: prog.slots,
    detailed: state.timelineDetailed,
    defaultSourceName: defSrc ? defSrc.name : defId,
    onZoom: actions.setTimelineZoom,
    onCreateSlot: actions.createSlotAt,
    onSelectSlot: actions.openSlotModal,
    onUpdateSlotTime: actions.updateSlotTime,
  });
}

function buildTopToolbar(actions, dirtyBadge, saveBtn) {
  return el("div", { className: "toolbar" }, [
    el("div", { className: "row" }, [
      el("button", { text: t("back"), onClick: actions.goPrograms }),
      el("h2", { text: t("edit_program_heading") }),
    ]),
    el("div", { className: "row" }, [dirtyBadge, saveBtn]),
  ]);
}

function buildSettingsForm(prog, state, actions, syncSave, onSourcesChanged) {
  prog._picker = prog._picker || defaultSourceFilter();
  return el("section", { className: "card" }, [
    buildNameCrossfadeGrid(prog, syncSave),
    el("div", { className: "field" }, [
      el("label", { text: t("program_sources") }),
      el("div", { className: "muted", text: t("program_sources_hint") }),
      buildSourceOrderList({
        ids: prog.source_ids,
        sources: state.sources,
        filter: prog._picker,
        showRoleBadges: true,
        onChange: onSourcesChanged,
      }),
    ]),
    el("div", { className: "row" }, [
      el("button", {
        text: t("add_source"),
        onClick: () => actions.openSourceForm(null),
      }),
    ]),
  ]);
}

function buildNameCrossfadeGrid(prog, syncSave) {
  return el("div", { className: "form-grid" }, [
    el("div", { className: "field" }, [
      el("label", { text: t("program_name") }),
      el("input", {
        type: "text",
        value: prog.name,
        onInput: (e) => {
          prog.name = e.target.value;
          syncSave();
        },
      }),
    ]),
    el("div", { className: "field" }, [
      el("label", { text: t("crossfade_ms") }),
      el("input", {
        type: "number",
        min: 0,
        max: 5000,
        step: 50,
        value: prog.crossfade_ms,
        onInput: (e) => {
          prog.crossfade_ms = Number(e.target.value) || 0;
          syncSave();
        },
      }),
    ]),
  ]);
}
