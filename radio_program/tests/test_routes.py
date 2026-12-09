from pathlib import Path

import httpx

from app.cast import CastManager
from app.config import AppConfig
from app.db import Database
from app.engine import EngineDeps, EngineOptions, StreamEngine
from app.main import create_ingress_app, create_stream_app
from app.models_api import CastDevice
from app.routes.deps import AppServices
from app.sources import SourceResolver
from app.sources_media import ProbeResult
from tests.helpers import (
    BERLIN_TZ,
    HTTP_BAD_REQUEST,
    HTTP_CONFLICT,
    HTTP_CREATED,
    HTTP_NOT_FOUND,
    HTTP_OK,
    FakeProcess,
)


class _StubCastBackend:
    """In-memory Cast backend stub for API route tests."""

    kind = "ha"

    def __init__(self) -> None:
        self.played: list[tuple[str, str]] = []
        self.stopped: list[str] = []

    async def list_devices(self, _url: str) -> list[CastDevice]:
        """Return one synthetic Nest receiver."""
        return [
            CastDevice(
                device_id="nest1",
                name="Nest",
                state="idle",
                is_casting_us=False,
            )
        ]

    async def discover(self, url: str) -> list[CastDevice]:
        """Return same synthetic device list."""
        return await self.list_devices(url)

    async def play(self, device_id: str, url: str, _title: str) -> None:
        """Record cast play command."""
        self.played.append((device_id, url))

    async def stop(self, device_id: str) -> None:
        """Record cast stop command."""
        self.stopped.append(device_id)

    async def shutdown(self) -> None:
        """No-op shutdown."""


def _build_test_services(
    tmp_path: Path,
    client: httpx.AsyncClient,
    spawn_counter: list[int],
) -> tuple[AppServices, _StubCastBackend]:
    """Construct AppServices with isolated temp DB/media and fake processes."""
    media = tmp_path / "media"
    media.mkdir(exist_ok=True)
    (media / "song.mp3").write_bytes(b"mp3")
    cfg = AppConfig(
        data_dir=tmp_path / "data",
        media_dir=media,
        options_file=tmp_path / "options.json",
        timezone="Europe/Berlin",
        lan_host="192.168.1.50",
        supervisor_token=None,
    )
    db = Database(cfg.db_path)

    async def fake_probe(_t: str, _to: float, _h: bool) -> ProbeResult:
        return ProbeResult(ok=True, duration_sec=120.0)

    async def fake_spawn(_cmd: list[str], need_stdin: bool) -> FakeProcess:
        spawn_counter.append(1)
        return FakeProcess(stall=True, is_encoder=need_stdin)

    resolver = SourceResolver(media, BERLIN_TZ, client, probe_fn=fake_probe)
    engine = StreamEngine(
        EngineDeps(
            db,
            resolver,
            BERLIN_TZ,
            cfg.timezone,
            cfg.stream_url,
            EngineOptions(subprocess_factory=fake_spawn),
        )
    )
    backend = _StubCastBackend()
    cast_mgr = CastManager(cfg.stream_url, backend)
    return AppServices(cfg, BERLIN_TZ, db, resolver, engine, cast_mgr), backend


async def test_stream_app_security_and_head_dormancy(tmp_path: Path) -> None:
    """Port 8000 blocks /api/* (404); HEAD /stream.mp3 spawns 0 processes."""
    spawns: list[int] = []
    async with httpx.AsyncClient(
        transport=httpx.MockTransport(lambda _r: httpx.Response(200))
    ) as http_client:
        svc, _ = _build_test_services(tmp_path, http_client, spawns)
        transport = httpx.ASGITransport(app=create_stream_app(svc))
        async with httpx.AsyncClient(
            transport=transport, base_url="http://test"
        ) as client:
            blocked = await client.get("/api/programs")
            assert blocked.status_code == HTTP_NOT_FOUND
            assert blocked.json()["code"] == "not_found"
            head = await client.head("/stream.mp3")
            assert head.status_code == HTTP_OK
            assert head.headers["content-type"] == "audio/mpeg"
            assert head.headers["accept-ranges"] == "none" and not spawns
            assert (await client.get("/health")).status_code == HTTP_OK


