import re
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
STATIC = ROOT / "app" / "static"
STRINGS_KT = (
    ROOT.parent
    / "android"
    / "app"
    / "src"
    / "main"
    / "java"
    / "com"
    / "fhorschig"
    / "radioprogram"
    / "i18n"
    / "Strings.kt"
)
UNSAVED_KEYS = (
    "unsaved_badge",
    "unsaved_title",
    "unsaved_prompt",
    "unsaved_stay",
    "unsaved_discard",
    "unsaved_save_leave",
)
ANDROID_FIELDS = (
    "unsavedBadge",
    "unsavedTitle",
    "unsavedPrompt",
    "unsavedStay",
    "unsavedDiscard",
    "unsavedSaveLeave",
)
EXPECTED_LANG_COUNT = 2
IMPORT_RE = re.compile(r'import\s+\{([^}]+)\}\s+from\s+"(\.[^"]+)";')
EXPORT_RE = re.compile(
    r"export\s+(?:async\s+)?(?:function|const|class)\s+([A-Za-z_]\w*)"
)


def _exported_names(path: Path) -> set[str]:
    """Return exported top-level symbol names from one JS module."""
    text = path.read_text(encoding="utf-8")
    return set(EXPORT_RE.findall(text))


def _check_file_imports(path: Path, failures: list[str]) -> None:
    """Validate all relative named ES imports in a single JS file."""
    text = path.read_text(encoding="utf-8")
    for raw_names, rel in IMPORT_RE.findall(text):
        target = STATIC / rel
        if not target.is_file():
            failures.append(f"{path.name}: missing {rel}")
            continue
        exported = _exported_names(target)
        for item in raw_names.split(","):
            sym = item.strip().split(" as ")[0].strip()
            if sym and sym not in exported:
                failures.append(f"{path.name}: {sym} not exported by {rel}")


def test_es_module_imports_resolve() -> None:
    """Assert every static JS ES import resolves to an exported symbol."""
    failures: list[str] = []
    for js_file in sorted(STATIC.glob("*.js")):
        _check_file_imports(js_file, failures)
    assert not failures, "\n".join(failures)


def test_unsaved_translations_and_confirm_root() -> None:
    """Assert Web UI and Android i18n keys and confirm root are defined."""
    html = (STATIC / "index.html").read_text(encoding="utf-8")
    de_js = (STATIC / "i18n_de.js").read_text(encoding="utf-8")
    en_js = (STATIC / "i18n_en.js").read_text(encoding="utf-8")
    strings_kt = STRINGS_KT.read_text(encoding="utf-8")

    assert 'id="confirm-root"' in html
    for key in UNSAVED_KEYS:
        assert f"{key}:" in de_js, f"Missing {key} in i18n_de.js"
        assert f"{key}:" in en_js, f"Missing {key} in i18n_en.js"
    for field in ANDROID_FIELDS:
        assert strings_kt.count(f"{field} =") == EXPECTED_LANG_COUNT, (
            f"Expected DE and EN entries for {field}"
        )


def test_unsaved_guards_wired_across_views() -> None:
    """Assert all saveable Web UI views and lifecycle events wire guards."""
    app_js = (STATIC / "app.js").read_text(encoding="utf-8")
    assert '"beforeunload"' in app_js
    assert '"hashchange"' in app_js
    assert "guardPageLeave" in app_js
    assert "programSnapshot" in app_js

    modules = (
        "app_actions.js",
        "upcoming_actions.js",
        "editor_view.js",
        "slot_modal.js",
        "source_modal.js",
        "programs_view.js",
    )
    for name in modules:
        src = (STATIC / name).read_text(encoding="utf-8")
        assert '"./unsaved.js"' in src, f"{name} missing ./unsaved.js import"


SLOT_FILL_KEYS = (
    "slot_soft_end",
    "slot_soft_end_badge",
    "slot_podcast_after",
    "fill_next_source",
    "fill_play_another",
    "fill_end_early",
)


def test_slot_fill_i18n_and_unsaved_snapshot() -> None:
    """Verify DE/EN slot fill keys, no legacy key, and unsaved snapshot."""
    de_cache = (STATIC / "i18n_de_cache.js").read_text(encoding="utf-8")
    en_cache = (STATIC / "i18n_en_cache.js").read_text(encoding="utf-8")
    de_js = (STATIC / "i18n_de.js").read_text(encoding="utf-8")
    en_js = (STATIC / "i18n_en.js").read_text(encoding="utf-8")
    unsaved_js = (STATIC / "unsaved.js").read_text(encoding="utf-8")
    assert "slot_end_on_ep" not in de_js and "slot_end_on_ep" not in en_js
    for key in SLOT_FILL_KEYS:
        assert f"{key}:" in de_cache, f"Missing {key} in DE"
        assert f"{key}:" in en_cache, f"Missing {key} in EN"
    assert "soft_end:" in unsaved_js
    assert "source_fill_modes:" in unsaved_js
    assert "end_on_episode_conclude" not in unsaved_js
