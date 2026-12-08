from pathlib import Path
from zoneinfo import ZoneInfo

from app.core_bridge import rc
from app.sources_media import parse_m3u_text, parse_pls_text
from app.sources_rss import parse_itunes_duration, parse_rss_xml

BERLIN = ZoneInfo("Europe/Berlin")
HLS_URL = "https://example.com/live/master.m3u8"
SIX_SOURCES = 6
FIVE_ITEMS = 5
DURATION_90 = 90.0


def test_python_delegates_playlist_and_rss_to_rust() -> None:
    """Playlist and RSS parsers delegate to shared Rust radio_core."""
    pls = "[playlist]\nFile1=https://stream.example.com/live.mp3\n"
    assert parse_pls_text(pls) == "https://stream.example.com/live.mp3"
    assert parse_m3u_text("#EXTM3U\n#EXT-X-VERSION:3\nchunk.m3u8", HLS_URL) == (
        HLS_URL
    )
    assert parse_itunes_duration("01:30") == DURATION_90

    xml = (
        '<?xml version="1.0"?><rss version="2.0"><channel>'
        "<item><title>Ep A</title><guid>g-a</guid>"
        '<enclosure url="https://cdn.example.com/a.mp3" type="audio/mpeg"/>'
        "</item></channel></rss>"
    )
    episodes = parse_rss_xml(xml, BERLIN)
    assert len(episodes) == 1 and episodes[0].guid == "g-a"


def test_rust_radiocore_sqlite_and_projection(tmp_path: Path) -> None:
    """Rust RadioCore initializes shared SQLite schema and projects items."""
    core = rc.RadioCore.open(str(tmp_path / "shared.db"), 42)
    sources = core.list_sources()
    assert len(sources) == SIX_SOURCES
    progs = core.list_programs()
    assert progs.active_program_id == "standardprogramm"
    assert core.get_language() == "de"
    assert core.set_language("en") == "en"
    assert core.get_language() == "en"

    proj = core.project_upcoming_items(
        "2026-04-06T08:00:00+02:00",
        FIVE_ITEMS,
        {"nas_default": ["a.mp3", "b.mp3", "c.mp3"]},
        {},
        {"a.mp3": 180.0, "b.mp3": 190.0, "c.mp3": 200.0},
        None,
    )
    assert len(proj.items) == FIVE_ITEMS
    assert proj.items[0].can_reorder
