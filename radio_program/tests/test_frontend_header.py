import re
from pathlib import Path

from tests.test_frontend_unsaved import EXPECTED_LANG_COUNT, STATIC, STRINGS_KT

ANDROID_RES = (
    Path(__file__).resolve().parent.parent.parent
    / "android"
    / "app"
    / "src"
    / "main"
    / "res"
    / "drawable"
)


def test_icons_module_exports() -> None:
    """Assert icons.js exports all icon builders safely without innerHTML."""
    icons_js = (STATIC / "icons.js").read_text(encoding="utf-8")
    for fn_name in (
        "playIcon",
        "pauseIcon",
        "castIcon",
        "flagIcon",
        "queueIcon",
        "settingsIcon",
        "importIcon",
        "exportIcon",
        "radioIcon",
        "contentIcon",
        "sourcesIcon",
    ):
        assert f"export function {fn_name}" in icons_js
    assert "createElementNS" in icons_js
    assert "innerHTML" not in icons_js


def test_header_controls_and_translations() -> None:
    """Assert header Cast/Lang controls and active-card Listen placement."""
    header_js = (STATIC / "header.js").read_text(encoding="utf-8")
    progs_js = (STATIC / "programs_view.js").read_text(encoding="utf-8")
    assert '"./icons.js"' in header_js
    assert 'role: "switch"' in header_js
    assert "pauseIcon()" not in header_js and "playIcon()" not in header_js
    assert "pauseIcon()" in progs_js and "playIcon()" in progs_js
    assert "actions.toggleListen" in progs_js
    assert "castIcon(casting)" in header_js and "flagIcon(lang)" in header_js
    assert "queueIcon()" in header_js
    assert "program-pill" not in header_js and "settingsIcon()" not in header_js
    assert 'text: t("upcoming_btn")' not in header_js
    assert 'closest?.("button")' in header_js
    for lang_file in ("i18n_de.js", "i18n_en.js"):
        src = (STATIC / lang_file).read_text(encoding="utf-8")
        assert "pause_listen:" in src and "lang_toggle:" in src


def test_header_vote_hotness_buttons() -> None:
    """Assert Web UI stacks likes, scales 👍, and toggles dislike cleanly."""
    header_js = (STATIC / "header.js").read_text(encoding="utf-8")
    assert "renderLikeBtn" in header_js and "renderDislikeBtn" in header_js
    assert "actions.vote(1)" in header_js and "--like-scale" in header_js
    assert "actions.vote(active ? 0 : -1)" in header_js
    for lang_file in ("i18n_de.js", "i18n_en.js"):
        assert "vote_up_hot:" in (STATIC / lang_file).read_text(
            encoding="utf-8"
        )


def test_bottom_nav_and_sources_route() -> None:
    """Assert index.html, bottom_nav.js, and app.js wire 5 bottom tabs."""
    html = (STATIC / "index.html").read_text(encoding="utf-8")
    nav_js = (STATIC / "bottom_nav.js").read_text(encoding="utf-8")
    app_js = (STATIC / "app.js").read_text(encoding="utf-8")
    assert 'id="app-bottom-nav"' in html
    for token in (
        "goPrograms",
        "goSongs",
        "goContent",
        "goSources",
        "goSettings",
        "radioIcon",
        "musicNoteIcon",
        "contentIcon",
        "sourcesIcon",
        "settingsIcon",
    ):
        assert token in nav_js
    assert "./bottom_nav.js" in app_js
    assert "./sources_view.js" in app_js and "#sources" in app_js
    assert "./songs_view.js" in app_js and "#songs" in app_js


def test_settings_screen_wiring_and_translations() -> None:
    """Assert Settings screen UI, routing, and i18n keys exist on Web+App."""
    app_js = (STATIC / "app.js").read_text(encoding="utf-8")
    assert (STATIC / "settings_view.js").is_file()
    assert "./settings_view.js" in app_js and "#settings" in app_js
    for key in (
        "settings_heading",
        "fading_section",
        "fade_global_label",
        "fade_same_source_label",
        "fade_podcast_notice",
        "export_sources",
        "sources_tab",
        "settings_load_error",
    ):
        assert f"{key}:" in (STATIC / "i18n_de.js").read_text(encoding="utf-8")
        assert f"{key}:" in (STATIC / "i18n_en.js").read_text(encoding="utf-8")
    strings_kt = STRINGS_KT.read_text(encoding="utf-8")
    for field in (
        "settingsHeading",
        "fadingSection",
        "fadeGlobalLabel",
        "fadeSameSourceLabel",
        "fadePodcastNotice",
        "exportSources",
        "backLabel",
    ):
        assert strings_kt.count(f"{field} =") == EXPECTED_LANG_COUNT


