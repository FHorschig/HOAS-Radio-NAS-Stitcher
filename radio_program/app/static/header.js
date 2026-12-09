import { clearEl, el } from "./dom.js";
import { formatError, formatNote, getLang, t } from "./i18n.js";
import {
  castIcon, flagIcon, pauseIcon, playIcon, queueIcon,
} from "./icons.js";

export function renderHeader(root, state, actions) {
  clearEl(root);
  root.appendChild(renderLeft(state, actions));
  root.appendChild(renderCenter(state, actions));
  root.appendChild(renderRight(state, actions));
}

function renderLeft(state, actions) {
  const st = state.status;
  const progName = st ? st.active_program_name : t("app_title");
  const isContent = state.view === "content";
  return el("div", { className: "header-left" }, [
    el("span", { className: "brand", onClick: () => actions.goPrograms() }, [
      el("img", { className: "brand-logo", src: "./logo.png", alt: "" }),
      el("span", { text: t("app_title") }),
    ]),
    el("button", {
      className: "program-pill",
      text: progName,
      onClick: () =>
        st ? actions.openProgram(st.active_program_id) : actions.goPrograms(),
    }),
    el("button", {
      className: isContent ? "program-pill btn-active" : "program-pill",
      text: t("content_tab"),
      onClick: () => actions.goContent(),
    }),
  ]);
}

function renderCenter(state, actions) {
  const st = state.status;
  const items = [renderNowPlayingBox(st, actions)];
  if (st && st.can_vote) {
    items.push(renderVoteBtn(st, 1, "👍", t("vote_up"), actions));
    items.push(renderVoteBtn(st, -1, "👎", t("vote_down"), actions));
  }
  if (st && st.can_skip_song) {
    items.push(
      el("button", { text: t("skip_song"), onClick: actions.skipSong })
    );
  }
  if (st && st.can_skip_slot) {
    items.push(
      el("button", { text: t("skip_slot"), onClick: actions.skipSlot })
    );
  }
  const upActive = state.modal?.kind === "upcoming";
  items.push(
    el("button", {
      className: upActive ? "header-icon-btn btn-active" : "header-icon-btn",
      title: t("upcoming_btn"),
      "aria-label": t("upcoming_btn"),
      "aria-pressed": String(upActive),
      onClick: actions.openUpcoming,
    }, [queueIcon()])
  );
  return el("div", {
    className: "header-center",
    onClick: (evt) => {
      if (!evt.target?.closest?.("button")) actions.openUpcoming();
    },
  }, items);
}

function renderNowPlayingBox(st, actions) {
  const title = resolveNowTitle(st);
  const children = [el("span", { className: "now-title", text: title })];
  if (st && st.active_slot_name) {
    children.push(el("span", {
      className: "badge", text: t("slot_prefix", { name: st.active_slot_name }),
    }));
  }
  if (st && st.on_fallback) {
    children.push(
      el("span", { className: "badge badge-warn", text: t("fallback_badge") })
    );
  }
  appendFeedbackBadges(st, children);
  return el("div", {
    className: "now-playing",
    role: "button",
    tabIndex: 0,
    title: t("upcoming_btn"),
    "aria-label": t("upcoming_btn"),
    onKeyDown: (evt) => {
      if (evt.key === "Enter" || evt.key === " ") {
        evt.preventDefault();
        actions.openUpcoming();
      }
    },
  }, children);
}

function appendFeedbackBadges(st, children) {
  if (st && st.status_note_code) {
    children.push(
      el("span", { className: "badge", text: formatNote(st.status_note_code) })
    );
  }
  if (st && st.last_error_code) {
    children.push(el("span", {
      className: "badge badge-err",
      text: formatError(st.last_error_code),
      title: st.last_error_detail || "",
    }));
  }
}

function resolveNowTitle(st) {
  if (!st || st.state === "dormant") return t("dormant");
  if (st.state === "starting") return t("starting");
  if (st.state === "error") return t("error_state");
  return st.current_title || st.active_source_name || t("dormant");
}

