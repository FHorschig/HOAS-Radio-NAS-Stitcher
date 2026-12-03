import { clearEl, el } from "./dom.js";
import { t } from "./i18n.js";
import { renderTimeline } from "./timeline.js";

export function renderEditorView(root, state, actions) {
  clearEl(root);
  const prog = state.editorProgram;
  if (!prog) {
    root.appendChild(el("div", { className: "muted", text: t("starting") }));
    return;
  }
  root.appendChild(buildTopToolbar(actions));
  root.appendChild(buildSettingsForm(prog, state.sources, actions));
  const timelineBox = el("section", { className: "timeline-panel" });
  const defSrc = state.sources.find((s) => s.id === prog.default_source_id);
  renderTimeline(timelineBox, {
    slots: prog.slots,
    detailed: state.timelineDetailed,
    defaultSourceName: defSrc ? defSrc.name : prog.default_source_id,
    onZoom: actions.setTimelineZoom,
    onCreateSlot: actions.createSlotAt,
    onSelectSlot: actions.openSlotModal,
    onUpdateSlotTime: actions.updateSlotTime,
    onFinishDrag: actions.renderMainOnly,
  });
  root.appendChild(timelineBox);
}

function buildTopToolbar(actions) {
  return el("div", { className: "toolbar" }, [
    el("div", { className: "row" }, [
      el("button", { text: t("back"), onClick: actions.goPrograms }),
      el("h2", { text: t("edit_program_heading") }),
    ]),
    el("button", {
      className: "btn-primary",
      text: t("save"),
      onClick: actions.saveProgram,
    }),
  ]);
}

function buildSettingsForm(prog, sources, actions) {
  return el("section", { className: "card" }, [
    el("div", { className: "form-grid" }, [
      el("div", { className: "field" }, [
        el("label", { text: t("program_name") }),
        el("input", {
          type: "text",
          value: prog.name,
          onInput: (e) => {
            prog.name = e.target.value;
          },
        }),
      ]),
      buildSourceField(
        t("default_source"),
        sources,
        prog.default_source_id,
        (v) => {
          prog.default_source_id = v;
          actions.renderMainOnly();
        }
      ),
      buildSourceField(
        t("fallback_source"),
        sources,
        prog.fallback_source_id,
        (v) => {
          prog.fallback_source_id = v;
        }
      ),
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
          },
        }),
      ]),
    ]),
    el("div", { className: "row" }, [
      el("button", {
        text: t("add_source"),
        onClick: () => actions.openSourceForm(null),
      }),
    ]),
  ]);
}

function buildSourceField(label, sources, selected, onChange) {
  const sel = el(
    "select",
    { onChange: (e) => onChange(e.target.value) },
    sources.map((s) => el("option", { value: s.id, text: s.name }))
  );
  sel.value = selected;
  return el("div", { className: "field" }, [
    el("label", { text: label }),
    sel,
  ]);
}