def test_android_flag_toggle_assets_and_strings() -> None:
    """Assert Android flags, switchLanguage, and icon-only upcoming UI."""
    assert (ANDROID_RES / "ic_flag_de.xml").is_file()
    assert (ANDROID_RES / "ic_flag_en.xml").is_file()
    strings_kt = STRINGS_KT.read_text(encoding="utf-8")
    assert "val switchLanguage: String," in strings_kt
    assert strings_kt.count("switchLanguage =") == EXPECTED_LANG_COUNT

    radio_app = (STRINGS_KT.parent.parent / "ui" / "RadioApp.kt").read_text(
        encoding="utf-8"
    )
    assert "onOpenUpcoming = openUpcoming" in radio_app
    assert 'Text(" ${strings.upcomingBtn}")' not in radio_app
    assert "NowPlayingIconButton(" in radio_app


def test_web_scoped_exports_and_settings_feedback() -> None:
    """Assert L9 scoped export UI and N4 blur/error handling on Web."""
    prog_js = (STATIC / "programs_view.js").read_text(encoding="utf-8")
    src_view = (STATIC / "sources_view.js").read_text(encoding="utf-8")
    cfg_js = (STATIC / "settings_view.js").read_text(encoding="utf-8")

    assert "importIcon()" in prog_js
    assert "api.exportConfigUrl()" not in prog_js
    assert "api.exportConfigUrl(prog.id)" in prog_js
    assert "api.exportSourcesUrl()" in src_view and "exportIcon()" in src_view
    assert 't("export_sources")' in src_view
    assert '"blur"' in cfg_js
    assert "settingsError" in cfg_js and "settings_load_error" in cfg_js


def test_android_nav_tabs_and_scoped_exports() -> None:
    """Assert L7/L8/L9 Android navigation tabs and scoped export controls."""
    ui_dir = STRINGS_KT.parent.parent / "ui"
    radio_app = (ui_dir / "RadioApp.kt").read_text(encoding="utf-8")
    prog_kt = (ui_dir / "ProgramsScreen.kt").read_text(encoding="utf-8")
    src_kt = (ui_dir / "SourcesScreen.kt").read_text(encoding="utf-8")

    nav_section = radio_app.split("NavigationBar(", 1)[1].split(
        ") { padding ->", 1
    )[0]
    assert "EditNote" not in radio_app
    assert "tabEditor" not in radio_app
    assert "strings.tabSettings" in nav_section
    assert "TextOverflow.Ellipsis" in nav_section
    assert "Icons.Default.Settings" not in radio_app.split("bottomBar =", 1)[0]
    assert "onExportAll" not in prog_kt
    assert "strings.exportJson" not in prog_kt
    assert "onExportSources" in src_kt and "strings.exportSources" in src_kt


def test_android_vote_visuals_and_strings() -> None:
    """Assert Android VoteVisuals dynamic scale and DE/EN vote strings."""
    root = STRINGS_KT.parent.parent
    vote_kt = (root / "playback" / "VoteVisuals.kt").read_text(encoding="utf-8")
    radio_app = (root / "ui" / "RadioApp.kt").read_text(encoding="utf-8")
    strings_kt = STRINGS_KT.read_text(encoding="utf-8")

    assert "thumbUpScale(" in vote_kt and "nextLikeVote(" in vote_kt
    assert "nextDislikeVote(" in vote_kt
    assert "VoteVisuals.thumbUpScale(" in radio_app
    assert "VoteVisuals.nextLikeVote()" in radio_app
    assert "VoteVisuals.nextDislikeVote(" in radio_app
    assert "strings.voteUp" in radio_app and "strings.voteDown" in radio_app
    assert "val voteUp: String," in strings_kt
    assert strings_kt.count("voteUp =") == EXPECTED_LANG_COUNT
    assert strings_kt.count("voteDown =") == EXPECTED_LANG_COUNT


