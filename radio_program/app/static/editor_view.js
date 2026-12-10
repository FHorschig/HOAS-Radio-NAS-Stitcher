import { clearEl, el } from "./dom.js";
import { t } from "./i18n.js";
import { backIcon, saveIcon } from "./icons_actions.js";
import { defaultSourceFilter } from "./source_filter.js";
import { buildSourceOrderList } from "./source_order_list.js";
import { renderSlotList } from "./slot_list.js";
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
  const saveBtn = el(
    "button",
    {
      className: "header-icon-btn btn-primary",
      title: t("save"),
      "aria-label": t("save"),
      onClick: actions.saveProgram,
    },
    [saveIcon()]
  );
  const slotBox = el("section", { className: "slot-list-panel" });
  const syncSaveState = () => {
    saveBtn.disabled = !prog.name?.trim() || !prog.source_ids?.length;
    syncEditorDirtyUi(state);
  };
  const onSourcesChanged = () => {
    syncSaveState();
    syncProgramDefaults(prog, state.sources, slotBox);
  };
  syncSaveState();
  root.appendChild(buildTopToolbar(actions, dirtyBadge, saveBtn));
  root.appendChild(
    buildSettingsForm(prog, state, syncSaveState, onSourcesChanged)
  );
  root.appendChild(slotBox);
  renderEditorSlots(slotBox, prog, state, actions);
}

function syncProgramDefaults(prog, sources, slotBox) {
  const first = prog.source_ids[0] || "";
  prog.default_source_id = first;
  prog.fallback_source_id = prog.source_ids[1] || first;
  const pill = slotBox.querySelector(".default-pill");
  if (pill) {
    const defSrc = sources.find((s) => s.id === first);
    pill.textContent = t("default_lane", {
      name: defSrc ? defSrc.name : first,
    });
  }
}

function renderEditorSlots(slotBox, prog, state, actions) {
  const defId = prog.source_ids[0] || prog.default_source_id;
  const defSrc = state.sources.find((s) => s.id === defId);
  renderSlotList(slotBox, {
    slots: prog.slots,
    sources: state.sources,
    defaultSourceName: defSrc ? defSrc.name : defId,
    onCreateSlot: actions.createSlotAt,
    onSelectSlot: actions.openSlotModal,
    onDeleteSlot: actions.deleteSlot,
  });
}

function buildTopToolbar(actions, dirtyBadge, saveBtn) {
  return el("div", { className: "toolbar" }, [
    el("div", { className: "row" }, [
      el(
        "button",
        {
          className: "header-icon-btn",
          title: t("back"),
          "aria-label": t("back"),
          onClick: actions.goPrograms,
        },
        [backIcon()]
      ),
      el("h2", { text: t("edit_program_heading") }),
    ]),
    el("div", { className: "row" }, [dirtyBadge, saveBtn]),
  ]);
}

function buildSettingsForm(prog, state, syncSave, onSourcesChanged) {
  prog._picker = prog._picker || defaultSourceFilter();
  return el("section", { className: "card" }, [
    buildNameField(prog, syncSave),
    el("div", { className: "field" }, [
      el("label", { text: t("program_sources") }),
      el("div", { className: "muted", text: t("program_sources_hint") }),
      buildSourceOrderList({
        ids: prog.source_ids,
        sources: state.sources,
        filter: prog._picker,
        showRoleBadges: true,
        collapsiblePicker: true,
        initialPickerOpen: false,
        onChange: onSourcesChanged,
      }),
    ]),
  ]);
}

function buildNameField(prog, syncSave) {
  return el("div", { className: "field" }, [
    el("label", { text: t("program_name") }),
    el("input", {
      type: "text",
      value: prog.name,
      onInput: (e) => {
        prog.name = e.target.value;
        syncSave();
      },
    }),
  ]);
}
