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
  const clearBtn = el("button", {
    type: "button",
    className: "time-clear-btn",
    text: "×",
    hidden: !draft.repeatUntilText,
    title: t("clear_time"),
    "aria-label": t("clear_time"),
    onClick: () => {
      draft.repeatUntilText = "";
      rerender();
    },
  });
  const untilInput = el("input", {
    type: "time",
    value: draft.repeatUntilText || "",
    onInput: (e) => {
      draft.repeatUntilText = e.target.value;
      clearBtn.hidden = !e.target.value;
    },
  });
  return el("div", { className: "form-grid" }, [
    toggle,
    el("div", { className: "field" }, [
      el("label", { text: t("radio_repeat_until") }),
      el("div", { className: "time-input-wrap" }, [untilInput, clearBtn]),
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