def test_web_podcast_cache_modal_and_i18n_parity() -> None:
    """Assert Web UI precache, clear-cache modal preselect, and i18n keys."""
    de_cache = (STATIC / "i18n_de_cache.js").read_text(encoding="utf-8")
    en_cache = (STATIC / "i18n_en_cache.js").read_text(encoding="utf-8")
    modal_js = (STATIC / "clear_cache_modal.js").read_text(encoding="utf-8")
    card_js = (STATIC / "podcast_cache_card.js").read_text(encoding="utf-8")
    pod_js = (STATIC / "podcast_content_editor.js").read_text(encoding="utf-8")

    assert "precache_episodes_label:" in de_cache
    assert "precache_episodes_label:" in en_cache
    assert "auto_delete_label:" in de_cache and "auto_delete_label:" in en_cache
    assert "precache_started:" in de_cache and "precache_started:" in en_cache
    assert "new Set(episodes.map(episodeKey))" in modal_js
    assert "toggleAutoDeletePlayed" in card_js
    assert "openClearCacheModal" in card_js
    assert "draft.precache_episodes" in pod_js


def test_web_podcast_cache_bugfixes_and_debouncing() -> None:
    """Assert formatMb import, modal clear/in-place Select All, debouncing."""
    settings_js = (STATIC / "settings_view.js").read_text(encoding="utf-8")
    modal_js = (STATIC / "clear_cache_modal.js").read_text(encoding="utf-8")
    app_js = (STATIC / "app.js").read_text(encoding="utf-8")
    state_js = (STATIC / "app_state.js").read_text(encoding="utf-8")
    actions_js = (STATIC / "content_actions.js").read_text(encoding="utf-8")

    assert 'import { formatMb } from "./clear_cache_modal.js"' in settings_js
    assert "clearEl(root)" in modal_js
    assert "selected.add(episodeKey(ep))" in modal_js
    assert "modal.selected = new Set" not in modal_js.split("onClick:", 1)[1]
    modal_fn = app_js.split("modal: () =>", 1)[1].split("handlers =", 1)[1]
    assert (
        "clearEl(modalRoot)"
        in app_js.split("modal: () =>", 1)[1].split("handlers[", 1)[0]
    )
    assert "renderClearCacheModal" in modal_fn
    assert "roundHotness" in state_js and "current_like_count" in state_js
    assert 't("precache_started")' in actions_js


def test_android_podcast_cache_and_activity_parity() -> None:
    """Assert Android ClearPodcastCacheActivity, settings toggle, and DE/EN."""
    root = STRINGS_KT.parent.parent
    manifest = (
        root.parent.parent.parent.parent / "AndroidManifest.xml"
    ).read_text(encoding="utf-8")
    act_kt = (root / "ui" / "ClearPodcastCacheActivity.kt").read_text(
        encoding="utf-8"
    )
    settings_kt = (root / "ui" / "SettingsScreen.kt").read_text(
        encoding="utf-8"
    )
    strings_kt = STRINGS_KT.read_text(encoding="utf-8")

    assert "ui.ClearPodcastCacheActivity" in manifest
    assert "rememberSaveable" in act_kt
    assert "reconcileClearCacheSelection" in act_kt
    assert "runCatching" in act_kt
    assert "onToggleAutoDelete" in settings_kt
    assert "onOpenClearCache" in settings_kt
    assert strings_kt.count("precacheEpisodesLabel =") == EXPECTED_LANG_COUNT
    assert strings_kt.count("autoDeletePlayedLabel =") == EXPECTED_LANG_COUNT
    assert strings_kt.count("clearCacheBtn =") == EXPECTED_LANG_COUNT


def test_web_slot_list_time_picker_and_hourly_until_ui() -> None:
    """Assert Web sorted slot list, time pickers, 24:00 toggle, and i18n."""
    for removed in ("timeline.js", "timeline_layout.js", "timeline_drag.js"):
        assert not (STATIC / removed).exists()
    slot_list_js = (STATIC / "slot_list.js").read_text(encoding="utf-8")
    slot_time_js = (STATIC / "slot_time.js").read_text(encoding="utf-8")
    css = (STATIC / "styles.css").read_text(encoding="utf-8")
    assert (
        "sortSlotsWithIndex" in slot_list_js and 'type: "time"' in slot_time_js
    )
    assert '"24:00"' in slot_time_js and ".timeline-canvas" not in css
    assert ".slot-list-panel" in css and "body.is-dragging" in css
    de_js = (STATIC / "i18n_de.js").read_text(encoding="utf-8")
    en_js = (STATIC / "i18n_en.js").read_text(encoding="utf-8")
    for key in (
        "no_slots_hint:",
        "slot_until_invalid:",
        "clear_time:",
        "end_of_day_title:",
    ):
        assert key in de_js and key in en_js
    assert "stop_listen:" not in de_js and "stop_listen:" not in en_js


