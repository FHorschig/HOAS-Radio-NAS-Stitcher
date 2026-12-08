import { clearEl, el } from "./dom.js";
import { formatError, formatNote, getLang, t } from "./i18n.js";

export function renderHeader(root, state, actions) {
  clearEl(root);
  const st = state.status;
  root.appendChild(renderLeft(st, actions));
  root.appendChild(renderCenter(state, actions));
  root.appendChild(renderRight(state, actions));
}

function renderLeft(st, actions) {
  const progName = st ? st.active_program_name : t("app_title");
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
  ]);
}

function renderCenter(state, actions) {
  const st = state.status;
  const items = [renderNowPlayingBox(st)];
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
  items.push(
    el("button", {
      className: state.modal?.kind === "upcoming" ? "btn-active" : "",
      text: t("upcoming_btn"),
      onClick: actions.openUpcoming,
    })
  );
  return el("div", { className: "header-center" }, items);
}

function renderNowPlayingBox(st) {
  const title = resolveNowTitle(st);
  const children = [el("span", { className: "now-title", text: title })];
  if (st && st.active_slot_name) {
    children.push(
      el("span", {
        className: "badge",
        text: t("slot_prefix", { name: st.active_slot_name }),
      })
    );
  }
  if (st && st.on_fallback) {
    children.push(
      el("span", { className: "badge badge-warn", text: t("fallback_badge") })
    );
  }
  appendFeedbackBadges(st, children);
  return el("div", { className: "now-playing" }, children);
}

function appendFeedbackBadges(st, children) {
  if (st && st.status_note_code) {
    children.push(
      el("span", {
        className: "badge",
        text: formatNote(st.status_note_code),
      })
    );
  }
  if (st && st.last_error_code) {
    children.push(
      el("span", {
        className: "badge badge-err",
        text: formatError(st.last_error_code),
        title: st.last_error_detail || "",
      })
    );
  }
}

function resolveNowTitle(st) {
  if (!st || st.state === "dormant") {
    return t("dormant");
  }
  if (st.state === "starting") {
    return t("starting");
  }
  if (st.state === "error") {
    return t("error_state");
  }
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

function renderRight(state, actions) {
  const lang = getLang();
  const listenText = state.listening ? t("stop_listen") : t("listen");
  return el("div", { className: "header-right" }, [
    el("button", {
      className: state.listening ? "btn-active" : "",
      text: listenText,
      onClick: actions.toggleListen,
    }),
    el("button", {
      className: state.castOpen ? "btn-active" : "",
      text: t("cast_btn"),
      onClick: actions.toggleCast,
    }),
    el("button", {
      className: lang === "de" ? "btn-active" : "",
      text: "DE",
      onClick: () => actions.setLanguage("de"),
    }),
    el("button", {
      className: lang === "en" ? "btn-active" : "",
      text: "EN",
      onClick: () => actions.setLanguage("en"),
    }),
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
  return el(
    "div",
    { className: "field" },
    castData.devices.map((dev) => renderCastRow(dev, actions))
  );
}

function renderCastRow(dev, actions) {
  const btn = dev.is_casting_us
    ? el("button", {
        className: "btn-danger",
        text: t("cast_stop"),
        onClick: () => actions.castStop(dev.device_id),
      })
    : el("button", {
        className: "btn-primary",
        text: t("cast_play"),
        onClick: () => actions.castPlay(dev.device_id),
      });
  return el("div", { className: "list-item" }, [
    el("div", {}, [
      el("div", { text: dev.name }),
      el("div", {
        className: dev.is_casting_us ? "badge badge-ok" : "muted",
        text: dev.is_casting_us ? t("cast_casting") : dev.state,
      }),
    ]),
    btn,
  ]);
}
