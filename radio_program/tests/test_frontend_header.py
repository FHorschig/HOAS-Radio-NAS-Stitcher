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
    assert "queueIcon()" in header_js
    assert 'text: t("upcoming_btn")' not in header_js
    assert 'closest?.("button")' in header_js
    assert 'text: "DE"' not in header_js and 'text: "EN"' not in header_js

    for lang_file in ("i18n_de.js", "i18n_en.js"):
        src = (STATIC / lang_file).read_text(encoding="utf-8")
        assert "pause_listen:" in src and "lang_toggle:" in src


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
