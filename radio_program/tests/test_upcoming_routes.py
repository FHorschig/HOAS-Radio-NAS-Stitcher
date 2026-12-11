import asyncio
from datetime import datetime
from pathlib import Path

import httpx

from app.cast import CastManager
from app.db import Database
from app.engine import EngineDeps, EngineOptions, StreamEngine
from app.main import create_ingress_app, create_stream_app
from app.models import ProgramSlotInput
from app.pcm import CHUNK_BYTES
from app.routes.deps import AppServices
from app.sources import SourceResolver
from app.sources_media import ProbeResult
from tests.helpers import (
    BERLIN_TZ,
    HTTP_CONFLICT,
    HTTP_NOT_FOUND,
    HTTP_OK,
    FakeProcess,
    berlin_dt,
    make_test_config,
    update_program_slots,
)

LIMIT_30 = 30
TRACK_DUR = 120.0
ZERO = 0
SLOT_START_MIN = 10 * 60 + 10
SLOT_END_MIN = 10 * 60 + 25
PCM_CHUNK = b"\x01\x00\x02\x00" * (CHUNK_BYTES // 4)
PROMOTE_INDEX = 2
POLL_MAX_ITERS = 50
POLL_STEP_SEC = 0.002


class _EmptyCast:
    """Minimal no-op Cast backend stub for upcoming route tests."""

    kind = "unavailable"

    async def list_devices(self, _u: str) -> list:
        """Return no devices."""
        return []

    async def discover(self, _u: str) -> list:
        """Return no discovered devices."""
        return []

    async def play(self, _d: str, _u: str, _t: str) -> None:
        """Ignore play command."""

    async def stop(self, _d: str) -> None:
        """Ignore stop command."""

    async def shutdown(self) -> None:
        """Ignore shutdown."""


def _seed_four_tracks(tmp_path: Path) -> Path:
    """Create temporary media directory with four audio files."""
    media = tmp_path / "media"
    media.mkdir(exist_ok=True)
    for name in ("s1.mp3", "s2.mp3", "s3.mp3", "s4.mp3"):
        (media / name).write_bytes(b"mp3")
    return media


def _build_services(
    tmp_path: Path,
    client: httpx.AsyncClient,
    spawns: list[int],
    now: datetime | None = None,
) -> AppServices:
    """Build isolated AppServices with four NAS MP3s and fake FFmpeg."""
    media = _seed_four_tracks(tmp_path)
    cfg = make_test_config(tmp_path, media)
    db = Database(cfg.db_path)

    async def fake_probe(_t: str, _to: float, _h: bool) -> ProbeResult:
        return ProbeResult(ok=True, duration_sec=TRACK_DUR)

    async def fake_spawn(_cmd: list[str], need_stdin: bool) -> FakeProcess:
        spawns.append(1)
        proc = FakeProcess(stall=True, is_encoder=need_stdin)
        if not need_stdin:
            proc.push_pcm(PCM_CHUNK)
        return proc

    resolver = SourceResolver(media, BERLIN_TZ, client, probe_fn=fake_probe)
    fixed_now = now or berlin_dt(2026, 3, 2, 10, 0)
    opts = EngineOptions(
        subprocess_factory=fake_spawn, now_fn=lambda: fixed_now
    )
    deps = EngineDeps(
        db, resolver, BERLIN_TZ, cfg.timezone, cfg.stream_url, opts
    )
    return AppServices(
        cfg,
        BERLIN_TZ,
        db,
        resolver,
        StreamEngine(deps),
        CastManager(cfg.stream_url, _EmptyCast()),  # type: ignore[arg-type]
    )


async def _assert_stream_port_blocks(svc: AppServices) -> None:
    """Verify port 8000 stream app rejects /api/stream/upcoming with 404."""
    stream_tr = httpx.ASGITransport(app=create_stream_app(svc))
    async with httpx.AsyncClient(
        transport=stream_tr, base_url="http://test"
    ) as s_client:
        blocked = await s_client.get("/api/stream/upcoming")
        assert blocked.status_code == HTTP_NOT_FOUND


async def test_upcoming_dormant_accuracy_and_stream_port_security(
    tmp_path: Path,
) -> None:
    """GET /api/stream/upcoming stays dormant; port 8000 blocks endpoint."""
    spawns: list[int] = []
    async with httpx.AsyncClient(
        transport=httpx.MockTransport(lambda _r: httpx.Response(200))
    ) as http_client:
        svc = _build_services(tmp_path, http_client, spawns)
        await _assert_stream_port_blocks(svc)
        ing_tr = httpx.ASGITransport(app=create_ingress_app(svc))
        async with httpx.AsyncClient(
            transport=ing_tr, base_url="http://test"
        ) as client:
            resp = await client.get(f"/api/stream/upcoming?limit={LIMIT_30}")
            assert resp.status_code == HTTP_OK
            body = resp.json()
            assert body["state"] == "dormant" and not spawns
            assert len(body["items"]) == LIMIT_30
            assert body["probing_remaining"] == ZERO
            assert all(not item["duration_estimated"] for item in body["items"])
        await svc.resolver.shutdown()


async def test_upcoming_interactive_mutations_and_live_order(
    tmp_path: Path,
) -> None:
    """Move, remove, reshuffle, and 409 conflict mutate upcoming deck."""
    spawns: list[int] = []
    async with httpx.AsyncClient(
        transport=httpx.MockTransport(lambda _r: httpx.Response(200))
    ) as http_client:
        svc = _build_services(tmp_path, http_client, spawns)
        tr = httpx.ASGITransport(app=create_ingress_app(svc))
        async with httpx.AsyncClient(
            transport=tr, base_url="http://test"
        ) as client:
            promoted_path = await _verify_promote_move(client)
            await _verify_conflict_remove(client)
            await _verify_live_starts_promoted(svc, promoted_path)
            await _verify_remove_and_reshuffle(client)
        await svc.resolver.shutdown()


async def _verify_promote_move(client: httpx.AsyncClient) -> str:
    """Promote item at PROMOTE_INDEX to position 0 and return file_path."""
    first = (await client.get("/api/stream/upcoming")).json()["items"]
    target = first[PROMOTE_INDEX]
    moved = await client.post(
        "/api/stream/upcoming/move",
        json={
            "source_id": target["source_id"],
            "file_path": target["file_path"],
            "from_index": target["deck_index"],
            "to_index": 0,
        },
    )
    assert moved.status_code == HTTP_OK
    assert moved.json()["items"][0]["file_path"] == target["file_path"]
    return str(target["file_path"])


async def _verify_conflict_remove(client: httpx.AsyncClient) -> None:
    """Verify removing an absent track raises 409 queue_item_changed."""
    bad = await client.post(
        "/api/stream/upcoming/remove",
        json={
            "source_id": "nas_default",
            "file_path": "nope.mp3",
            "deck_index": 0,
        },
    )
    assert bad.status_code == HTTP_CONFLICT


async def _verify_live_starts_promoted(
    svc: AppServices,
    expected_path: str,
) -> None:
    """Start stream and verify live playback starts with promoted track."""
    gen = svc.engine.subscribe()
    assert await anext(gen) == b"ID3_FAKE_MP3"
    cur = ""
    for _ in range(POLL_MAX_ITERS):
        cur = (await svc.engine.get_status()).current_file_path or ""
        if cur == expected_path:
            break
        await asyncio.sleep(POLL_STEP_SEC)
    assert cur == expected_path
    await gen.aclose()  # type: ignore[attr-defined]
    await svc.engine.shutdown()


async def _verify_remove_and_reshuffle(client: httpx.AsyncClient) -> None:
    """Verify valid POST /remove shifts item 1 and POST /reshuffle works."""
    before = (await client.get("/api/stream/upcoming")).json()["items"]
    second = before[1]
    expected_next = before[PROMOTE_INDEX]["file_path"]
    removed = await client.post(
        "/api/stream/upcoming/remove",
        json={
            "source_id": second["source_id"],
            "file_path": second["file_path"],
            "deck_index": second["deck_index"],
        },
    )
    assert removed.status_code == HTTP_OK
    assert removed.json()["items"][1]["file_path"] == expected_next
    reshuffled = await client.post("/api/stream/upcoming/reshuffle", json={})
    assert reshuffled.status_code == HTTP_OK
    assert len(reshuffled.json()["items"]) == LIMIT_30


async def test_upcoming_skip_and_restore_future_slots(
    tmp_path: Path,
) -> None:
    """Skipping a future slot hides it and restore-slots brings it back."""
    spawns: list[int] = []
    async with httpx.AsyncClient(
        transport=httpx.MockTransport(lambda _r: httpx.Response(200))
    ) as http_client:
        svc = _build_services(tmp_path, http_client, spawns)
        slot = ProgramSlotInput(
            id="s_br24",
            name="BR24",
            start_minute=SLOT_START_MIN,
            end_minute=SLOT_END_MIN,
            source_ids=["br24_live"],
        )
        update_program_slots(svc.db, slot)
        await _exercise_skip_restore(svc)
        await svc.resolver.shutdown()


async def _exercise_skip_restore(svc: AppServices) -> None:
    """Skip future BR24 slot and verify restore restores it."""
    tr = httpx.ASGITransport(app=create_ingress_app(svc))
    async with httpx.AsyncClient(transport=tr, base_url="http://test") as cli:
        items = (await cli.get("/api/stream/upcoming")).json()["items"]
        hit = next(i for i in items if i["slot_id"] == "s_br24")
        skipped = await cli.post(
            "/api/stream/upcoming/skip-slot",
            json={
                "slot_id": hit["slot_id"],
                "slot_window_start": hit["slot_window_start"],
            },
        )
        s_body = skipped.json()
        assert s_body["skipped_slot_count"] == 1
        assert all(i["slot_id"] != "s_br24" for i in s_body["items"])
        restored = await cli.post("/api/stream/upcoming/restore-slots", json={})
        r_body = restored.json()
        assert r_body["skipped_slot_count"] == ZERO
        assert any(i["slot_id"] == "s_br24" for i in r_body["items"])