async def test_ingress_status_language_and_skips(tmp_path: Path) -> None:
    """Verify dormant status, language persistence, and 409 skip errors."""
    spawns: list[int] = []
    async with httpx.AsyncClient(
        transport=httpx.MockTransport(lambda _r: httpx.Response(200))
    ) as http_client:
        svc, _ = _build_test_services(tmp_path, http_client, spawns)
        transport = httpx.ASGITransport(app=create_ingress_app(svc))
        async with httpx.AsyncClient(
            transport=transport, base_url="http://test"
        ) as client:
            st = (await client.get("/api/status")).json()
            assert st["state"] == "dormant" and st["language"] == "de"
            lang = await client.put(
                "/api/settings/language", json={"language": "en"}
            )
            assert lang.json()["language"] == "en"
            r_slot = await client.post("/api/stream/skip-slot")
            r_song = await client.post("/api/stream/skip-song")
            assert r_slot.status_code == HTTP_CONFLICT
            assert r_song.status_code == HTTP_CONFLICT


async def test_ingress_programs_votes_and_cast(tmp_path: Path) -> None:
    """Verify program creation, song votes, and Cast play endpoint."""
    spawns: list[int] = []
    async with httpx.AsyncClient(
        transport=httpx.MockTransport(lambda _r: httpx.Response(200))
    ) as http_client:
        svc, backend = _build_test_services(tmp_path, http_client, spawns)
        transport = httpx.ASGITransport(app=create_ingress_app(svc))
        async with httpx.AsyncClient(
            transport=transport, base_url="http://test"
        ) as client:
            created = await client.post(
                "/api/programs",
                json={
                    "name": "Weihnachtsradio",
                    "default_source_id": "nas_default",
                    "fallback_source_id": "br3_live",
                },
            )
            assert created.status_code == HTTP_CREATED
            pid = created.json()["id"]
            vote = await client.post(
                "/api/votes",
                json={"program_id": pid, "file_path": "song.mp3", "vote": 1},
            )
            assert vote.status_code == HTTP_OK
            play = await client.post(
                "/api/cast/play", json={"device_id": "nest1"}
            )
            assert (
                play.status_code == HTTP_OK and backend.played[0][0] == "nest1"
            )


async def test_ingress_sources_test_and_delete_guard(tmp_path: Path) -> None:
    """Exercise sources CRUD, /api/sources/test, /api/media-folders, and 400."""
    spawns: list[int] = []
    async with httpx.AsyncClient(
        transport=httpx.MockTransport(lambda _r: httpx.Response(200))
    ) as http_client:
        svc, _ = _build_test_services(tmp_path, http_client, spawns)
        app = create_ingress_app(svc)
        async with httpx.AsyncClient(
            transport=httpx.ASGITransport(app=app),
            base_url="http://test",
        ) as client:
            folders = (await client.get("/api/media-folders")).json()["folders"]
            assert folders == [""]
            tested = (
                await client.post(
                    "/api/sources/test", json={"type": "file", "path": ""}
                )
            ).json()
            assert tested["ok"] is True
            assert tested["preview"]["file_count"] == 1
            in_use = await client.delete("/api/sources/nas_default")
            assert in_use.status_code == HTTP_BAD_REQUEST
            assert in_use.json()["code"] == "source_in_use"


async def test_ingress_source_rescan_picks_up_new_files(tmp_path: Path) -> None:
    """POST /api/sources/{id}/rescan bypasses cache and indexes added files."""
    spawns: list[int] = []
    async with httpx.AsyncClient(
        transport=httpx.MockTransport(lambda _r: httpx.Response(200))
    ) as http_client:
        svc, _ = _build_test_services(tmp_path, http_client, spawns)
        app = create_ingress_app(svc)
        async with httpx.AsyncClient(
            transport=httpx.ASGITransport(app=app),
            base_url="http://test",
        ) as client:
            first = await client.post("/api/sources/nas_default/rescan")
            initial = first.json()["file_count"]
            assert first.status_code == HTTP_OK and initial == 1
            (tmp_path / "media" / "added.mp3").write_bytes(b"mp3")
            second = await client.post("/api/sources/nas_default/rescan")
            assert (
                second.status_code == HTTP_OK
                and second.json()["file_count"] == initial + 1
            )
            bad = await client.post("/api/sources/br3_live/rescan")
            assert bad.status_code == HTTP_BAD_REQUEST


