import { clearEl, el } from "./dom.js";
import { t } from "./i18n.js";

function episodeKey(ep) {
  return `${ep.source_id}\n${ep.episode_guid}`;
}

export function formatMb(bytes) {
  return (Math.max(0, Number(bytes) || 0) / (1024 * 1024)).toFixed(1);
}

export function renderClearCacheModal(root, state, actions) {
  clearEl(root);
  const modal = state.modal;
  const episodes = modal.episodes || [];
  if (!modal.selected) {
    modal.selected = new Set(episodes.map(episodeKey));
  }
  const selected = modal.selected;
  const listEl = el("div", { className: "list-scroll" });
  const delBtn = el("button", {
    className: "btn-danger",
    onClick: () => submitClear(episodes, selected, actions),
  });

  function redraw() {
    clearEl(listEl);
    delBtn.textContent = t("clear_cache_confirm", { count: selected.size });
    delBtn.disabled = selected.size === 0;
    for (const ep of episodes) {
      listEl.appendChild(buildEpisodeRow(ep, selected, redraw));
    }
  }

  redraw();
  root.appendChild(
    el("div", { className: "modal-box content-modal" }, [
      el("h3", { text: t("clear_cache_title") }),
      el("p", { className: "muted", text: t("clear_cache_hint") }),
      el("div", { className: "row" }, [
        el("button", {
          text: t("clear_cache_select_all"),
          onClick: () => {
            selected.clear();
            for (const ep of episodes) selected.add(episodeKey(ep));
            redraw();
          },
        }),
        el("button", {
          text: t("clear_cache_select_none"),
          onClick: () => {
            selected.clear();
            redraw();
          },
        }),
      ]),
      listEl,
      el("div", { className: "row" }, [
        delBtn,
        el("button", { text: t("cancel"), onClick: actions.closeModal }),
      ]),
    ])
  );
}

function buildEpisodeRow(ep, selected, redraw) {
  const key = episodeKey(ep);
  const cb = el("input", {
    type: "checkbox",
    checked: selected.has(key),
    onChange: () => {
      if (cb.checked) selected.add(key);
      else selected.delete(key);
      redraw();
    },
  });
  const datePart = ep.published_at ? ep.published_at.slice(0, 10) : "";
  const sub = [ep.source_name, datePart, `${formatMb(ep.file_size_bytes)} MB`]
    .filter(Boolean)
    .join(" · ");
  const badges = ep.is_played
    ? el("span", { className: "badge", text: t("played_badge") })
    : null;
  return el("label", { className: "list-item ep-row" }, [
    cb,
    el("div", { className: "list-item-main" }, [
      el("div", { text: ep.episode_title }),
      el("div", { className: "muted list-sub", text: sub }),
    ]),
    badges,
  ]);
}

function submitClear(episodes, selected, actions) {
  const toDelete = episodes
    .filter((ep) => selected.has(episodeKey(ep)))
    .map((ep) => ({
      source_id: ep.source_id,
      episode_guid: ep.episode_guid,
    }));
  actions.confirmClearCache(toDelete);
}
