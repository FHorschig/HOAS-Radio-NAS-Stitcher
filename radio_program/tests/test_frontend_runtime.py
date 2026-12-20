import functools
import json
import os
import subprocess

from tests.test_frontend_unsaved import STATIC

_NODE_COMBINED_SCRIPT = r"""
import { pathToFileURL } from "node:url";
const base = pathToFileURL(process.env.STATIC_DIR + "/").href;
const tick = () => new Promise((r) => setImmediate(r));

async function runR3H3() {
  const listeners = [];
  const loc = {
    _h: "#content",
    get hash() { return this._h; },
    set hash(v) {
      this._h = v;
      queueMicrotask(() => listeners.forEach((fn) => fn()));
    },
  };
  globalThis.window = {
    location: loc,
    confirm: () => true,
    addEventListener: (ev, fn) => {
      if (ev === "hashchange") listeners.push(fn);
    },
  };
  let getProgramCalls = 0;
  const jsonResp = (data) => ({ ok: true, json: async () => data });
  globalThis.fetch = async (url) => {
    if (url === "./api/programs") {
      return jsonResp({
        active_program_id: "p1",
        programs: [{ id: "p1", name: "Main", slots: [] }],
      });
    }
    if (url === "./api/sources") return jsonResp({ sources: [] });
    if (url === "./api/programs/p1") {
      getProgramCalls += 1;
      await tick();
      return jsonResp({
        id: "p1", name: "Main", source_ids: ["nas_default"], slots: [],
      });
    }
    throw new Error("Unexpected URL: " + url);
  };
  const { api } = await import(base + "api.js");
  const { createHashNav } = await import(base + "hash_nav.js");
  const { buildContentActions } = await import(base + "content_actions.js");
  const state = {
    view: "content", currentHash: "#content", activeProgramId: "p1",
    programs: [{ id: "p1", name: "Main" }], sources: [], modal: null,
    editorProgram: null, editorBaseline: "", settings: null,
  };
  const noop = () => {};
  const render = {
    all: noop, header: noop, main: noop, bottomNav: noop,
    modal: noop, cast: noop,
  };
  async function applyHashRoute(h) {
    state.currentHash = h;
    if (h.startsWith("#program/")) {
      const id = h.slice("#program/".length);
      state.view = "editor";
      state.editorProgram = await api.getProgram(id);
      state.editorBaseline = JSON.stringify(state.editorProgram);
    }
  }
  const nav = createHashNav({
    state, applyHashRoute, leaveAndClear: async () => true,
    closeModal: async () => true, isConfirmOpen: () => false,
  });
  const actions = buildContentActions({
    state, runAction: async (fn) => fn(), refreshCatalog: async () => {},
    render, navigateTo: (h) => nav.navigateTo(h),
  });
  await actions.quickAddContentSlot({
    id: "c1", name: "News",
    content_config: {
      radio_window: {
        start_minute: 480, end_minute: 495,
        repeat_hourly: true, repeat_until_minute: 1440, weekdays: [0, 1],
      },
    },
  });
  await tick();
  await tick();
  if (getProgramCalls !== 1) throw new Error("calls=" + getProgramCalls);
  if (!state.editorProgram || state.view !== "editor") {
    throw new Error("editorProgram not loaded");
  }
  if (
    state.modal?.kind !== "slot"
    || state.modal?.newSlot?.repeat_until_minute !== 1440
  ) {
    throw new Error("slot modal invalid");
  }
  return "ok";
}

async function runR3L2() {
  const { formatHHMM } = await import(base + "dom.js");
  const { validateSlotDraft } = await import(base + "slot_time.js");
  const { initContentDraft } = await import(base + "content_summary.js");
  const { validateRadioWindow } = await import(
    base + "content_modal_editors.js"
  );
  if (formatHHMM(1440) !== "24:00") throw new Error("formatHHMM failed");
  const draft = initContentDraft({
    id: "rc1", name: "Night", parent_source_id: "r1",
    content_config: {
      radio_window: {
        start_minute: 600, end_minute: 615,
        repeat_hourly: true, repeat_until_minute: 1440, weekdays: [0, 1],
      },
    },
  }, "r1");
  if (draft.repeatUntilText !== "24:00") {
    throw new Error("clamped=" + draft.repeatUntilText);
  }
  const winRes = validateRadioWindow(draft);
  if (!winRes.win || winRes.win.repeat_until_minute !== 1440) {
    throw new Error("validateRadioWindow failed");
  }
  const slotRes = validateSlotDraft({
    startText: "10:00", endText: "10:15", repeat_hourly: true,
    repeatUntilText: formatHHMM(1440), source_ids: ["nas_default"],
  });
  if (!slotRes.ok || slotRes.repeatUntil !== 1440) {
    throw new Error("validateSlotDraft failed");
  }
  return "ok";
}

async function runCastPrewarm() {
  const seen = [];
  globalThis.fetch = async (url) => {
    seen.push(url);
    return {
      ok: true,
      json: async () => ({ backend: "ha", stream_url: "", devices: [] }),
    };
  };
  const { buildPlaybackActions } = await import(
    base + "app_playback_actions.js"
  );
  const state = { castOpen: false, castData: null };
  const noop = () => {};
  const acts = buildPlaybackActions({
    state,
    previewAudio: {},
    runAction: async (fn) => fn(),
    refreshStatus: async () => {},
    render: { all: noop, header: noop, main: noop, cast: noop },
  });
  await acts.toggleCast();
  await acts.refreshCastQuiet();
  await acts.castStop("d1");
  await acts.toggleCast();
  const expected = [
    "./api/cast/devices?prewarm=true",
    "./api/cast/devices",
    "./api/cast/stop",
    "./api/cast/devices",
  ];
  if (JSON.stringify(seen) !== JSON.stringify(expected)) {
    throw new Error("seen=" + JSON.stringify(seen));
  }
  return "ok";
}

async function runSongsTreeModel() {
  const m = await import(base + "songs_tree_model.js");
  const songs = [
    { file_path: "rock/a.mp3", title: "A", vote: 1, like_count: 3, hotness: 3 },
    { file_path: "rock/b.mp3", title: "B", vote: -1, like_count: 0 },
    { file_path: "rock/live/c.mp3", title: "C", vote: 0, like_count: 0 },
    { file_path: "pop/d.mp3", title: "D", vote: 0, like_count: 0 },
  ];
  const root = m.buildSongDirTree(songs);
  if (root.stats.total !== 4 || root.stats.unrated !== 2) {
    throw new Error("root stats=" + JSON.stringify(root.stats));
  }
  const rock = root.dirs.get("rock");
  if (rock.stats.total !== 3 || rock.stats.unrated !== 1) {
    throw new Error("rock stats=" + JSON.stringify(rock.stats));
  }
  if (!m.isSongUnrated(songs[2]) || m.songRatingLevel(songs[0]) !== 3) {
    throw new Error("rating helpers failed");
  }
  const unr = m.filterSongTree(root, "", "unrated");
  const live = unr.dirs.get("rock").dirs.get("live");
  if (unr.dirs.size !== 2 || live.files.length !== 1) {
    throw new Error("unrated filter failed");
  }
  const sorted = m.sortSongFiles(songs, "rating_desc");
  const first = sorted[0].file_path;
  const last = sorted[3].file_path;
  if (first !== "rock/a.mp3" || last !== "rock/b.mp3") {
    throw new Error("sort failed");
  }
  return "ok";
}

async function runPwaAuthCheck() {
  const { api, ApiClientError } = await import(base + "api.js");
  const pwa = await import(base + "pwa.js");
  if (!pwa.isIngressPath("/api/hassio_ingress/tok123/")) {
    throw new Error("expected ingress path");
  }
  if (pwa.isIngressPath("/")) {
    throw new Error("unexpected ingress path");
  }
  let reloads = 0;
  let notices = 0;
  let dirty = true;
  pwa.resetAuthStateForTests();
  pwa.setAuthExpiredHandler(
    pwa.createAuthExpiredHandler({
      isDirty: () => dirty,
      onDirty: () => { notices += 1; },
      reload: () => { reloads += 1; },
    })
  );
  const cases = [
    { type: "opaqueredirect", status: 0, ok: false, headers: new Headers() },
    { type: "basic", status: 401, ok: false, headers: new Headers() },
    {
      type: "basic", status: 200, ok: true,
      headers: new Headers({ "content-type": "text/html; charset=utf-8" }),
    },
  ];
  for (const mock of cases) {
    globalThis.fetch = async () => mock;
    let err = null;
    try { await api.getStatus(); } catch (e) { err = e; }
    if (!(err instanceof ApiClientError) || err.code !== "auth_expired") {
      throw new Error("expected auth_expired error");
    }
  }
  if (notices !== 1 || reloads !== 0) {
    throw new Error(`dirty mismatch n=${notices} r=${reloads}`);
  }
  dirty = false;
  pwa.handleAuthExpired();
  pwa.handleAuthExpired();
  if (reloads !== 1) throw new Error("expected single reload=" + reloads);
  return "ok";
}

const wrap = async (fn) => {
  try {
    return await fn();
  } catch (err) {
    return String(err?.stack || err);
  }
};
const out = {
  r3_h3: await wrap(runR3H3),
  r3_l2: await wrap(runR3L2),
  cast_prewarm: await wrap(runCastPrewarm),
  songs_tree: await wrap(runSongsTreeModel),
  pwa_auth: await wrap(runPwaAuthCheck),
};
console.log(JSON.stringify(out));
"""


