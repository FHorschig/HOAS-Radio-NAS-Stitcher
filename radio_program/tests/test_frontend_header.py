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
    ):
        assert f"export function {fn_name}" in icons_js
    assert "createElementNS" in icons_js
    assert "innerHTML" not in icons_js


def test_header_controls_and_translations() -> None:
    """Assert header.js and Web UI i18n wire icons and flag switch."""
    header_js = (STATIC / "header.js").read_text(encoding="utf-8")
    assert '"./icons.js"' in header_js
    assert 'role: "switch"' in header_js
    assert "pauseIcon()" in header_js and "playIcon()" in header_js
    assert "castIcon(casting)" in header_js and "flagIcon(lang)" in header_js
    assert "queueIcon()" in header_js and "settingsIcon()" in header_js
    assert "actions.goSettings()" in header_js
    assert 'text: t("upcoming_btn")' not in header_js
    assert 'closest?.("button")' in header_js
    assert 'text: "DE"' not in header_js and 'text: "EN"' not in header_js

    for lang_file in ("i18n_de.js", "i18n_en.js"):
        src = (STATIC / lang_file).read_text(encoding="utf-8")
        assert "pause_listen:" in src and "lang_toggle:" in src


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
