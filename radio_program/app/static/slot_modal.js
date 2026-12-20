import { clearEl, el, formatHHMM } from "./dom.js";
import { t, weekdayLabels } from "./i18n.js";
import { buildSourcesSection } from "./slot_sources.js";
import {
  buildHourlyRow,
  buildTimeInputsRow,
  formatTimeInput,
  validateSlotDraft,
} from "./slot_time.js";
import { slotDraftSnapshot } from "./unsaved.js";

export function renderSlotModal(root, state, actions) {
  const idx = state.modal.slotIndex;
  const orig =
    idx >= 0 ? state.editorProgram.slots[idx] : state.modal.newSlot;
  if (!state.modal.draft) {
    state.modal.draft = cloneSlot(orig);
    state.modal.baseline = slotDraftSnapshot(state.modal.draft);
  }
  const draft = state.modal.draft;
  let errText = "";

  function rerender() {
    clearEl(root);
    const errBadge = errText
      ? el("div", { className: "badge badge-err", text: errText })
      : null;
    const box = el("div", { className: "modal-box" }, [
      el("h3", { text: t("slot_inspector") }),
      buildNameEnabledRow(draft),
      buildTimeInputsRow(draft),
      buildModeRow(draft, rerender),
      buildSourcesSection(draft, state.sources),
      buildHourlyRow(draft, rerender),
      buildWeekdaysRow(draft, rerender),
      buildSoftEndCheckbox(draft),
      errBadge,
      buildFooterButtons(draft, idx, actions, (msg) => {
        errText = msg;
        rerender();
      }),
    ]);
    root.appendChild(box);
  }
  rerender();
}

function cloneSlot(slot) {
  return {
    ...slot,
    startText: formatTimeInput(slot.start_minute),
    endText: formatHHMM(slot.end_minute),
    repeatUntilText:
      slot.repeat_until_minute != null
        ? formatHHMM(slot.repeat_until_minute)
        : "",
    weekdays: [...slot.weekdays],
    source_ids: [...slot.source_ids],
    soft_end: slot.soft_end !== false,
    source_fill_modes: { ...(slot.source_fill_modes || {}) },
  };
}

function buildNameEnabledRow(draft) {
  return el("div", { className: "form-grid" }, [
    el("div", { className: "field" }, [
      el("label", { text: t("slot_name") }),
      el("input", {
        type: "text",
        value: draft.name,
        onInput: (e) => {
          draft.name = e.target.value;
        },
      }),
    ]),
    el("label", { className: "row" }, [
      el("input", {
        type: "checkbox",
        checked: draft.enabled,
        onChange: (e) => {
          draft.enabled = e.target.checked;
        },
      }),
      el("span", { text: t("slot_enabled") }),
    ]),
  ]);
}

function buildModeRow(draft, rerender) {
  return el("div", { className: "field" }, [
    el("label", { text: t("slot_mode") }),
    el("div", { className: "row" }, [
      el("button", {
        className: draft.selection_mode === "queue" ? "btn-active" : "",
        text: t("mode_queue"),
        onClick: () => {
          draft.selection_mode = "queue";
          rerender();
        },
      }),
      el("button", {
        className: draft.selection_mode === "random" ? "btn-active" : "",
        text: t("mode_random"),
        onClick: () => {
          draft.selection_mode = "random";
          rerender();
        },
      }),
    ]),
  ]);
}

function buildWeekdaysRow(draft, rerender) {
  const labels = weekdayLabels();
  const pills = labels.map((lbl, dayIdx) => {
    const on = draft.weekdays.includes(dayIdx);
    return el("button", {
      className: on ? "weekday-pill btn-active" : "weekday-pill",
      text: lbl,
      onClick: () => toggleWeekday(draft, dayIdx, rerender),
    });
  });
  return el("div", { className: "field" }, [
    el("label", { text: t("slot_weekdays") }),
    el("div", { className: "weekday-row" }, pills),
  ]);
}

function toggleWeekday(draft, dayIdx, rerender) {
  const has = draft.weekdays.includes(dayIdx);
  if (has && draft.weekdays.length > 1) {
    draft.weekdays = draft.weekdays.filter((d) => d !== dayIdx);
  } else if (!has) {
    draft.weekdays = [...draft.weekdays, dayIdx].sort((a, b) => a - b);
  }
  rerender();
}

function buildSoftEndCheckbox(draft) {
  return el("label", { className: "row" }, [
    el("input", {
      type: "checkbox",
      checked: draft.soft_end !== false,
      onChange: (e) => {
        draft.soft_end = e.target.checked;
      },
    }),
    el("span", { text: t("slot_soft_end") }),
  ]);
}

function filteredFillModes(draft) {
  const raw = draft.source_fill_modes || {};
  const out = {};
  for (const sid of draft.source_ids) {
    if (raw[sid]) {
      out[sid] = raw[sid];
    }
  }
  return out;
}

function buildFooterButtons(draft, idx, actions, onError) {
  const delBtn =
    idx >= 0
      ? el("button", {
          className: "btn-danger",
          text: t("slot_delete"),
          onClick: () => actions.deleteSlot(idx),
        })
      : el("span");
  return el("div", { className: "toolbar" }, [
    delBtn,
    el("div", { className: "row" }, [
      el("button", { text: t("cancel"), onClick: actions.closeModal }),
      el("button", {
        className: "btn-primary",
        text: t("save"),
        onClick: () => validateAndSaveSlot(draft, idx, actions, onError),
      }),
    ]),
  ]);
}

function validateAndSaveSlot(draft, idx, actions, onError) {
  const res = validateSlotDraft(draft);
  if (!res.ok) {
    onError(t(res.errorKey));
    return;
  }
  actions.saveSlot(idx, {
    id: draft.id,
    name: draft.name.trim() || "Slot",
    enabled: draft.enabled,
    selection_mode: draft.selection_mode,
    start_minute: res.start,
    end_minute: res.end,
    repeat_hourly: draft.repeat_hourly,
    repeat_until_minute: res.repeatUntil,
    weekdays: draft.weekdays,
    soft_end: draft.soft_end !== false,
    source_fill_modes: filteredFillModes(draft),
    sort_order: draft.sort_order ?? (idx >= 0 ? idx : 0),
    source_ids: draft.source_ids,
  });
}
