from pathlib import Path
from zoneinfo import ZoneInfo

import httpx

from app.config import AppConfig, PortConfig
from app.main import build_services, create_ingress_app, create_stream_app
from app.models import ProgramDetail, SourcePayload
from app.models_api import VoteRequest
from app.routes.deps import AppServices
from app.song_browser import build_song_details
from app.song_probe import SongAudioInfo, SongTags

_HTTP_OK = 200
_HTTP_PARTIAL = 206
_HTTP_BAD = 400
_HTTP_NOT_FOUND = 404
_HTTP_UNPROC = 422
_MANUAL_LIMIT = 5
_RANGE_BYTES = 10
_SAMPLE_BITRATE = 320
_SAMPLE_DURATION = 185.0
_LEVEL_TWO = 2
_LEVEL_THREE = 3
_LEVEL_FOUR = 4
_SKIPPED_TWO = 2


def _make_services(tmp_path: Path) -> AppServices:
    """Create isolated AppServices with populated multi-folder media dir."""
    data_dir = tmp_path / "data"
    media_dir = tmp_path / "media"
    (media_dir / "rock" / "live").mkdir(parents=True)
    (media_dir / "pop").mkdir(parents=True)
    for rel in (
        "root.mp3",
        "rock/a.mp3",
        "rock/b.mp3",
        "rock/live/c.mp3",
        "pop/d.mp3",
        ".hidden.mp3",
        "rock/notes.txt",
    ):
        (media_dir / rel).write_bytes(b"ID3" + b"0" * 64)
    cfg = AppConfig(
        data_dir=data_dir,
        media_dir=media_dir,
        options_file=data_dir / "options.json",
        timezone="Europe/Berlin",
        lan_host="127.0.0.1",
        supervisor_token=None,
        ports=PortConfig(ingress=8099, stream=8000),
    )
    client = httpx.AsyncClient(
        transport=httpx.MockTransport(lambda _r: httpx.Response(_HTTP_OK))
    )
    return build_services(cfg, client)


async def _rate(
    client: httpx.AsyncClient, path: str, level: int
) -> httpx.Response:
    return await client.post(
        "/api/songs/rate",
        json={"source_id": "nas_default", "file_path": path, "level": level},
    )


async def _rate_folder(
    client: httpx.AsyncClient, folder: str, level: int
) -> httpx.Response:
    return await client.post(
        "/api/songs/rate-folder",
        json={
            "source_id": "nas_default",
            "folder_path": folder,
            "level": level,
        },
    )


async def test_songs_tree_returns_votes_plays_and_skips_hidden(
    tmp_path: Path,
) -> None:
    """GET /api/songs/tree lists visible audio files with stats and queue."""
    svc = _make_services(tmp_path)
    svc.db.history.increment_music(
        "standardprogramm", "nas_default", "rock/a.mp3"
    )
    async with httpx.AsyncClient(
        transport=httpx.ASGITransport(app=create_ingress_app(svc)),
        base_url="http://test",
    ) as client:
        await _rate(client, "rock/a.mp3", _LEVEL_THREE)
        resp = await client.get("/api/songs/tree")
    assert resp.status_code == _HTTP_OK
    body = resp.json()
    by_path = {s["file_path"]: s for s in body["songs"]}
    assert ".hidden.mp3" not in by_path and "rock/notes.txt" not in by_path
    assert "rock/a.mp3" in by_path and "rock/live/c.mp3" in by_path
    entry = by_path["rock/a.mp3"]
    assert entry["vote"] == 1 and entry["like_count"] == _LEVEL_THREE
    assert (
        entry["play_count"] == 1 and body["manual_queue_limit"] == _MANUAL_LIMIT
    )


