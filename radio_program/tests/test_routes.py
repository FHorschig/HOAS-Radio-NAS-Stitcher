import asyncio
import json
import sqlite3
import threading
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager, closing
from pathlib import Path

import httpx
import pytest

from app.cast import CastManager
from app.config import AppConfig
from app.db import Database
from app.engine import EngineDeps, EngineOptions, StreamEngine
from app.engine_state import EngineConfig, PrewarmConfig
from app.errors import ApiError
from app.main import create_ingress_app, create_stream_app
from app.models_api import CastDevice, FadeSettingsPayload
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

HTTP_NOT_MODIFIED = 304
HTTP_UNPROCESSABLE = 422
SCHEMA_V2 = 2
EXPECTED_TWO = 2
FADE_200 = 200
FADE_300 = 300
FADE_1200 = 1200
FADE_1800 = 1800
FADE_MAX = 5000
FADE_OVER = 5001
FADE_LEGACY_HIGH = 7500
FADE_STEP_MS = 50
CONCURRENT_IMPORT_ITERS = 2
CONCURRENT_EXPORT_ITERS = 3
CONCURRENT_SETTINGS_ITERS = 3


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
    media.mkdir(parents=True, exist_ok=True)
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
    opts = EngineOptions(
        config=EngineConfig(prewarm=PrewarmConfig(ready_wait_sec=0.02)),
        subprocess_factory=fake_spawn,
    )
    engine = StreamEngine(
        EngineDeps(
            db,
            resolver,
            BERLIN_TZ,
            cfg.timezone,
            cfg.stream_url,
            opts,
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
            pre_spawns = len(spawns)
            play = await client.post(
                "/api/cast/play", json={"device_id": "nest1"}
            )
            assert (
                play.status_code == HTTP_OK
                and backend.played[0][0] == "nest1"
                and len(spawns) > pre_spawns
            )
            await svc.engine.shutdown()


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


async def _roundtrip_music_slot_config(
    client: httpx.AsyncClient,
) -> None:
    """Export/import preserves Music Content and local-music slots."""
    created = await client.post(
        "/api/contents",
        json={
            "name": "Local Mix",
            "parent_source_id": "nas_default",
            "content_config": {"selected_dirs": ["Pop"]},
        },
    )
    cid = created.json()["id"]
    prog = (await client.get("/api/programs/standardprogramm")).json()
    await client.put(
        "/api/programs/standardprogramm",
        json={
            "name": prog["name"],
            "source_ids": prog["source_ids"],
            "crossfade_ms": prog["crossfade_ms"],
            "slots": [
                {
                    "name": "Morning Pop",
                    "start_minute": 420,
                    "end_minute": 450,
                    "weekdays": [0, 1, 2],
                    "source_ids": [cid],
                }
            ],
        },
    )
    exp = await client.get("/api/config/export")
    assert exp.status_code == HTTP_OK
    nas = next(s for s in exp.json()["sources"] if s["id"] == "nas_default")
    assert nas["path"] == "" and any(
        c["id"] == cid for c in exp.json()["contents"]
    )
    imp = await client.post("/api/config/import", content=exp.text)
    body = imp.json()
    assert (
        imp.status_code == HTTP_OK
        and body["sources_created"] == 0
        and body["sources_deduplicated"] >= 1
        and body["contents_deduplicated"] >= 1
        and body["programs_updated"] >= 1
    )
    slots = (await client.get("/api/programs/standardprogramm")).json()["slots"]
    assert len(slots) == 1 and slots[0]["name"] == "Morning Pop"


async def test_ingress_config_export_and_import_dedup(tmp_path: Path) -> None:
    """Export keeps sanitized file sources/contents/slots; import dedups."""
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
            await _roundtrip_music_slot_config(client)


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
    glob_fade, song_fade = 1500, 250
    cur = await client.get("/api/settings")
    assert cur.status_code == HTTP_OK
    assert cur.json()["crossfade_ms"] == svc.db.get_fade_settings().crossfade_ms
    upd = await client.put(
        "/api/settings",
        json={"crossfade_ms": glob_fade, "same_source_crossfade_ms": song_fade},
    )
    assert upd.status_code == HTTP_OK
    assert upd.json() == {
        "crossfade_ms": glob_fade,
        "same_source_crossfade_ms": song_fade,
    }
    bad_low = await client.put(
        "/api/settings",
        json={"crossfade_ms": -5, "same_source_crossfade_ms": song_fade},
    )
    bad_high = await client.put(
        "/api/settings",
        json={"crossfade_ms": FADE_OVER, "same_source_crossfade_ms": song_fade},
    )
    assert bad_low.status_code == HTTP_UNPROCESSABLE
    assert bad_high.status_code == HTTP_UNPROCESSABLE


async def test_ingress_fade_settings_get_put_and_validation(
    tmp_path: Path,
) -> None:
    """Verify GET/PUT /api/settings persistence and bounds validation."""
    async with _ingress_ctx(tmp_path) as (svc, client):
        await _exercise_fade_endpoints(client, svc)


@asynccontextmanager
async def _ingress_ctx(
    tmp_path: Path,
) -> AsyncIterator[tuple[AppServices, httpx.AsyncClient]]:
    """Yield isolated AppServices and AsyncClient for the ingress FastAPI."""
    async with httpx.AsyncClient(
        transport=httpx.MockTransport(lambda _r: httpx.Response(200))
    ) as http_client:
        svc, _ = _build_test_services(tmp_path, http_client, [])
        app = create_ingress_app(svc)
        async with httpx.AsyncClient(
            transport=httpx.ASGITransport(app=app),
            base_url="http://test",
        ) as client:
            try:
                yield svc, client
            finally:
                await svc.engine.shutdown()


def _spy_on_program_changed(
    svc: AppServices,
    monkeypatch: pytest.MonkeyPatch,
) -> list[int]:
    """Wrap svc.engine.on_program_changed to count invocations."""
    calls: list[int] = []
    original = svc.engine.on_program_changed

    async def _wrapped() -> None:
        calls.append(1)
        await original()

    monkeypatch.setattr(svc.engine, "on_program_changed", _wrapped)
    return calls


async def _export_sources_bundle_with_extra(tmp_path: Path) -> str:
    """Export scope=sources JSON, verify schema, and append one new source."""
    async with _ingress_ctx(tmp_path) as (_svc1, client1):
        await client1.post(
            "/api/contents",
            json={"name": "BR3 Morning", "parent_source_id": "br3_live"},
        )
        exp = await client1.get("/api/config/export?scope=sources")
        assert exp.status_code == HTTP_OK
        assert exp.headers["content-disposition"] == (
            'attachment; filename="radio-sources.json"'
        )
        data = exp.json()
        assert data["schema_version"] == SCHEMA_V2
        assert data["programs"] == [] and data["contents"] == []
        assert "settings" not in data and "active_program_name" not in data
        nas = next(s for s in data["sources"] if s["id"] == "nas_default")
        assert nas["type"] == "file" and nas["path"] == ""
        data["sources"].append(
            {
                "name": "AddedFM",
                "type": "radio",
                "url": "https://ex.com/added.mp3",
            }
        )
        return json.dumps(data)


async def test_export_sources_scope_and_round_trip_import(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """scope=sources exports portable roots and round-trips without cut."""
    payload = await _export_sources_bundle_with_extra(tmp_path / "a")
    async with _ingress_ctx(tmp_path / "b") as (svc2, client2):
        kept = FadeSettingsPayload(
            crossfade_ms=FADE_1200, same_source_crossfade_ms=FADE_300
        )
        svc2.db.set_fade_settings(kept)
        svc2.db.list_sources()
        svc2.db.get_fade_settings()
        calls = _spy_on_program_changed(svc2, monkeypatch)
        imp = await client2.post("/api/config/import", content=payload)
        body = imp.json()
        assert imp.status_code == HTTP_OK and body["sources_created"] == 1
        assert body["programs_created"] == 0 and body["programs_updated"] == 0
        assert not calls and svc2.db.get_fade_settings() == kept
        assert any(s.name == "AddedFM" for s in svc2.db.list_sources())


async def _seed_scoped_export_fixture(client: httpx.AsyncClient) -> str:
    """Create one unused source, one used source, and a custom program."""
    await client.post(
        "/api/sources",
        json={
            "name": "UnusedFM",
            "type": "radio",
            "url": "https://ex.com/unused.mp3",
        },
    )
    used = (
        await client.post(
            "/api/sources",
            json={
                "name": "UsedFM",
                "type": "radio",
                "url": "https://ex.com/used.mp3",
            },
        )
    ).json()
    prog = (
        await client.post(
            "/api/programs",
            json={"name": "Custom", "source_ids": [used["id"]]},
        )
    ).json()
    return str(prog["id"])


def _assert_scoped_export_response(scoped: httpx.Response) -> None:
    """Assert per-program export headers, omitted settings, and source scope."""
    assert scoped.status_code == HTTP_OK
    assert scoped.headers["content-disposition"] == (
        'attachment; filename="radio-program-config.json"'
    )
    body = scoped.json()
    assert len(body["programs"]) == 1 and "settings" not in body
    assert "active_program_name" not in body
    names = {s["name"] for s in body["sources"]}
    assert "UsedFM" in names and "UnusedFM" not in names


async def test_export_scoped_program_all_and_not_found(tmp_path: Path) -> None:
    """Per-program export scopes sources/omits settings; scope=all exports."""
    async with _ingress_ctx(tmp_path) as (_svc, client):
        pid = await _seed_scoped_export_fixture(client)
        _assert_scoped_export_response(
            await client.get(f"/api/config/export?program_id={pid}")
        )
        _assert_scoped_export_response(
            await client.get(f"/api/config/export?scope=all&program_id={pid}")
        )
        all_exp = await client.get("/api/config/export?scope=all")
        all_body = all_exp.json()
        assert all_exp.status_code == HTTP_OK and "settings" in all_body
        assert len(all_body["programs"]) == EXPECTED_TWO
        missing = await client.get("/api/config/export?program_id=missing")
        assert missing.status_code == HTTP_NOT_FOUND
        assert missing.json()["code"] == "program_not_found"


async def test_export_scope_conflict_and_invalid_scope(tmp_path: Path) -> None:
    """scope=sources combined with program_id returns 400; invalid gives 422."""
    async with _ingress_ctx(tmp_path) as (_svc, client):
        for query in (
            "scope=sources&program_id=standardprogramm",
            "scope=sources&program_id=",
            "scope=sources&program_id=%20",
        ):
            res = await client.get(f"/api/config/export?{query}")
            assert res.status_code == HTTP_BAD_REQUEST
            assert res.json()["code"] == "invalid_export_scope"
        for bad_query in ("scope=invalid", "scope="):
            bad = await client.get(f"/api/config/export?{bad_query}")
            assert bad.status_code == HTTP_UNPROCESSABLE
            assert bad.json()["code"] == "validation_error"


def _v1_legacy_bundle() -> dict[str, object]:
    """Return a v1 legacy bundle with crossfade > 5000 and no settings."""
    return {
        "schema_version": 1,
        "sources": [
            {"name": "V1FM", "type": "radio", "url": "https://ex.com/v1"}
        ],
        "programs": [
            {
                "name": "LegacyV1",
                "default_source_name": "V1FM",
                "fallback_source_name": "V1FM",
                "crossfade_ms": FADE_LEGACY_HIGH,
                "slots": [],
            }
        ],
    }


def _v2_empty_bundle(
    settings: dict[str, int] | None = None,
) -> dict[str, object]:
    """Return an empty v2 config bundle with optional fade settings."""
    bundle: dict[str, object] = {
        "schema_version": SCHEMA_V2,
        "sources": [],
        "contents": [],
        "programs": [],
    }
    if settings is not None:
        bundle["settings"] = settings
    return bundle


async def test_import_settings_only_and_v1_v2_fade_invalidation(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Import invalidates fade cache for settings-only v2, omitted v2, v1."""
    async with _ingress_ctx(tmp_path) as (svc, client):
        svc.db.get_fade_settings()
        calls = _spy_on_program_changed(svc, monkeypatch)
        v2_set = _v2_empty_bundle(
            {"crossfade_ms": FADE_1800, "same_source_crossfade_ms": FADE_200}
        )
        r1 = await client.post("/api/config/import", content=json.dumps(v2_set))
        assert r1.status_code == HTTP_OK and not calls
        assert (await client.get("/api/settings")).json() == {
            "crossfade_ms": FADE_1800,
            "same_source_crossfade_ms": FADE_200,
        }
        r2 = await client.post(
            "/api/config/import", content=json.dumps(_v2_empty_bundle())
        )
        assert r2.status_code == HTTP_OK and not calls
        assert svc.db.get_fade_settings().crossfade_ms == FADE_1800
        r3 = await client.post(
            "/api/config/import", content=json.dumps(_v1_legacy_bundle())
        )
        assert r3.status_code == HTTP_OK and len(calls) == 1
        assert (await client.get("/api/settings")).json() == {
            "crossfade_ms": FADE_MAX,
            "same_source_crossfade_ms": FADE_MAX,
        }


async def test_import_failure_still_invalidates_cache(tmp_path: Path) -> None:
    """Failed POST /api/config/import still invalidates DB cache in finally."""
    async with _ingress_ctx(tmp_path) as (svc, client):
        initial = svc.db.get_fade_settings().crossfade_ms
        with sqlite3.connect(svc.db.db_path) as conn:
            conn.execute("PRAGMA synchronous=OFF")
            conn.execute(
                "UPDATE settings SET value = ? WHERE key = 'crossfade_ms'",
                (str(FADE_1800),),
            )
        assert svc.db.get_fade_settings().crossfade_ms == initial
        bad = await client.post("/api/config/import", content="{invalid")
        assert bad.status_code == HTTP_BAD_REQUEST
        assert svc.db.get_fade_settings().crossfade_ms == FADE_1800


async def _exercise_source_and_content_crud(
    svc: AppServices,
    client: httpx.AsyncClient,
) -> None:
    """Run sources and contents CRUD verifying immediate cache refresh."""
    src = (
        await client.post(
            "/api/sources",
            json={
                "name": "CrudFM",
                "type": "radio",
                "url": "https://ex.com/c1",
            },
        )
    ).json()
    assert svc.db.get_source(src["id"]) is not None
    await client.put(
        f"/api/sources/{src['id']}",
        json={"name": "CrudFM2", "type": "radio", "url": "https://ex.com/c2"},
    )
    upd_src = svc.db.get_source(src["id"])
    assert upd_src and upd_src.name == "CrudFM2"
    cnt = (
        await client.post(
            "/api/contents",
            json={"name": "Subset1", "parent_source_id": src["id"]},
        )
    ).json()
    assert [c.id for c in svc.db.list_contents(src["id"])] == [cnt["id"]]
    await client.put(
        f"/api/contents/{cnt['id']}",
        json={"name": "Subset2", "parent_source_id": src["id"]},
    )
    assert svc.db.list_contents(src["id"])[0].name == "Subset2"
    await client.delete(f"/api/contents/{cnt['id']}")
    assert not svc.db.list_contents(src["id"])
    await client.delete(f"/api/sources/{src['id']}")
    assert svc.db.get_source(src["id"]) is None


async def test_routes_cache_invalidation_crud_and_active_program(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Settings/sources/contents refresh cache non-disruptively; active cuts."""
    async with _ingress_ctx(tmp_path) as (svc, client):
        svc.db.get_fade_settings()
        svc.db.list_sources()
        svc.db.get_active_program()
        calls = _spy_on_program_changed(svc, monkeypatch)
        await client.put(
            "/api/settings",
            json={
                "crossfade_ms": FADE_1200,
                "same_source_crossfade_ms": FADE_300,
            },
        )
        assert svc.db.get_fade_settings().crossfade_ms == FADE_1200
        await _exercise_source_and_content_crud(svc, client)
        assert not calls
        upd = await client.put(
            "/api/programs/standardprogramm",
            json={"name": "LiveUpdated", "source_ids": ["nas_default"]},
        )
        assert upd.status_code == HTTP_OK
        assert svc.db.get_active_program().name == "LiveUpdated"
        assert len(calls) == 1


async def test_program_crossfade_bounds_and_openapi_deprecated(
    tmp_path: Path,
) -> None:
    """Program routes reject out-of-range crossfade and OpenAPI deprecates."""
    async with _ingress_ctx(tmp_path) as (_svc, client):
        for bad_ms in (-1, FADE_OVER):
            r_post = await client.post(
                "/api/programs",
                json={
                    "name": "Bad",
                    "source_ids": ["br3_live"],
                    "crossfade_ms": bad_ms,
                },
            )
            r_put = await client.put(
                "/api/programs/standardprogramm",
                json={
                    "name": "Bad",
                    "source_ids": ["br3_live"],
                    "crossfade_ms": bad_ms,
                },
            )
            assert r_post.status_code == HTTP_UNPROCESSABLE
            assert r_put.status_code == HTTP_UNPROCESSABLE
        schemas = (await client.get("/openapi.json")).json()["components"][
            "schemas"
        ]
        assert schemas["ProgramCreate"]["properties"]["crossfade_ms"][
            "deprecated"
        ]
        assert schemas["ProgramUpdate"]["properties"]["crossfade_ms"][
            "deprecated"
        ]


def _import_stress_bundle(idx: int) -> str:
    """Build a valid v2 JSON bundle updating settings and one radio source."""
    ms = FADE_200 + idx * FADE_STEP_MS
    return json.dumps(
        {
            "schema_version": SCHEMA_V2,
            "settings": {"crossfade_ms": ms, "same_source_crossfade_ms": ms},
            "sources": [
                {
                    "name": f"StressFM-{idx}",
                    "type": "radio",
                    "url": f"https://ex.com/stress-{idx}.mp3",
                }
            ],
            "contents": [],
            "programs": [],
        }
    )


def _run_py_db_stress_loop(
    db: Database,
    stop_evt: threading.Event,
    errors: list[Exception],
    ops: list[int],
) -> None:
    """Exercise Python history writes and cold-miss reads until stop_evt."""
    try:
        while not stop_evt.is_set():
            db.history.increment_music(
                "standardprogramm", "nas_default", "song.mp3"
            )
            db.cache.invalidate()
            db.get_fade_settings()
            db.list_sources()
            ops.append(1)
    except (sqlite3.Error, ApiError) as exc:
        errors.append(exc)


async def _post_stress_imports(client: httpx.AsyncClient) -> None:
    """Run repeated POST /api/config/import calls."""
    for idx in range(CONCURRENT_IMPORT_ITERS):
        res = await client.post(
            "/api/config/import", content=_import_stress_bundle(idx)
        )
        assert res.status_code == HTTP_OK


async def _get_stress_exports(client: httpx.AsyncClient) -> None:
    """Run repeated GET /api/config/export?scope=sources calls."""
    for _ in range(CONCURRENT_EXPORT_ITERS):
        res = await client.get("/api/config/export?scope=sources")
        assert res.status_code == HTTP_OK


async def _put_stress_settings(client: httpx.AsyncClient) -> None:
    """Run repeated PUT /api/settings calls."""
    for idx in range(CONCURRENT_SETTINGS_ITERS):
        ms = FADE_200 + idx * FADE_STEP_MS
        res = await client.put(
            "/api/settings",
            json={"crossfade_ms": ms, "same_source_crossfade_ms": ms},
        )
        assert res.status_code == HTTP_OK


async def test_concurrent_config_io_and_python_db_integrity(
    tmp_path: Path,
) -> None:
    """Concurrent Rust config_io and Python DB ops preserve SQLite integrity."""
    async with _ingress_ctx(tmp_path) as (svc, client):
        stop_evt = threading.Event()
        errors: list[Exception] = []
        ops: list[int] = []
        worker = threading.Thread(
            target=_run_py_db_stress_loop,
            args=(svc.db, stop_evt, errors, ops),
        )
        worker.start()
        try:
            await asyncio.gather(
                _post_stress_imports(client),
                _get_stress_exports(client),
                _put_stress_settings(client),
            )
        finally:
            stop_evt.set()
            worker.join(timeout=1.0)
        assert not worker.is_alive() and not errors and ops
        with closing(sqlite3.connect(svc.db.db_path)) as conn:
            check = conn.execute("PRAGMA integrity_check").fetchall()
        assert check == [("ok",)]


async def test_static_assets_send_no_cache_header(tmp_path: Path) -> None:
    """Static HTML/JS/CSS send Cache-Control: no-cache and support 304 ETag."""
    async with _ingress_ctx(tmp_path) as (_svc, client):
        for path in ("/", "/app.js", "/styles.css"):
            res = await client.get(path)
            assert res.status_code == HTTP_OK
            assert "no-cache" in res.headers.get("cache-control", "")
        etag = res.headers["etag"]
        reval = await client.get("/styles.css", headers={"If-None-Match": etag})
        assert reval.status_code == HTTP_NOT_MODIFIED
        assert "no-cache" in reval.headers.get("cache-control", "")


async def test_ingress_gzip_and_link_preloads(tmp_path: Path) -> None:
    """Root HTML emits Link preload hints and gzip skips /stream.mp3."""
    async with _ingress_ctx(tmp_path) as (_svc, client):
        root = await client.get("/", headers={"Accept-Encoding": "gzip"})
        assert root.status_code == HTTP_OK
        link = root.headers.get("link", "")
        assert "<./styles.css>; rel=preload; as=style" in link
        assert "<./app.js>; rel=modulepreload" in link
        css = await client.get(
            "/styles.css", headers={"Accept-Encoding": "gzip"}
        )
        assert css.status_code == HTTP_OK
        assert css.headers.get("content-encoding") == "gzip"
        stream_head = await client.head(
            "/stream.mp3", headers={"Accept-Encoding": "gzip"}
        )
        assert stream_head.status_code == HTTP_OK
        assert "gzip" not in stream_head.headers.get("content-encoding", "")


def _seed_multi_media(tmp_path: Path) -> Path:
    """Populate four local NAS tracks for vote route tests."""
    media = tmp_path / "media"
    media.mkdir(parents=True, exist_ok=True)
    for name in ("song.mp3", "b.mp3", "c.mp3", "d.mp3"):
        (media / name).write_bytes(b"mp3")
    return media


async def _assert_repeated_like(client: httpx.AsyncClient) -> None:
    """Assert repeated POST /api/votes stacks like_count and hotness."""
    r1 = await client.post(
        "/api/votes", json={"file_path": "song.mp3", "vote": 1}
    )
    r2 = await client.post(
        "/api/votes", json={"file_path": "song.mp3", "vote": 1}
    )
    b1, b2 = r1.json(), r2.json()
    assert r1.status_code == HTTP_OK and b1["like_count"] == 1
    assert b2["like_count"] == EXPECTED_TWO and b2["hotness"] > b1["hotness"]


async def test_votes_api_stacks_hotness_and_dislike_keeps_playing(
    tmp_path: Path,
) -> None:
    """Repeated likes stack hotness; dislike strips deck without skipping."""
    _seed_multi_media(tmp_path)
    async with _ingress_ctx(tmp_path) as (svc, client):
        await _assert_repeated_like(client)
        up_before = (await client.get("/api/stream/upcoming")).json()["items"]
        target = up_before[EXPECTED_TWO]["file_path"]
        dis = await client.post(
            "/api/votes", json={"file_path": target, "vote": -1}
        )
        assert dis.status_code == HTTP_OK and dis.json()["vote"] == -1
        up_after = (await client.get("/api/stream/upcoming")).json()["items"]
        tail_head = up_after[: CONCURRENT_EXPORT_ITERS + EXPECTED_TWO]
        assert all(it["file_path"] != target for it in tail_head)
        st = (await client.get("/api/status")).json()
        assert "current_hotness" in st and "current_like_count" in st
        await svc.resolver.shutdown()
