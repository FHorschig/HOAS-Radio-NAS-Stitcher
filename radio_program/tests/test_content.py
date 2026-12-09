import sqlite3
from pathlib import Path

import httpx
import pytest

from app.content_helpers import ContentConfig, RadioTimeWindow
from app.core_bridge import is_radio_content_playable, rc_filter_music_files
from app.db import Database
from app.engine_resolve import PlaybackPlanner
from app.engine_state import ActivePlayback, PlaybackTrackers
from app.engine_transitions import needs_schedule_switch
from app.errors import ApiError
from app.main import create_ingress_app
from app.models import ProgramUpdate, SourcePayload
from app.sources import SourceResolver
from app.sources_media import ProbeResult
from tests.helpers import (
    BERLIN_TZ,
    HTTP_BAD_REQUEST,
    HTTP_CREATED,
    HTTP_OK,
    berlin_dt,
)
from tests.test_routes import _build_test_services

RSS_TWO_EPS = """<?xml version="1.0" encoding="UTF-8"?>
<rss version="2.0" xmlns:itunes="http://www.itunes.com/dtds/podcast-1.0.dtd">
  <channel>
    <item>
      <guid>ep-old</guid>
      <title>Archive Ep</title>
      <pubDate>Thu, 01 Jan 2026 06:00:00</pubDate>
      <itunes:duration>10:00</itunes:duration>
      <enclosure url="https://cdn.example.com/old.mp3" type="audio/mpeg" />
    </item>
    <item>
      <guid>ep-today</guid>
      <title>Today Ep</title>
      <pubDate>Mon, 06 Apr 2026 06:30:00</pubDate>
      <itunes:duration>08:00</itunes:duration>
      <enclosure url="https://cdn.example.com/today.mp3" type="audio/mpeg" />
    </item>
  </channel>
</rss>"""

EXPECTED_EPISODES = 2


def _nachrichten_cfg() -> ContentConfig:
    """Return Bayern 3 Nachrichten hourly window (07:00-07:10 until 19:00)."""
    return ContentConfig(
        radio_window=RadioTimeWindow(
            start_minute=7 * 60,
            end_minute=7 * 60 + 10,
            repeat_hourly=True,
            repeat_until_minute=19 * 60,
            weekdays=[0, 1, 2, 3, 4],
        )
    )


def _create_legacy_sources_db(db_file: Path) -> None:
    """Create a pre-Content SQLite DB lacking parent/content columns."""
    with sqlite3.connect(db_file) as conn:
        conn.execute(
            "CREATE TABLE sources (id TEXT PRIMARY KEY, name TEXT NOT NULL, "
            "type TEXT NOT NULL, url TEXT, path TEXT, "
            "podcast_order TEXT NOT NULL DEFAULT 'newest_first', "
            "podcast_age_filter TEXT NOT NULL DEFAULT 'all', "
            "created_at TEXT NOT NULL, updated_at TEXT NOT NULL)"
        )


def test_legacy_db_migration_and_parent_inheritance(tmp_path: Path) -> None:
    """Opening legacy DB adds content columns, inherits URL, blocks delete."""
    db_file = tmp_path / "legacy.db"
    _create_legacy_sources_db(db_file)
    db = Database(db_file)
    parent = db.create_source(
        SourcePayload(name="BR3", type="radio", url="https://br.de/v1.mp3")
    )
    child = db.create_source(
        SourcePayload(
            name="BR3 News",
            parent_source_id=parent.id,
            content_config=_nachrichten_cfg(),
        )
    )
    assert child.url == "https://br.de/v1.mp3"
    db.update_source(
        parent.id,
        SourcePayload(name="BR3", type="radio", url="https://br.de/v2.mp3"),
    )
    refreshed = db.get_source(child.id)
    assert refreshed is not None and refreshed.url == "https://br.de/v2.mp3"
    with pytest.raises(ApiError) as err:
        db.delete_source(parent.id)
    assert err.value.code == "source_in_use"


async def test_radio_content_window_resolution_and_live_switch(
    tmp_path: Path,
) -> None:
    """Timed Radio Content yields outside window and triggers live switch."""
    db = Database(tmp_path / "radio.db")
    news = db.create_source(
        SourcePayload(
            name="BR3 Nachrichten",
            parent_source_id="br3_live",
            content_config=_nachrichten_cfg(),
        )
    )
    prog = db.update_program(
        "standardprogramm",
        ProgramUpdate(
            name="Standardprogramm",
            source_ids=[news.id, "antenne_bayern"],
            slots=[],
        ),
    )
    assert is_radio_content_playable(
        news, berlin_dt(2026, 4, 6, 19, 5)
    ) and not is_radio_content_playable(news, berlin_dt(2026, 4, 6, 20, 5))
    async with httpx.AsyncClient(
        transport=httpx.MockTransport(lambda _r: httpx.Response(200))
    ) as client:
        planner = PlaybackPlanner(
            db, SourceResolver(tmp_path, BERLIN_TZ, client)
        )
        before = await planner.resolve_next(
            prog, berlin_dt(2026, 4, 6, 6, 55), set(), set()
        )
        assert (
            before.plan is not None
            and before.plan.source.id == "antenne_bayern"
            and before.status_note_code == "outside_window"
        )
        src_map = {s.id: s for s in db.list_sources()}
        active = ActivePlayback(
            prog.id,
            before.plan,
            object(),
            0.0,
            PlaybackTrackers(),  # type: ignore[arg-type]
        )
        assert not needs_schedule_switch(
            active, prog, berlin_dt(2026, 4, 6, 6, 59), set(), (src_map, set())
        )
        assert needs_schedule_switch(
            active, prog, berlin_dt(2026, 4, 6, 7, 0), set(), (src_map, set())
        )


