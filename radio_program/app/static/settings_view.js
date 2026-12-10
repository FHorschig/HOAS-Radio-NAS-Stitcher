import { api } from "./api.js";
import { formatMb } from "./clear_cache_modal.js";
import { clearEl, el } from "./dom.js";
import { t } from "./i18n.js";
import { saveIcon } from "./icons_actions.js";
import { renderPodcastCacheCard } from "./podcast_cache_card.js";
import { promptUnsavedChanges } from "./unsaved.js";

function clampFade(raw) {
  const num = Number(raw);
  if (!Number.isFinite(num)) {
    return 0;
  }
  return Math.max(0, Math.min(5000, Math.round(num)));
}

export function settingsSnapshot(settings) {
  if (!settings) {
    return "";
  }
  return JSON.stringify({
    crossfade_ms: clampFade(settings.crossfade_ms),
    same_source_crossfade_ms: clampFade(settings.same_source_crossfade_ms),
  });
}

export function isSettingsDirty(state) {
  if (state.view !== "settings" || !state.settingsDraft) {
    return false;
  }
  return settingsSnapshot(state.settingsDraft) !== state.settingsBaseline;
}

export async function loadSettingsView(state) {
  state.settingsError = "";
  try {
    const [cfg, cache] = await Promise.all([
      api.getSettings(),
      api.getPodcastCache().catch(() => null),
    ]);
    state.settings = { ...cfg };
    state.settingsDraft = { ...cfg };
    state.settingsBaseline = settingsSnapshot(cfg);
    if (cache) state.podcastCache = cache;
  } catch (err) {
    state.settingsDraft = null;
    state.settingsBaseline = "";
    state.settingsError = err.message || t("settings_load_error");
    throw err;
  }
}

export function clearSettingsDraft(state) {
  state.settingsDraft = null;
  state.settingsBaseline = "";
  state.settingsError = "";
}

export async function guardSettingsLeave(state, saveFn) {
  if (!isSettingsDirty(state)) {
    return true;
  }
  const choice = await promptUnsavedChanges({ allowSave: true });
  if (choice === "stay") {
    return false;
  }
  if (choice === "save") {
    return Boolean(await saveFn());
  }
  return true;
}

export function buildSettingsActions(ctx) {
  const { state, runAction, render } = ctx;
  return {
    goSettings: () => ctx.navigateTo("#settings"),
    saveSettings: () =>
      runAction(async () => {
        const draft = state.settingsDraft || {};
        const saved = await api.updateSettings({
          crossfade_ms: clampFade(draft.crossfade_ms),
          same_source_crossfade_ms: clampFade(draft.same_source_crossfade_ms),
        });
        state.settings = { ...saved };
        state.settingsDraft = { ...saved };
        state.settingsBaseline = settingsSnapshot(saved);
        render.all();
      }, t("saved_ok")),
    toggleAutoDeletePlayed: (enabled) =>
      runAction(async () => {
        await api.updatePodcastCacheSettings(enabled);
        state.podcastCache = await api.getPodcastCache();
        render.main();
      }, t("saved_ok")),
    openClearCacheModal: () =>
      runAction(async () => {
        const cache = await api.getPodcastCache();
        state.podcastCache = cache;
        state.modal = { kind: "clear_cache", episodes: cache.episodes || [] };
        render.modal();
      }),
    confirmClearCache: (episodes) =>
      runAction(async () => {
        const res = await api.clearPodcastCache(episodes);
        state.podcastCache = await api.getPodcastCache();
        state.modal = null;
        render.all();
        ctx.notify?.(
          t("clear_cache_done", {
            count: res.deleted_count,
            mb: formatMb(res.freed_bytes),
          })
        );
      }),
  };
}

function syncDirtyBadge(state) {
  const badge = document.querySelector(".unsaved-badge");
  if (badge) {
    badge.hidden = !isSettingsDirty(state);
  }
}

function buildFadeControl(labelKey, hintKey, val, onChange) {
  const range = el("input", {
    type: "range",
    min: 0,
    max: 5000,
    step: 50,
    value: val,
  });
  const num = el("input", {
    type: "number",
    className: "fade-num-input",
    min: 0,
    max: 5000,
    step: 50,
    value: val,
  });
  range.addEventListener("input", () => {
    const next = clampFade(range.value);
    num.value = String(next);
    onChange(next);
  });
  num.addEventListener("input", () => {
    const next = clampFade(num.value);
    range.value = String(next);
    onChange(next);
  });
  num.addEventListener("blur", () => {
    const next = clampFade(num.value);
    num.value = String(next);
    range.value = String(next);
    onChange(next);
  });
  return el("div", { className: "field" }, [
    el("label", { text: t(labelKey) }),
    el("div", { className: "muted", text: t(hintKey) }),
    el("div", { className: "fade-control-row" }, [
      range,
      num,
      el("span", { className: "muted", text: "ms" }),
    ]),
  ]);
}

function renderSettingsError(state, actions) {
  return el("div", {}, [
    el("div", { className: "toolbar" }, [
      el("h2", { text: t("settings_heading") }),
    ]),
    el("section", { className: "card" }, [
      el("div", {
        className: "badge badge-err",
        text: state.settingsError || t("settings_load_error"),
      }),
      el("div", { className: "card-actions" }, [
        el("button", { text: t("retry"), onClick: actions.goSettings }),
      ]),
    ]),
  ]);
}

export function renderSettingsView(root, state, actions) {
  clearEl(root);
  const draft = state.settingsDraft;
  if (!draft) {
    if (state.settingsError) {
      root.appendChild(renderSettingsError(state, actions));
      return;
    }
    root.appendChild(el("div", { className: "muted", text: t("starting") }));
    return;
  }
  const badge = el("span", {
    className: "badge badge-warn unsaved-badge",
    text: t("unsaved_badge"),
    hidden: !isSettingsDirty(state),
  });
  const saveBtn = el(
    "button",
    {
      className: "header-icon-btn btn-primary",
      title: t("save"),
      "aria-label": t("save"),
      onClick: actions.saveSettings,
    },
    [saveIcon()]
  );
  const update = (key, next) => {
    draft[key] = next;
    syncDirtyBadge(state);
  };
  root.appendChild(
    el("div", { className: "toolbar" }, [
      el("h2", { text: t("settings_heading") }),
      el("div", { className: "row" }, [badge, saveBtn]),
    ])
  );
  root.appendChild(
    el("section", { className: "card" }, [
      el("h3", { text: t("fading_section") }),
      buildFadeControl(
        "fade_global_label",
        "fade_global_hint",
        draft.crossfade_ms,
        (v) => update("crossfade_ms", v)
      ),
      buildFadeControl(
        "fade_same_source_label",
        "fade_same_source_hint",
        draft.same_source_crossfade_ms,
        (v) => update("same_source_crossfade_ms", v)
      ),
      el("div", { className: "info-callout", text: t("fade_podcast_notice") }),
    ])
  );
  root.appendChild(renderPodcastCacheCard(state, actions));
}
