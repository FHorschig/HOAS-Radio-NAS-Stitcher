import { formatMb } from "./clear_cache_modal.js";
import { el } from "./dom.js";
import { t } from "./i18n.js";

export function renderPodcastCacheCard(state, actions) {
  const cache = state.podcastCache || {
    episodes: [],
    total_bytes: 0,
    auto_delete_played_episodes: false,
  };
  const eps = cache.episodes || [];
  const cb = el("input", {
    type: "checkbox",
    checked: Boolean(cache.auto_delete_played_episodes),
    onChange: () => actions.toggleAutoDeletePlayed(cb.checked),
  });
  const summaryText = eps.length
    ? t("cached_episodes_summary", {
        count: eps.length,
        mb: formatMb(cache.total_bytes),
      })
    : t("no_cached_episodes");
  return el("section", { className: "card" }, [
    el("h3", { text: t("podcast_cache_section") }),
    el("label", { className: "check-row" }, [
      cb,
      el("span", { text: t("auto_delete_label") }),
    ]),
    el("div", { className: "muted", text: t("auto_delete_hint") }),
    el("div", { className: "muted", text: summaryText }),
    el("div", { className: "card-actions" }, [
      el("button", {
        className: "btn-danger",
        disabled: eps.length === 0,
        text: t("clear_cache_btn"),
        onClick: actions.openClearCacheModal,
      }),
    ]),
  ]);
}
