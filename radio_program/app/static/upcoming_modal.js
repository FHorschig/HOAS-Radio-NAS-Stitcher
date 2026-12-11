import { clearEl, el } from "./dom.js";
import { t } from "./i18n.js";
import {
  closeIcon,
  playlistAddIcon,
  refreshIcon,
  restoreIcon,
  shuffleIcon,
} from "./icons_actions.js";

const SOURCE_BADGES = {
  file: ["type_file", "badge-file"],
  radio: ["type_radio", "badge-radio"],
  podcast: ["type_podcast", "badge-podcast"],
};

export function renderUpcomingModal(root, state, actions) {
  const prevScroll = root.querySelector(".upcoming-list")?.scrollTop || 0;
  clearEl(root);
  const data = state.upcomingData;
  const box = el("div", { className: "modal-box upcoming-modal" }, [
    buildHeaderBar(state, data, actions),
    ...buildBodyNodes(data, state, actions),
  ]);
  root.appendChild(box);
  const listEl = box.querySelector(".upcoming-list");
  if (listEl) listEl.scrollTop = prevScroll;
}

function buildHeaderBar(state, data, actions) {
  const busy = state.upcomingBusy;
  const progName = data ? data.program_name : state.status?.active_program_name;
  const skipCnt = data?.skipped_slot_count || 0;
  const skipLbl = t("upcoming_restore_skipped", { count: skipCnt });
  const skipNodes = [
    restoreIcon(),
    el("span", { className: "icon-btn-count", text: String(skipCnt) }),
  ];
  const head = el("div", { className: "upcoming-head" }, [
    el("h3", { className: "upcoming-heading", text: t("upcoming_title") }),
    svgBtn(closeIcon(), t("close"), false, actions.closeModal),
  ]);
  const controls = el("div", { className: "upcoming-controls" }, [
    progName ? el("span", { className: "badge", text: progName }) : el("span"),
    el("div", { className: "row" }, [
      svgBtn(playlistAddIcon(), t("queue_now"), false, () =>
        actions.openQueueNow(true)
      ),
      svgBtn(shuffleIcon(), t("upcoming_reshuffle"), busy || !data, () =>
        actions.reshuffleUpcoming()
      ),
      skipCnt > 0
        ? svgBtn(skipNodes, skipLbl, busy, actions.restoreSkippedSlots) : null,
      svgBtn(refreshIcon(), t("cast_refresh"), busy, actions.refreshUpcoming),
    ]),
  ]);
  return el("div", { className: "upcoming-header" }, [head, controls]);
}

function svgBtn(svgOrList, label, disabled, onClick) {
  const children = Array.isArray(svgOrList) ? svgOrList : [svgOrList];
  return el("button", {
    className: "header-icon-btn",
    title: label,
    "aria-label": label,
    disabled,
    onClick,
  }, children);
}

function buildBodyNodes(data, state, actions) {
  if (!data) {
    return [el("div", { className: "muted", text: t("upcoming_loading") })];
  }
  const nodes = [];
  if (data.probing_remaining > 0) {
    nodes.push(
      el("div", {
        className: "upcoming-probing",
        text: t("upcoming_probing", { count: data.probing_remaining }),
      })
    );
  }
  if (data.current) {
    nodes.push(buildCurrentBox(data.current, data.generated_at));
  }
  nodes.push(buildItemsList(data, state.upcomingBusy, actions));
  return nodes;
}

function buildCurrentBox(entry, genIso) {
  return el("div", { className: "upcoming-current" }, [
    el("div", { className: "upcoming-now-lbl", text: t("upcoming_now") }),
    renderEntryRow(entry, genIso, true, false, null),
  ]);
}

function buildItemsList(data, busy, actions) {
  if (!data.items || data.items.length === 0) {
    return el("div", { className: "muted", text: t("upcoming_empty") });
  }
  const seenSlots = new Set();
  const rows = data.items.map((entry) => {
    const showSkip = shouldShowSlotSkip(entry, seenSlots);
    return renderEntryRow(entry, data.generated_at, busy, showSkip, actions);
  });
  return el("div", { className: "upcoming-list" }, rows);
}

function shouldShowSlotSkip(entry, seenSlots) {
  if (!entry.can_skip_slot) return false;
  if (entry.source_type !== "file") return true;
  const key = entry.slot_window_start || entry.slot_id || "";
  if (seenSlots.has(key)) return false;
  seenSlots.add(key);
  return true;
}