def test_android_slot_list_time_picker_parity() -> None:
    """Assert Android TimePickerField, 24:00 option, and sorted slots."""
    ui_dir = STRINGS_KT.parent.parent / "ui"
    picker_kt = (ui_dir / "TimePickerField.kt").read_text(encoding="utf-8")
    ed_kt = (ui_dir / "ProgramEditorScreen.kt").read_text(encoding="utf-8")
    strings_kt = STRINGS_KT.read_text(encoding="utf-8")
    assert "allowMidnightEnd" in picker_kt and "Locale.ROOT" in picker_kt
    assert "sortSlotInputsByStart" in ed_kt and "repeatUntilMinute" in ed_kt
    assert strings_kt.count("slotUntilInvalid =") == EXPECTED_LANG_COUNT
    assert strings_kt.count("endOfDay24 =") == EXPECTED_LANG_COUNT


def test_web_collapsible_picker_and_tree_scroll() -> None:
    """Assert Web collapsible picker, empty slot draft, and tree scroll/icon."""
    icons_act = (STATIC / "icons_actions.js").read_text(encoding="utf-8")
    for fn in (
        "unfoldMoreIcon",
        "unfoldLessIcon",
        "skipNextIcon",
        "fastForwardIcon",
        "addIcon",
        "editIcon",
        "deleteIcon",
        "checkCircleIcon",
    ):
        assert f"export function {fn}" in icons_act
    ed_js = (STATIC / "editor_view.js").read_text(encoding="utf-8")
    slot_src = (STATIC / "slot_sources.js").read_text(encoding="utf-8")
    act_js = (STATIC / "app_actions.js").read_text(encoding="utf-8")
    tree_js = (STATIC / "music_tree.js").read_text(encoding="utf-8")
    pod_js = (STATIC / "podcast_content_editor.js").read_text(encoding="utf-8")
    assert "innerHTML" not in icons_act and "openSourceForm" not in ed_js
    assert (
        "openSourceForm" not in slot_src and "collapsiblePicker: true" in ed_js
    )
    assert "initialPickerOpen: !draft.source_ids.length" in slot_src
    assert "initialPickerOpen: false" in ed_js and "source_ids: []" in act_js
    assert "replaceChildren" in tree_js and "prevScroll" in tree_js
    assert "replaceChildren" in pod_js and "prevScroll" in pod_js
    assert (
        "hasAnyExpandedDir" in tree_js
        and "unfoldMoreIcon" in tree_js
        and 'text: t("expand_all")' not in tree_js
    )


def test_web_queue_layout_and_header_icons() -> None:
    """Assert Web 2-row timestamp queue without #N and icon action bars."""
    up_js = (STATIC / "upcoming_modal.js").read_text(encoding="utf-8")
    hdr_js = (STATIC / "header.js").read_text(encoding="utf-8")
    progs_js = (STATIC / "programs_view.js").read_text(encoding="utf-8")
    assert "upcoming-idx" not in up_js
    assert "upcoming-row-top" in up_js and "upcoming-row-bottom" in up_js
    assert "skipNextIcon()" in hdr_js and "fastForwardIcon()" in hdr_js
    assert "checkCircleIcon()" in progs_js and "text: label" not in progs_js


def test_android_collapsible_picker_queue_tree_and_icons() -> None:
    """Assert Android collapsible picker, empty slot draft, and icons."""
    ui_dir = STRINGS_KT.parent.parent / "ui"
    ed_kt = (ui_dir / "ProgramEditorScreen.kt").read_text(encoding="utf-8")
    tree_kt = (ui_dir / "MusicPlaylistTree.kt").read_text(encoding="utf-8")
    up_kt = (ui_dir / "UpcomingSheet.kt").read_text(encoding="utf-8")
    strings_kt = STRINGS_KT.read_text(encoding="utf-8")
    assert "buildEmptySlotDraft(" in ed_kt
    assert "sources.firstOrNull()?.id" not in ed_kt
    assert "initialPickerExpanded = false" in ed_kt
    assert "initialPickerExpanded = initial.sourceIds.isEmpty()" in ed_kt
    assert "UnfoldMore" in tree_kt and "UnfoldLess" in tree_kt
    assert "TextButton" not in tree_kt
    assert "#${entry.index}" not in up_kt and "FilledTonalIconButton" in up_kt
    assert up_kt.index("BadgedBox(") < up_kt.index(
        "IconButton(onClick = onRestoreSkipped)"
    )
    assert strings_kt.count("close =") == EXPECTED_LANG_COUNT


