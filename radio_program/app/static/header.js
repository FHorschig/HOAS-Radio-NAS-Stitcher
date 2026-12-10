import { clearEl, el } from "./dom.js";
import { formatError, formatNote, getLang, t } from "./i18n.js";
import { castIcon, flagIcon, pauseIcon, playIcon, queueIcon } from "./icons.js";

export function renderHeader(root, state, actions) {
  clearEl(root);
  root.appendChild(renderLeft(state, actions));
  root.appendChild(renderCenter(state, actions));
  root.appendChild(renderRight(state, actions));
}

function renderLeft(state, actions) {
  const st = state.status;
  const progName = st?.active_program_name || "";
  const brandText = [
    el("span", { className: "brand-title", text: t("app_title") }),
  ];
  if (progName) {
    brandText.push(el("span", { className: "brand-prog", text: progName }));
  }
  return el("div", { className: "header-left" }, [
    el("span", { className: "brand", onClick: () => actions.goPrograms() }, [
      el("img", { className: "brand-logo", src: "./logo.png", alt: "" }),
      el("span", { className: "brand-text" }, brandText),
    ]),
  ]);
}

function renderCenter(state, actions) {
  const st = state.status;
  const items = [renderNowPlayingBox(st, actions)];
  if (st && st.can_vote) {
    items.push(renderLikeBtn(st, actions));
    items.push(renderDislikeBtn(st, actions));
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

function renderLikeBtn(st, actions) {
  const active = st.current_vote === 1;
  const hot = Math.max(0, Math.min(4, Number(st.current_hotness) || 0));
  const scale = active ? +(1.08 + 0.1 * hot).toFixed(2) : 1;
  const label = active && hot > 0
    ? t("vote_up_hot", { level: hot.toFixed(1) })
    : t("vote_up");
  const cls = active
    ? "vote-btn vote-up-btn btn-active"
    : "vote-btn vote-up-btn";
  return el("button", {
    className: cls,
    title: label,
    "aria-label": label,
    "aria-pressed": String(active),
    onClick: () => actions.vote(1),
  }, [el("span", {
    className: "vote-icon",
    text: "👍",
    style: `--like-scale: ${scale}`,
  })]);
}

function renderDislikeBtn(st, actions) {
  const active = st.current_vote === -1;
  const cls = active
    ? "vote-btn vote-down-btn btn-danger"
    : "vote-btn vote-down-btn";
  return el("button", {
    className: cls,
    text: "👎",
    title: t("vote_down"),
    "aria-label": t("vote_down"),
    "aria-pressed": String(active),
    onClick: () => actions.vote(active ? 0 : -1),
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
