import { el, formatHHMM, parseHHMM } from "./dom.js";
import { t } from "./i18n.js";

export function formatTimeInput(minute) {
  if (minute === null || minute === undefined || Number.isNaN(minute)) {
    return "";
  }
  const clamped = Math.max(0, Math.min(1439, Number(minute)));
  return formatHHMM(clamped);
}

export function buildEndTimeControl(draft, onUpdate = null) {
  const is24 = draft.endText === "24:00";
  let btn;
  const input = el("input", {
    type: "time",
    value: is24 ? "" : draft.endText || "",
    disabled: is24,
    onInput: (e) => {
      draft.endText = e.target.value;
      if (onUpdate) onUpdate();
    },
  });
  btn = el("button", {
    type: "button",
    className: is24 ? "time-24-btn btn-active" : "time-24-btn",
    text: "24:00",
    title: t("end_of_day_title"),
    "aria-label": t("end_of_day_title"),
    "aria-pressed": String(is24),
    onClick: () => {
      const next = draft.endText === "24:00" ? "23:59" : "24:00";
      draft.endText = next;
      const on = next === "24:00";
      input.disabled = on;
      input.value = on ? "" : next;
      btn.className = on ? "time-24-btn btn-active" : "time-24-btn";
      btn.setAttribute("aria-pressed", String(on));
      if (onUpdate) onUpdate();
    },
  });
  return el("div", { className: "time-input-wrap" }, [input, btn]);
}

export function buildTimeInputsRow(draft) {
  return el("div", { className: "form-grid" }, [
    el("div", { className: "field" }, [
      el("label", { text: t("slot_start") }),
      el("input", {
        type: "time",
        value: draft.startText,
        onInput: (e) => {
          draft.startText = e.target.value;
        },
      }),
    ]),
    el("div", { className: "field" }, [
      el("label", { text: t("slot_end") }),
      buildEndTimeControl(draft),
    ]),
  ]);
}

export function buildRepeatUntilControl(draft, opts = {}) {
  const { disabled = false, onUpdate = null, onClear = null } = opts;
  const is24 = draft.repeatUntilText === "24:00";
  let clearBtn;
  let btn24;
  const input = el("input", {
    type: "time",
    value: is24 ? "" : draft.repeatUntilText || "",
    disabled: disabled || is24,
    onInput: (e) => {
      draft.repeatUntilText = e.target.value;
      clearBtn.hidden = disabled || !e.target.value;
      if (onUpdate) onUpdate();
    },
  });
  btn24 = el("button", {
    type: "button",
    className: is24 ? "time-24-btn btn-active" : "time-24-btn",
    text: "24:00",
    disabled,
    title: t("end_of_day_title"),
    "aria-label": t("end_of_day_title"),
    "aria-pressed": String(is24),
    onClick: () => {
      const next = draft.repeatUntilText === "24:00" ? "23:59" : "24:00";
      draft.repeatUntilText = next;
      const on = next === "24:00";
      input.disabled = disabled || on;
      input.value = on ? "" : next;
      btn24.className = on ? "time-24-btn btn-active" : "time-24-btn";
      btn24.setAttribute("aria-pressed", String(on));
      clearBtn.hidden = disabled || !next;
      if (onUpdate) onUpdate();
    },
  });
  clearBtn = el("button", {
    type: "button",
    className: "time-clear-btn",
    text: "×",
    hidden: disabled || !draft.repeatUntilText,
    title: t("clear_time"),
    "aria-label": t("clear_time"),
    onClick: () => {
      draft.repeatUntilText = "";
      input.disabled = disabled;
      input.value = "";
      btn24.className = "time-24-btn";
      btn24.setAttribute("aria-pressed", "false");
      clearBtn.hidden = true;
      if (onClear) onClear();
      else if (onUpdate) onUpdate();
    },
  });
  return el("div", { className: "time-input-wrap" }, [input, btn24, clearBtn]);
}

export function buildHourlyRow(draft, rerender) {
  const toggle = el("label", { className: "row" }, [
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
  if (!draft.repeat_hourly) {
    return toggle;
  }
  return el("div", { className: "form-grid" }, [
    toggle,
    el("div", { className: "field" }, [
      el("label", { text: t("radio_repeat_until") }),
      buildRepeatUntilControl(draft, { onClear: rerender }),
    ]),
  ]);
}

export function validateSlotDraft(draft) {
  const start = parseHHMM(draft.startText, false);
  const end = parseHHMM(draft.endText, true);
  if (start === null || end === null || end <= start) {
    return { ok: false, errorKey: "slot_time_invalid" };
  }
  let repeatUntil = null;
  if (draft.repeat_hourly) {
    if (end - start > 60) {
      return { ok: false, errorKey: "slot_hourly_invalid" };
    }
    if (draft.repeatUntilText) {
      repeatUntil = parseHHMM(draft.repeatUntilText, true);
      if (repeatUntil === null || repeatUntil < start) {
        return { ok: false, errorKey: "slot_until_invalid" };
      }
    }
  }
  if (!draft.source_ids?.length) {
    return { ok: false, errorKey: "slot_need_source" };
  }
  return { ok: true, start, end, repeatUntil };
}