@functools.lru_cache(maxsize=1)
def _run_node_suite() -> dict[str, str]:
    """Execute combined offline ES-module checks once via Node 22."""
    env = {**os.environ, "STATIC_DIR": str(STATIC)}
    proc = subprocess.run(
        ["node", "--input-type=module", "-e", _NODE_COMBINED_SCRIPT],
        env=env,
        check=True,
        capture_output=True,
        text=True,
    )
    raw = json.loads(proc.stdout.strip())
    return {str(k): str(v) for k, v in raw.items()}


def test_quick_add_content_slot_awaits_editor_load() -> None:
    """quickAddContentSlot navigates from #content and opens slot modal."""
    assert _run_node_suite()["r3_h3"] == "ok"


def test_repeat_until_1440_round_trips_as_24_00() -> None:
    """Slot & radio-window editors preserve repeat_until_minute=1440 cleanly."""
    assert _run_node_suite()["r3_l2"] == "ok"


def test_cast_popover_open_triggers_prewarm_only_on_open() -> None:
    """Opening Cast popover sends ?prewarm=true; quiet poll/stop do not."""
    assert _run_node_suite()["cast_prewarm"] == "ok"


def test_songs_tree_model_stats_and_filtering() -> None:
    """songs_tree_model computes recursive stats, filters, and sorts."""
    assert _run_node_suite()["songs_tree"] == "ok"


def test_pwa_auth_expiry_and_ingress_guard() -> None:
    """API detects 401/opaqueredirect/HTML auth expiry and guards Ingress."""
    assert _run_node_suite()["pwa_auth"] == "ok"


def test_web_import_summary_includes_content_counts() -> None:
    """Both DE and EN import_summary templates format content counts."""
    de = (STATIC / "i18n_de.js").read_text(encoding="utf-8")
    en = (STATIC / "i18n_en.js").read_text(encoding="utf-8")
    for text in (de, en):
        assert "{cc}" in text and "{cd}" in text
        assert "import_summary:" in text
