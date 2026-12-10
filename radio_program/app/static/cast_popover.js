import { clearEl, el } from "./dom.js";
import { t } from "./i18n.js";
import { castIcon } from "./icons.js";
import { closeIcon, refreshIcon } from "./icons_actions.js";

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
        el(
          "button",
          {
            className: "header-icon-btn",
            title: t("cast_refresh"),
            "aria-label": t("cast_refresh"),
            onClick: actions.refreshCast,
          },
          [refreshIcon()]
        ),
        el(
          "button",
          {
            className: "header-icon-btn",
            title: t("close"),
            "aria-label": t("close"),
            onClick: actions.toggleCast,
          },
          [closeIcon()]
        ),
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