async def test_songs_rate_and_rate_folder_unrated_only(tmp_path: Path) -> None:
    """POST /api/songs/rate-folder rates only unrated tracks recursively."""
    svc = _make_services(tmp_path)
    async with httpx.AsyncClient(
        transport=httpx.ASGITransport(app=create_ingress_app(svc)),
        base_url="http://test",
    ) as client:
        r1 = await _rate(client, "rock/a.mp3", _LEVEL_FOUR)
        r2 = await _rate(client, "rock/b.mp3", -1)
        bad_zero = await _rate_folder(client, "rock", 0)
        bulk = await _rate_folder(client, "rock", _LEVEL_TWO)
        tree = await client.get("/api/songs/tree")
    assert r1.status_code == _HTTP_OK and r2.status_code == _HTTP_OK
    assert bad_zero.status_code == _HTTP_UNPROC and bulk.status_code == _HTTP_OK
    assert (
        bulk.json()["rated_count"] == 1
        and bulk.json()["skipped_count"] == _SKIPPED_TWO
    )
    by_path = {s["file_path"]: s for s in tree.json()["songs"]}
    actual = {
        k: (by_path[k]["vote"], by_path[k]["like_count"])
        for k in ("rock/a.mp3", "rock/b.mp3", "rock/live/c.mp3", "pop/d.mp3")
    }
    assert actual == {
        "rock/a.mp3": (1, _LEVEL_FOUR),
        "rock/b.mp3": (-1, 0),
        "rock/live/c.mp3": (1, _LEVEL_TWO),
        "pop/d.mp3": (0, 0),
    }


async def test_songs_rate_rejects_invalid_level_and_rates_neutral_rows(
    tmp_path: Path,
) -> None:
    """Neutral (vote=0, like_count=0) rows count as unrated for bulk rate."""
    svc = _make_services(tmp_path)
    transport = httpx.ASGITransport(app=create_ingress_app(svc))
    async with httpx.AsyncClient(
        transport=transport, base_url="http://test"
    ) as client:
        bad = await _rate(client, "pop/d.mp3", 5)
        await _rate(client, "pop/d.mp3", 0)
        res = await _rate_folder(client, "pop", 1)
    assert bad.status_code == _HTTP_UNPROC and res.status_code == _HTTP_OK
    assert res.json()["rated_count"] == 1
    assert res.json()["skipped_count"] == 0


async def test_songs_details_probes_and_caches_duration(tmp_path: Path) -> None:
    """build_song_details returns probed tags, play stats, and caches dur."""
    svc = _make_services(tmp_path)
    svc.db.history.increment_music(
        "standardprogramm", "nas_default", "rock/a.mp3"
    )
    svc.db.history.upsert_vote(
        VoteRequest(file_path="rock/a.mp3", source_id="nas_default", vote=1)
    )

    async def fake_probe(_path: Path) -> SongAudioInfo:
        return SongAudioInfo(
            duration_sec=_SAMPLE_DURATION,
            format_name="MP3",
            bitrate_kbps=_SAMPLE_BITRATE,
            tags=SongTags(
                title="Track A",
                artist="Band",
                album="LP",
                year="2024",
                genre="Rock",
            ),
        )

    det = await build_song_details(svc, "nas_default", "rock/a.mp3", fake_probe)
    assert det.title == "Track A" and det.artist == "Band"
    assert det.bitrate_kbps == _SAMPLE_BITRATE and det.play_count == 1
    assert det.vote == 1 and det.duration_sec == _SAMPLE_DURATION
    cached = svc.db.metadata.get("rock/a.mp3")
    assert cached is not None and cached.duration_sec == _SAMPLE_DURATION


async def _fetch_preview(
    app: object, file_path: str, headers: dict[str, str] | None = None
) -> httpx.Response:
    transport = httpx.ASGITransport(app=app)  # type: ignore[arg-type]
    async with httpx.AsyncClient(
        transport=transport, base_url="http://test"
    ) as client:
        return await client.get(
            "/api/songs/preview",
            params={"source_id": "nas_default", "file_path": file_path},
            headers=headers,
        )


async def test_songs_preview_range_security_and_no_gzip(tmp_path: Path) -> None:
    """Preview serves 206 byte ranges uncompressed and stays off :8000."""
    svc = _make_services(tmp_path)
    ingress = create_ingress_app(svc)
    stream = create_stream_app(svc)
    pv = await _fetch_preview(
        ingress, "rock/a.mp3", {"Range": "bytes=0-9", "Accept-Encoding": "gzip"}
    )
    trav = await _fetch_preview(ingress, "../secret.mp3")
    hid = await _fetch_preview(ingress, ".hidden.mp3")
    blocked = await _fetch_preview(stream, "rock/a.mp3")
    assert pv.status_code == _HTTP_PARTIAL
    assert pv.headers.get("content-encoding") is None
    assert pv.headers.get("accept-ranges") == "bytes"
    assert len(pv.content) == _RANGE_BYTES
    assert trav.status_code in (_HTTP_BAD, _HTTP_NOT_FOUND)
    assert hid.status_code == _HTTP_BAD
    assert blocked.status_code == _HTTP_NOT_FOUND