function renderEntryRow(entry, genIso, busy, showSkip, actions) {
  const timeText = formatStartTime(entry.starts_at, genIso);
  const durInfo = formatDuration(entry);
  const cls = entry.is_current
    ? "upcoming-row upcoming-row-cur"
    : "upcoming-row";
  return el("div", { className: cls }, [
    el("div", { className: "upcoming-row-top" }, [
      el("span", { className: "upcoming-time", text: timeText }),
      el("div", {
        className: "upcoming-title",
        text: entry.title,
        title: entry.title,
      }),
    ]),
    el("div", { className: "upcoming-row-bottom" }, [
      buildBadgesRow(entry, durInfo),
      entry.is_current || !actions
        ? null
        : buildActionButtons(entry, busy, showSkip, actions),
    ]),
  ]);
}

function buildBadgesRow(entry, durInfo) {
  const [tKey, tCls] = SOURCE_BADGES[entry.source_type] || SOURCE_BADGES.file;
  const badges = [
    el("span", {
      className: "badge upcoming-dur-badge",
      text: durInfo.text,
      title: durInfo.title,
    }),
    el("span", { className: `badge ${tCls}`, text: t(tKey) }),
    el("span", { className: "muted", text: entry.source_name }),
  ];
  if (entry.is_manual) {
    badges.push(
      el("span", { className: "badge badge-manual", text: t("manual_badge") })
    );
  }
  if (entry.slot_name) {
    const txt = t("slot_prefix", { name: entry.slot_name });
    badges.push(el("span", { className: "badge", text: txt }));
  }
  if (entry.on_fallback) {
    badges.push(
      el("span", { className: "badge badge-warn", text: t("fallback_badge") })
    );
  }
  if (entry.truncated) {
    badges.push(el("span", {
      className: "badge badge-warn", text: "✂", title: t("upcoming_truncated"),
    }));
  }
  return el("div", { className: "upcoming-sub" }, badges);
}

function buildActionButtons(entry, busy, showSkip, actions) {
  const btns = [];
  if (entry.can_reorder && entry.deck_index !== null) {
    const idx = entry.deck_index;
    btns.push(
      iconBtn("⏫", "queue_play_next", busy || idx === 0, () =>
        actions.moveUpcoming(entry, 0)
      ),
      iconBtn("↑", "queue_move_up", busy || idx === 0, () =>
        actions.moveUpcoming(entry, idx - 1)
      ),
      iconBtn("↓", "queue_move_down", busy, () =>
        actions.moveUpcoming(entry, idx + 1)
      )
    );
  }
  const canRmManual = entry.is_manual && entry.manual_id;
  const canRmDeck = entry.can_remove && entry.deck_index !== null;
  if (canRmManual || canRmDeck) {
    const onRm = canRmManual
      ? () => actions.removeManualUpcoming(entry.manual_id)
      : () => actions.removeUpcoming(entry);
    btns.push(iconBtn("✕", "queue_remove", busy, onRm, "btn-icon btn-danger"));
  }
  if (showSkip) {
    btns.push(iconBtn("⏭", "queue_skip_slot", busy, () =>
      actions.skipUpcomingSlot(entry)
    ));
  }
  return el("div", { className: "upcoming-actions" }, btns);
}

function iconBtn(icon, key, disabled, onClick, cls = "btn-icon") {
  const label = t(key);
  return el("button", {
    className: cls,
    text: icon,
    title: label,
    "aria-label": label,
    disabled,
    onClick,
  });
}

function formatStartTime(iso, genIso) {
  if (!iso || iso.length < 16) return "--:--";
  const hhmm = iso.slice(11, 16);
  const datePart = iso.slice(0, 10);
  const genDate = genIso ? genIso.slice(0, 10) : datePart;
  if (datePart === genDate) return hhmm;
  const utcDay = new Date(`${datePart}T12:00:00Z`).getUTCDay();
  const wd = t("weekdays")[(utcDay + 6) % 7] || "";
  return wd ? `${wd} ${hhmm}` : hhmm;
}

function formatDuration(entry) {
  if (entry.ends_at === null || entry.duration_sec === null) {
    return { text: t("upcoming_live"), title: "" };
  }
  const total = Math.max(0, Math.round(entry.duration_sec));
  const mins = Math.floor(total / 60);
  const secs = String(total % 60).padStart(2, "0");
  const base = `${mins}:${secs}`;
  return entry.duration_estimated
    ? { text: `~${base}`, title: t("upcoming_estimated") }
    : { text: base, title: "" };
}