async def test_ingress_config_export_and_import_dedup(tmp_path: Path) -> None:
    """Export skips file sources; import deduplicates URLs and updates."""
    spawns: list[int] = []
    async with httpx.AsyncClient(
        transport=httpx.MockTransport(lambda _r: httpx.Response(200))
    ) as http_client:
        svc, _ = _build_test_services(tmp_path, http_client, spawns)
        app = create_ingress_app(svc)
        async with httpx.AsyncClient(
            transport=httpx.ASGITransport(app=app),
            base_url="http://test",
        ) as client:
            exp = await client.get("/api/config/export")
            assert exp.status_code == HTTP_OK
            data = exp.json()
            assert all(s["type"] != "file" for s in data["sources"])
            imp = await client.post("/api/config/import", content=exp.text)
            assert imp.status_code == HTTP_OK
            body = imp.json()
            assert (
                body["sources_created"] == 0
                and body["sources_deduplicated"] >= 1
                and body["programs_updated"] >= 1
            )


async def test_ingress_program_multi_source_priority_list(
    tmp_path: Path,
) -> None:
    """POST and PUT /api/programs persist ordered 3-source lists."""
    async with httpx.AsyncClient(
        transport=httpx.MockTransport(lambda _r: httpx.Response(200))
    ) as http_client:
        svc, _ = _build_test_services(tmp_path, http_client, [])
        async with httpx.AsyncClient(
            transport=httpx.ASGITransport(app=create_ingress_app(svc)),
            base_url="http://test",
        ) as client:
            chain = ["nas_default", "antenne_bayern", "br3_live"]
            created = await client.post(
                "/api/programs", json={"name": "Multi", "source_ids": chain}
            )
            assert created.status_code == HTTP_CREATED
            assert created.json()["source_ids"] == chain
            reordered = ["br3_live", "antenne_bayern", "nas_default"]
            upd = await client.put(
                f"/api/programs/{created.json()['id']}",
                json={"name": "Multi", "source_ids": reordered},
            )
            body = upd.json()
            assert (
                upd.status_code == HTTP_OK and body["source_ids"] == reordered
            )
            assert (
                body["default_source_id"] == "br3_live"
                and body["fallback_source_id"] == "antenne_bayern"
            )


async def _exercise_fade_endpoints(
    client: httpx.AsyncClient, svc: AppServices
) -> None:
    """Verify /api/settings GET default, PUT persist, and 422 validation."""
    http_unprocessable, glob_fade, song_fade = 422, 1500, 250
    cur = await client.get("/api/settings")
    assert cur.status_code == HTTP_OK
    assert cur.json()["crossfade_ms"] == svc.db.fade_settings().crossfade_ms
    upd = await client.put(
        "/api/settings",
        json={"crossfade_ms": glob_fade, "same_source_crossfade_ms": song_fade},
    )
    assert upd.status_code == HTTP_OK
    assert upd.json() == {
        "crossfade_ms": glob_fade,
        "same_source_crossfade_ms": song_fade,
    }
    bad = await client.put(
        "/api/settings",
        json={"crossfade_ms": -5, "same_source_crossfade_ms": song_fade},
    )
    assert bad.status_code == http_unprocessable


async def test_ingress_fade_settings_get_put_and_validation(
    tmp_path: Path,
) -> None:
    """Verify GET/PUT /api/settings persistence and bounds validation."""
    async with httpx.AsyncClient(
        transport=httpx.MockTransport(lambda _r: httpx.Response(200))
    ) as http_client:
        svc, _ = _build_test_services(tmp_path, http_client, [])
        app = create_ingress_app(svc)
        async with httpx.AsyncClient(
            transport=httpx.ASGITransport(app=app),
            base_url="http://test",
        ) as client:
            await _exercise_fade_endpoints(client, svc)