def _seed_music_tree(root: Path) -> None:
    """Create nested Jazz and Rock sample audio files under root."""
    (root / "Jazz").mkdir()
    (root / "Rock").mkdir()
    (root / "Jazz" / "keep.opus").write_bytes(b"1")
    (root / "Jazz" / "skip.mp3").write_bytes(b"2")
    (root / "Rock" / "hit.mp3").write_bytes(b"3")


async def test_music_and_podcast_content_filtering(tmp_path: Path) -> None:
    """Music Content filters dirs/files/exclusions; Podcast supports modes."""
    _seed_music_tree(tmp_path)
    db = Database(tmp_path / "media.db")
    playlist = db.create_source(
        SourcePayload(
            name="Jazz Mix",
            parent_source_id="nas_default",
            content_config=ContentConfig(
                selected_dirs=["Jazz"],
                selected_files=["Rock/hit.mp3"],
                excluded_files=["Jazz/skip.mp3"],
            ),
        )
    )
    pod_manual = db.create_source(
        SourcePayload(
            name="Manual Eps",
            parent_source_id="ard_0630",
            podcast_age_filter="today",
            content_config=ContentConfig(
                podcast_mode="episodes", episode_guids=["ep-old"]
            ),
        )
    )
    async with httpx.AsyncClient(
        transport=httpx.MockTransport(
            lambda _r: httpx.Response(200, text=RSS_TWO_EPS)
        )
    ) as client:
        res = SourceResolver(
            tmp_path,
            BERLIN_TZ,
            client,
            probe_fn=lambda *_a: _probe_ok(),  # type: ignore[arg-type]
        )
        files = await res.list_source_files(playlist)
        assert files == ["Jazz/keep.opus", "Rock/hit.mp3"]
        assert rc_filter_music_files(files, playlist.content_config) == files
        eps = await res.get_eligible_episodes(
            pod_manual, set(), berlin_dt(2026, 4, 6, 8, 0)
        )
        assert [e.guid for e in eps] == ["ep-old"]


async def _probe_ok() -> ProbeResult:
    """Async stub returning valid ProbeResult."""
    return ProbeResult(ok=True, duration_sec=120.0)


async def test_content_routes_and_config_export_import(tmp_path: Path) -> None:
    """Content REST CRUD, source files/episodes, and v2 JSON round-trip."""
    async with httpx.AsyncClient(
        transport=httpx.MockTransport(
            lambda _r: httpx.Response(200, text=RSS_TWO_EPS)
        )
    ) as rss_client:
        svc, _ = _build_test_services(tmp_path, rss_client, [])
        (tmp_path / "media" / "Pop").mkdir(parents=True, exist_ok=True)
        (tmp_path / "media" / "Pop" / "a.opus").write_bytes(b"1")
        app = create_ingress_app(svc)
        transport = httpx.ASGITransport(app=app)
        async with httpx.AsyncClient(
            transport=transport, base_url="http://test"
        ) as client:
            await _assert_content_crud(client)
            await _assert_browse_and_io(client)


async def _assert_content_crud(client: httpx.AsyncClient) -> None:
    """Verify /api/contents validation, creation, listing, and root filter."""
    bad = await client.post(
        "/api/contents",
        json={"name": "No Parent", "url": "https://x.test/live.mp3"},
    )
    assert bad.status_code == HTTP_BAD_REQUEST
    created = await client.post(
        "/api/contents",
        json={
            "name": "BR3 News",
            "parent_source_id": "br3_live",
            "content_config": _nachrichten_cfg().model_dump(),
        },
    )
    assert created.status_code == HTTP_CREATED
    cid = created.json()["id"]
    listed = await client.get("/api/contents")
    assert listed.status_code == HTTP_OK
    assert [c["id"] for c in listed.json()["contents"]] == [cid]
    roots = await client.get("/api/sources?only=sources")
    assert all(s["parent_source_id"] is None for s in roots.json()["sources"])


async def _assert_browse_and_io(client: httpx.AsyncClient) -> None:
    """Verify /files, /episodes, and v2 /api/config export/import dedup."""
    files = await client.get("/api/sources/nas_default/files?bypass_cache=true")
    assert "Pop/a.opus" in files.json()["files"]
    eps = await client.get("/api/sources/ard_0630/episodes")
    assert len(eps.json()["episodes"]) == EXPECTED_EPISODES
    exported = await client.get("/api/config/export")
    assert exported.status_code == HTTP_OK
    assert "BR3 News" in exported.text
    imp = await client.post("/api/config/import", content=exported.text)
    assert imp.status_code == HTTP_OK
    assert imp.json()["contents_deduplicated"] == 1
