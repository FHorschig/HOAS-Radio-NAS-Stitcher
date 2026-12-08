from pathlib import Path
from zoneinfo import ZoneInfo

from app.core_bridge import rc
from app.db import Database
from app.db_history import PodcastPlayedRecord
from app.db_progress import PodcastProgressRecord
from app.proc_utils import build_http_input_cmd
from app.sources_media import parse_m3u_text, parse_pls_text
from app.sources_rss import parse_itunes_duration, parse_rss_xml

BERLIN = ZoneInfo("Europe/Berlin")
HLS_URL = "https://example.com/live/master.m3u8"
SIX_SOURCES = 6
FIVE_ITEMS = 5
DURATION_90 = 90.0
RESUME_POS = 125.5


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


def test_haos_podcast_progress_and_resume_cmd(tmp_path: Path) -> None:
    """HAOS DB persists podcast progress, clears on played, and builds -ss."""
    db = Database(tmp_path / "haos.db")
    rec = PodcastProgressRecord(
        "standardprogramm", "ard_0630", "ep-1", RESUME_POS, 600.0
    )
    db.history.upsert_podcast_progress(rec)
    assert (
        db.history.get_podcast_progress("standardprogramm", "ard_0630", "ep-1")
        == RESUME_POS
    )
    cmd = build_http_input_cmd("https://cdn.example.com/ep1.mp3", RESUME_POS)
    assert "-ss" in cmd and "125.50" in cmd

    played = PodcastPlayedRecord(
        "standardprogramm", "ard_0630", "ep-1", "Ep 1", None, None
    )
    db.history.record_podcast(played)
    assert (
        db.history.get_podcast_progress("standardprogramm", "ard_0630", "ep-1")
        == 0.0
    )
