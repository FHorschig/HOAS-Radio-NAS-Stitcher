import { formatRadioWindowSummary, parseMin } from "./content_summary.js";
import { el } from "./dom.js";
import { t } from "./i18n.js";
import { buildMusicTree } from "./music_tree.js";
import { buildEndTimeControl } from "./slot_time.js";

export function buildRadioWindowEditor(draft, rerender) {
  const previewEl = el("div", { className: "badge" });
  const updatePreview = () => {
    const res = validateRadioWindow(draft);
    previewEl.textContent = draft.hasWindow
      ? res.win
        ? formatRadioWindowSummary(res.win)
        : t(res.errorKey)
      : t("radio_window_always");
  };
  const items = [
    el("label", { className: "check-row" }, [
      el("input", {
        type: "checkbox",
        checked: draft.hasWindow,
        onChange: (e) => {
          draft.hasWindow = e.target.checked;
          rerender();
        },
      }),
      el("span", { text: t("radio_window_enable") }),
    ]),
  ];
  if (draft.hasWindow) {
    items.push(
      buildTimeInputs(draft, updatePreview, rerender),
      buildWeekdayButtons(draft, updatePreview)
    );
  }
  updatePreview();
  items.push(previewEl);
  return el("div", { className: "field content-sub-box" }, items);
}

function buildTimeInputs(draft, updatePreview, rerender) {
  const startIn = el("input", {
    type: "time",
    value: draft.startText,
    onInput: (e) => {
      draft.startText = e.target.value;
      updatePreview();
    },
  });
  const clearUntil = draft.repeat_hourly
    ? el("button", {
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
      })
    : null;
  const untilIn = el("input", {
    type: "time",
    value: draft.repeatUntilText,
    disabled: !draft.repeat_hourly,
    onInput: (e) => {
      draft.repeatUntilText = e.target.value;
      if (clearUntil) clearUntil.hidden = !e.target.value;
      updatePreview();
    },
  });
  return el("div", { className: "field" }, [
    el("div", { className: "form-grid" }, [
      el("div", { className: "field" }, [
        el("label", { text: t("slot_start") }),
        startIn,
      ]),
      el("div", { className: "field" }, [
        el("label", { text: t("slot_end") }),
        buildEndTimeControl(draft, updatePreview),
      ]),
    ]),
    el("div", { className: "form-grid" }, [
      el("label", { className: "check-row" }, [
        el("input", {
          type: "checkbox",
          checked: draft.repeat_hourly,
          onChange: (e) => {
            draft.repeat_hourly = e.target.checked;
            rerender();
          },
        }),
        el("span", { text: t("slot_repeat_hourly") }),
      ]),
      el("div", { className: "field" }, [
        el("label", { text: t("radio_repeat_until") }),
        el("div", { className: "time-input-wrap" }, [untilIn, clearUntil]),
      ]),
    ]),
  ]);
}

function buildWeekdayButtons(draft, updatePreview) {
  const names = t("weekdays");
  const btns = names.map((lbl, idx) => {
    const active = draft.weekdays.includes(idx);
    const btn = el("button", {
      className: active ? "btn-active" : "",
      text: lbl,
      onClick: () => {
        const pos = draft.weekdays.indexOf(idx);
        if (pos >= 0) {
          draft.weekdays.splice(pos, 1);
        } else {
          draft.weekdays.push(idx);
        }
        btn.className = draft.weekdays.includes(idx) ? "btn-active" : "";
        updatePreview();
      },
    });
    return btn;
  });
  return el("div", { className: "field" }, [
    el("label", { text: t("slot_weekdays") }),
    el("div", { className: "row" }, btns),
  ]);
}

export function validateRadioWindow(draft) {
  if (!draft.hasWindow) {
    return { win: null, errorKey: "" };
  }
  const s = parseMin(draft.startText);
  const e = parseMin(draft.endText);
  if (s === null || e === null || e <= s) {
    return { win: null, errorKey: "slot_time_invalid" };
  }
  if (draft.repeat_hourly && e - s > 60) {
    return { win: null, errorKey: "slot_hourly_invalid" };
  }
  const until =
    draft.repeat_hourly && draft.repeatUntilText
      ? parseMin(draft.repeatUntilText)
      : null;
  if (draft.repeat_hourly && draft.repeatUntilText) {
    if (until === null || until < s) {
      return { win: null, errorKey: "slot_until_invalid" };
    }
  }
  if (!draft.weekdays.length) {
    return { win: null, errorKey: "err_validation_error" };
  }
  return {
    errorKey: "",
    win: {
      start_minute: s,
      end_minute: e,
      repeat_hourly: Boolean(draft.repeat_hourly),
      repeat_until_minute: until,
      weekdays: [...draft.weekdays].sort((a, b) => a - b),
    },
  };
}

export function extractRadioWindow(draft) {
  return validateRadioWindow(draft).win;
}

export function buildMusicContentEditor(draft, modal, loadFiles) {
  const pid = draft.parent_source_id;
  if (modal.loadingParentId === pid) {
    return el("div", { className: "muted", text: t("loading_items") });
  }
  if (modal.loadError) {
    return el("div", { className: "badge badge-err", text: modal.loadError });
  }
  const files = modal.fileCache.get(pid) || [];
  if (!modal.treeUi) {
    modal.treeUi = { query: "", sort: "name_asc", expanded: new Set() };
  }
  return el("div", { className: "field content-sub-box" }, [
    buildMusicTree({
      files,
      cfg: draft,
      ui: modal.treeUi,
      onRefresh: () => loadFiles(true),
    }),
  ]);
}