function renderVoteBtn(st, val, icon, label, actions) {
  const active = st.current_vote === val;
  return el("button", {
    className: active ? "btn-active" : "",
    text: icon,
    title: label,
    "aria-label": label,
    onClick: () => actions.vote(active ? 0 : val),
  });
}

function isCastingActive(state) {
  return Boolean(state.castData?.devices?.some((dev) => dev.is_casting_us));
}

function renderListenBtn(state, actions) {
  const label = state.listening ? t("pause_listen") : t("listen");
  return el("button", {
    className: state.listening
      ? "header-icon-btn btn-active"
      : "header-icon-btn",
    title: label,
    "aria-label": label,
    "aria-pressed": String(Boolean(state.listening)),
    onClick: actions.toggleListen,
  }, [state.listening ? pauseIcon() : playIcon()]);
}

function renderCastBtn(state, actions) {
  const casting = isCastingActive(state);
  const castCls = casting
    ? "header-icon-btn btn-cast-active"
    : state.castOpen
      ? "header-icon-btn btn-active"
      : "header-icon-btn";
  const label = casting ? t("cast_casting") : t("cast_btn");
  return el("button", {
    className: castCls,
    title: label,
    "aria-label": label,
    "aria-pressed": String(casting),
    "aria-expanded": String(Boolean(state.castOpen)),
    onClick: actions.toggleCast,
  }, [castIcon(casting)]);
}

function renderLangBtn(actions) {
  const lang = getLang();
  const nextLang = lang === "de" ? "en" : "de";
  return el("button", {
    className: "header-icon-btn lang-toggle-btn",
    role: "switch",
    "aria-checked": String(lang === "en"),
    title: t("lang_toggle"),
    "aria-label": t("lang_toggle"),
    onClick: () => actions.setLanguage(nextLang),
  }, [flagIcon(lang)]);
}

function renderRight(state, actions) {
  return el("div", { className: "header-right" }, [
    renderListenBtn(state, actions),
    renderCastBtn(state, actions),
    renderLangBtn(actions),
  ]);
}

export function renderCastPopover(root, state, actions) {
  if (!state.castOpen) {
    root.hidden = true;
    clearEl(root);
    return;
  }
  root.hidden = false;
  clearEl(root);
  const castData = state.castData;
  root.appendChild(
    el("div", { className: "toolbar" }, [
      el("strong", { text: t("cast_title") }),
      el("div", { className: "row" }, [
        el("button", { text: t("cast_refresh"), onClick: actions.refreshCast }),
        el("button", { text: t("close"), onClick: actions.toggleCast }),
      ]),
    ])
  );
  root.appendChild(renderCastList(castData, actions));
}

function renderCastList(castData, actions) {
  if (!castData) {
    return el("div", { className: "muted", text: t("starting") });
  }
  if (castData.backend === "unavailable") {
    return el("div", { className: "muted", text: t("cast_unavailable") });
  }
  if (!castData.devices || castData.devices.length === 0) {
    return el("div", { className: "muted", text: t("cast_empty") });
  }
  const rows = castData.devices.map((dev) => renderCastRow(dev, actions));
  return el("div", { className: "field" }, rows);
}

function renderCastRow(dev, actions) {
  const casting = Boolean(dev.is_casting_us);
  const label = casting ? t("cast_stop") : t("cast_play");
  const btn = el("button", {
    className: casting
      ? "header-icon-btn btn-danger"
      : "header-icon-btn btn-primary",
    title: label,
    "aria-label": label,
    onClick: () =>
      (casting ? actions.castStop : actions.castPlay)(dev.device_id),
  }, [castIcon(casting)]);
  return el("div", { className: "list-item" }, [
    el("div", {}, [
      el("div", { text: dev.name }),
      el("div", {
        className: casting ? "badge badge-ok" : "muted",
        text: casting ? t("cast_casting") : dev.state,
      }),
    ]),
    btn,
  ]);
}
