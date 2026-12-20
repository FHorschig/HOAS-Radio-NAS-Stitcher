import { clearEl, el } from "./dom.js";
import { t } from "./i18n.js";
import {
  contentIcon, musicNoteIcon, radioIcon, settingsIcon, sourcesIcon,
} from "./icons.js";

export function renderBottomNav(root, state, actions) {
  if (!root) return;
  clearEl(root);
  const tabs = [
    ["programs", t("programs_heading"), radioIcon, actions.goPrograms],
    ["songs", t("songs_tab"), musicNoteIcon, actions.goSongs],
    ["content", t("content_tab"), contentIcon, actions.goContent],
    ["sources", t("sources_tab"), sourcesIcon, actions.goSources],
    ["settings", t("settings_heading"), settingsIcon, actions.goSettings],
  ];
  for (const [key, label, makeIcon, onTap] of tabs) {
    const active = state.view === key;
    root.appendChild(
      el(
        "button",
        {
          type: "button",
          className: active ? "bottom-nav-item active" : "bottom-nav-item",
          "aria-current": active ? "page" : "false",
          onClick: onTap,
        },
        [
          makeIcon(),
          el("span", { className: "bottom-nav-label", text: label }),
        ]
      )
    );
  }
}