def test_web_dismissals_and_upcoming_close_top_right() -> None:
    """Assert Cast/Next-30 outside-tap dismissals and top-right X layout."""
    dism_js = (STATIC / "dismissals.js").read_text(encoding="utf-8")
    hdr_js = (STATIC / "header.js").read_text(encoding="utf-8")
    cast_js = (STATIC / "cast_popover.js").read_text(encoding="utf-8")
    up_js = (STATIC / "upcoming_modal.js").read_text(encoding="utf-8")
    css = (STATIC / "styles.css").read_text(encoding="utf-8")
    assert "actions.closeCast()" in dism_js
    assert 'state.modal?.kind === "upcoming"' in dism_js
    assert '"data-cast-toggle": "1"' in hdr_js
    assert "onClick: actions.closeCast" in cast_js
    assert "upcoming-head" in up_js and "upcoming-controls" in up_js
    assert up_js.index("closeIcon()") < up_js.index("shuffleIcon()")
    assert ".upcoming-head" in css and "flex-wrap: nowrap" in css


def test_web_queue_now_buttons_and_modal() -> None:
    """Assert Queue Now triggers on program list & Next 30 and modal rules."""
    progs_js = (STATIC / "programs_view.js").read_text(encoding="utf-8")
    up_js = (STATIC / "upcoming_modal.js").read_text(encoding="utf-8")
    qn_js = (STATIC / "queue_now_modal.js").read_text(encoding="utf-8")
    dism_js = (STATIC / "dismissals.js").read_text(encoding="utf-8")
    assert "openQueueNow(false)" in progs_js
    assert "openQueueNow(true)" in up_js
    assert "removeManualUpcoming(" in up_js and "badge-manual" in up_js
    assert "innerHTML" not in qn_js and "addManualUpcoming" in qn_js
    assert 'kind === "queue_now"' in dism_js


def test_android_queue_now_buttons_and_strings() -> None:
    """Assert Android Queue Now buttons, sheet, catalog, and DE/EN strings."""
    root = STRINGS_KT.parent.parent
    progs_kt = (root / "ui" / "ProgramsScreen.kt").read_text(encoding="utf-8")
    up_kt = (root / "ui" / "UpcomingSheet.kt").read_text(encoding="utf-8")
    app_kt = (root / "ui" / "RadioApp.kt").read_text(encoding="utf-8")
    sheet_kt = (root / "ui" / "QueueNowSheet.kt").read_text(encoding="utf-8")
    strings_kt = STRINGS_KT.read_text(encoding="utf-8")
    assert "onOpenQueueNow" in progs_kt and "onOpenQueueNow" in up_kt
    assert "QueueNowSheet(" in app_kt and "removeManualItem(" in app_kt
    assert "MAX_MANUAL_QUEUE" in sheet_kt and "entry.isManual" in up_kt
    for key in ("queueNow =", "queueNowFull =", "manualBadge ="):
        assert strings_kt.count(key) == EXPECTED_LANG_COUNT


def test_songs_browser_web_and_android_parity() -> None:
    """Assert Songs tab, 5-column nav, i18n parity, and Android wiring."""
    de_songs = (STATIC / "i18n_de_songs.js").read_text(encoding="utf-8")
    en_songs = (STATIC / "i18n_en_songs.js").read_text(encoding="utf-8")
    de_keys = set(re.findall(r"^\s+([a-z0-9_]+):", de_songs, re.MULTILINE))
    en_keys = set(re.findall(r"^\s+([a-z0-9_]+):", en_songs, re.MULTILINE))
    assert de_keys and de_keys == en_keys
    assert "songs_scope_unrated" in de_keys and "songs_scope_all" in de_keys
    assert "settings_tab:" in (STATIC / "i18n_de.js").read_text("utf-8") and (
        "settings_tab:" in (STATIC / "i18n_en.js").read_text("utf-8")
    )
    assert "repeat(5, minmax(0, 1fr))" in (STATIC / "styles.css").read_text(
        encoding="utf-8"
    )
    root = STRINGS_KT.parent.parent
    app_kt = (root / "ui" / "RadioApp.kt").read_text(encoding="utf-8")
    strings_kt = STRINGS_KT.read_text(encoding="utf-8")
    assert (root / "ui" / "SongsScreen.kt").is_file() and (
        root / "ui" / "SongBrowserModel.kt"
    ).is_file()
    assert (
        "Icons.Default.MusicNote" in app_kt
        and "SongsScreen(" in app_kt
        and "SongPreviewPlayer(" in app_kt
        and "strings.tabSongs" in app_kt
    )
    assert (
        strings_kt.count("tabSongs =") == EXPECTED_LANG_COUNT
        and strings_kt.count("tabSettings =") == EXPECTED_LANG_COUNT
        and strings_kt.count("songsRateFolder =") == EXPECTED_LANG_COUNT
    )