async def test_songs_out_of_scope_source_and_folder_rating(
    tmp_path: Path,
) -> None:
    """Scoped file source allows subfolder rating and rejects out-of-scope."""
    svc = _make_services(tmp_path)
    rock_src = svc.db.create_source(
        SourcePayload(name="Rock Only", type="file", path="rock")
    )
    transport = httpx.ASGITransport(app=create_ingress_app(svc))
    async with httpx.AsyncClient(
        transport=transport, base_url="http://test"
    ) as client:
        tree = await client.get(
            "/api/songs/tree", params={"source_id": rock_src.id}
        )
        denied = await client.get(
            "/api/songs/details",
            params={"source_id": rock_src.id, "file_path": "pop/d.mp3"},
        )
        ok_sub = await client.post(
            "/api/songs/rate-folder",
            json={
                "source_id": rock_src.id,
                "folder_path": "rock/live",
                "level": _LEVEL_THREE,
            },
        )
        bad_sub = await client.post(
            "/api/songs/rate-folder",
            json={
                "source_id": rock_src.id,
                "folder_path": "pop",
                "level": _LEVEL_THREE,
            },
        )
    assert tree.status_code == _HTTP_OK and isinstance(svc.local_tz, ZoneInfo)
    assert all(s["file_path"].startswith("rock/") for s in tree.json()["songs"])
    assert denied.status_code == _HTTP_BAD and bad_sub.status_code == _HTTP_BAD
    assert ok_sub.status_code == _HTTP_OK and ok_sub.json()["rated_count"] == 1
    assert isinstance(svc.db.get_active_program(), ProgramDetail)


async def _rate_folder_opt(
    client: httpx.AsyncClient, folder: str, level: int, overwrite: bool
) -> httpx.Response:
    return await client.post(
        "/api/songs/rate-folder",
        json={
            "source_id": "nas_default",
            "folder_path": folder,
            "level": level,
            "overwrite_rated": overwrite,
        },
    )


def _vote_map(resp: httpx.Response) -> dict[str, tuple[int, int]]:
    keys = ("rock/a.mp3", "rock/b.mp3", "rock/live/c.mp3", "pop/d.mp3")
    by_path = {s["file_path"]: s for s in resp.json()["songs"]}
    return {k: (by_path[k]["vote"], by_path[k]["like_count"]) for k in keys}


async def _seed_votes(client: httpx.AsyncClient) -> None:
    await _rate(client, "rock/a.mp3", _LEVEL_FOUR)
    await _rate(client, "rock/b.mp3", -1)
    await _rate(client, "pop/d.mp3", _LEVEL_TWO)


async def test_songs_rate_folder_overwrite_all_and_clear(
    tmp_path: Path,
) -> None:
    """overwrite_rated=True rerates all tracks and allows level=0 clear."""
    svc = _make_services(tmp_path)
    async with httpx.AsyncClient(
        transport=httpx.ASGITransport(app=create_ingress_app(svc)),
        base_url="http://test",
    ) as client:
        await _seed_votes(client)
        bad_zero = await _rate_folder_opt(client, "rock", 0, False)
        rerated = await _rate_folder_opt(client, "rock", _LEVEL_THREE, True)
        tree1 = await client.get("/api/songs/tree")
        cleared = await _rate_folder_opt(client, "rock", 0, True)
        tree2 = await client.get("/api/songs/tree")
    assert bad_zero.status_code == _HTTP_UNPROC
    assert rerated.status_code == _HTTP_OK and cleared.status_code == _HTTP_OK
    assert (
        rerated.json()["rated_count"] == _LEVEL_THREE
        and rerated.json()["skipped_count"] == 0
        and cleared.json()["rated_count"] == _LEVEL_THREE
    )
    assert _vote_map(tree1) == {
        "rock/a.mp3": (1, _LEVEL_THREE),
        "rock/b.mp3": (1, _LEVEL_THREE),
        "rock/live/c.mp3": (1, _LEVEL_THREE),
        "pop/d.mp3": (1, _LEVEL_TWO),
    }
    assert _vote_map(tree2) == {
        "rock/a.mp3": (0, 0),
        "rock/b.mp3": (0, 0),
        "rock/live/c.mp3": (0, 0),
        "pop/d.mp3": (1, _LEVEL_TWO),
    }
