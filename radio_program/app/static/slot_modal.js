import { clearEl, el, formatHHMM, parseHHMM } from "./dom.js";
import { t, weekdayLabels } from "./i18n.js";
import { buildSourcesSection } from "./slot_sources.js";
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
    const hasPod = hasPodcastSource(draft.source_ids, state.sources);
    const errBadge = errText
      ? el("div", { className: "badge badge-err", text: errText })
      : null;
    const box = el("div", { className: "modal-box" }, [
      el("h3", { text: t("slot_inspector") }),
      buildNameEnabledRow(draft),
      buildTimeInputsRow(draft),
      buildModeRow(draft, rerender),
      buildSourcesSection(draft, state.sources, actions, rerender),
      buildHourlyCheckbox(draft, rerender),
      buildWeekdaysRow(draft, rerender),
      hasPod ? buildEndOnEpCheckbox(draft) : null,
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
    startText: formatHHMM(slot.start_minute),
    endText: formatHHMM(slot.end_minute),
    weekdays: [...slot.weekdays],
    source_ids: [...slot.source_ids],
  };
}

function hasPodcastSource(sourceIds, sources) {
  const byId = new Map(sources.map((s) => [s.id, s]));
  return sourceIds.some((id) => byId.get(id)?.type === "podcast");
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

function buildTimeInputsRow(draft) {
  return el("div", { className: "form-grid" }, [
    el("div", { className: "field" }, [
      el("label", { text: t("slot_start") }),
      el("input", {
        type: "text",
        value: draft.startText,
        placeholder: "08:00",
        onInput: (e) => {
          draft.startText = e.target.value;
        },
      }),
    ]),
    el("div", { className: "field" }, [
      el("label", { text: t("slot_end") }),
      el("input", {
        type: "text",
        value: draft.endText,
        placeholder: "08:15",
        onInput: (e) => {
          draft.endText = e.target.value;
        },
      }),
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

function buildHourlyCheckbox(draft, rerender) {
  return el("label", { className: "row" }, [
    el("input", {
      type: "checkbox",
      checked: draft.repeat_hourly,
      onChange: (e) => {
        draft.repeat_hourly = e.target.checked;
        rerender();
      },
    }),
    el("span", { text: t("slot_repeat_hourly") }),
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

function buildEndOnEpCheckbox(draft) {
  return el("label", { className: "row" }, [
    el("input", {
      type: "checkbox",
      checked: draft.end_on_episode_conclude,
      onChange: (e) => {
        draft.end_on_episode_conclude = e.target.checked;
      },
    }),
    el("span", { text: t("slot_end_on_ep") }),
  ]);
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
  const start = parseHHMM(draft.startText, false);
  const end = parseHHMM(draft.endText, true);
  if (start === null || end === null || end <= start) {
    onError(t("slot_time_invalid"));
    return;
  }
  const dur = end - start;
  if (draft.repeat_hourly && (dur > 59 || (start % 60) + dur > 60)) {
    onError(t("slot_hourly_invalid"));
    return;
  }
  if (draft.source_ids.length === 0) {
    onError(t("slot_need_source"));
    return;
  }
  actions.saveSlot(idx, {
    id: draft.id,
    name: draft.name.trim() || "Slot",
    enabled: draft.enabled,
    selection_mode: draft.selection_mode,
    start_minute: start,
    end_minute: end,
    repeat_hourly: draft.repeat_hourly,
    weekdays: draft.weekdays,
    end_on_episode_conclude: draft.end_on_episode_conclude,
    sort_order: draft.sort_order ?? (idx >= 0 ? idx : 0),
    source_ids: draft.source_ids,
  });
}
