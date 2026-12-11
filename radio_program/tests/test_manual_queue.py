from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from datetime import datetime, timezone
from pathlib import Path
from types import SimpleNamespace

import httpx

from app import engine_switch
from app.engine_state import ActivePlayback, TrackDetails, TrackPlan
from app.main import create_ingress_app
from app.models import ProgramSlot, ProgramUpdate, Source, SourcePayload
from app.routes.deps import AppServices
from app.scheduler import SlotMatch
from tests.test_upcoming_routes import (
    HTTP_CONFLICT,
    HTTP_OK,
    _build_services,
)

MAX_MANUAL = 5


def _fake_rss_xml() -> str:
    """Return minimal valid RSS XML with one podcast episode."""
    return (
        '<?xml version="1.0" encoding="UTF-8"?>'
        "<rss version='2.0'><channel><title>0630</title>"
        "<item><title>Morning News Special</title>"
        "<guid>ep-morning-1</guid>"
        '<enclosure url="https://example.com/ep1.mp3" type="audio/mpeg"/>'
        "</item></channel></rss>"
    )


def _mock_transport() -> httpx.MockTransport:
    """Return mock HTTP transport serving fake podcast RSS."""
    return httpx.MockTransport(
        lambda _r: httpx.Response(200, text=_fake_rss_xml())
    )


@asynccontextmanager
async def _manual_client(
    tmp_path: Path,
) -> AsyncIterator[tuple[AppServices, httpx.AsyncClient]]:
    """Yield (AppServices, ingress AsyncClient) with clean teardown."""
    spawns: list[int] = []
    async with httpx.AsyncClient(transport=_mock_transport()) as http_client:
        svc = _build_services(tmp_path, http_client, spawns)
        app_tr = httpx.ASGITransport(app=create_ingress_app(svc))
        try:
            async with httpx.AsyncClient(
                transport=app_tr, base_url="http://manual-test"
            ) as client:
                yield svc, client
        finally:
            await svc.engine.shutdown()
            await svc.resolver.shutdown()


async def _add_manual(
    client: httpx.AsyncClient, payload: dict[str, object]
) -> httpx.Response:
    """POST one manual queue item via ingress API."""
    return await client.post("/api/stream/upcoming/manual", json=payload)


async def _assert_catalog_and_cap(client: httpx.AsyncClient) -> list[str]:
    """Verify catalog search, 5-item FIFO enqueue, and 6th-item 409 cap."""
    cat = (await client.get("/api/stream/upcoming/catalog?q=morning")).json()
    assert any(it["episode_guid"] == "ep-morning-1" for it in cat["items"])
    ids: list[str] = []
    for idx in range(1, MAX_MANUAL):
        res = await _add_manual(
            client,
            {"source_id": "nas_default", "file_path": f"s{idx}.mp3"},
        )
        assert res.status_code == HTTP_OK
        ids.append(res.json()["items"][idx - 1]["manual_id"])
    res5 = await _add_manual(
        client, {"source_id": "ard_0630", "episode_guid": "ep-morning-1"}
    )
    assert res5.status_code == HTTP_OK
    assert res5.json()["manual_queue_count"] == MAX_MANUAL
    ids.append(res5.json()["items"][MAX_MANUAL - 1]["manual_id"])
    sixth = await _add_manual(
        client, {"source_id": "nas_default", "file_path": "s1.mp3"}
    )
    assert sixth.status_code == HTTP_CONFLICT
    assert sixth.json()["code"] == "manual_queue_full"
    return ids


async def _assert_reshuffle_and_remove(
    client: httpx.AsyncClient, ids: list[str]
) -> None:
    """Verify reshuffle keeps manual items and remove deletes only one."""
    shuf = await client.post("/api/stream/upcoming/reshuffle", json={})
    assert shuf.status_code == HTTP_OK
    assert shuf.json()["manual_queue_count"] == MAX_MANUAL
    rm = await client.post(
        "/api/stream/upcoming/manual/remove", json={"manual_id": ids[1]}
    )
    assert rm.status_code == HTTP_OK
    body = rm.json()
    assert body["manual_queue_count"] == MAX_MANUAL - 1
    assert [it["manual_id"] for it in body["items"][: MAX_MANUAL - 1]] == [
        ids[0],
        ids[2],
        ids[3],
        ids[4],
    ]


async def test_manual_queue_catalog_fifo_cap_and_remove(tmp_path: Path) -> None:
    """Test cross-source catalog, 5-item cap, reshuffle safety, and removal."""
    async with _manual_client(tmp_path) as (_svc, client):
        ids = await _assert_catalog_and_cap(client)
        await _assert_reshuffle_and_remove(client, ids)


def _make_active_radio(program_id: str, radio: Source) -> ActivePlayback:
    """Construct synthetic active live radio playback for preemption tests."""

    async def _noop_stop() -> None:
        return None

    worker = SimpleNamespace(
        has_pcm=True,
        eof=False,
        clean_eof=False,
        is_drained=True,
        stop=_noop_stop,
        status=SimpleNamespace(stderr_lines=[]),
        proc=SimpleNamespace(returncode=1),
    )
    plan = TrackPlan(radio, radio.url or "", True, radio.name, TrackDetails())
    return ActivePlayback(program_id, plan, worker, 0.0)  # type: ignore[arg-type]


def _activate_live_radio(svc: AppServices) -> None:
    """Switch active program default to radio and mount live radio worker."""
    prog = svc.db.get_active_program()
    svc.db.update_program(
        prog.id,
        ProgramUpdate(
            name=prog.name, source_ids=["br3_live"], crossfade_ms=500
        ),
    )
    radio = svc.db.get_source("br3_live")
    assert radio is not None
    svc.engine._ctrl.active = _make_active_radio(prog.id, radio)  # pylint: disable=protected-access
    svc.engine._ctrl.state = "playing"  # pylint: disable=protected-access


async def test_manual_queue_preempts_live_radio_and_pushes_back(
    tmp_path: Path,
) -> None:
    """Queueing while radio plays starts entry immediately & pushes radio."""
    async with _manual_client(tmp_path) as (svc, client):
        _activate_live_radio(svc)
        res = await _add_manual(
            client, {"source_id": "nas_default", "file_path": "s1.mp3"}
        )
        assert res.status_code == HTTP_OK
        b1 = res.json()
        assert b1["current"]["is_manual"] is True
        assert b1["current"]["file_path"] == "s1.mp3"
        assert b1["items"][0]["source_id"] == "br3_live"
        res2 = await _add_manual(
            client, {"source_id": "nas_default", "file_path": "s2.mp3"}
        )
        b2 = res2.json()
        assert b2["current"]["file_path"] == "s1.mp3"
        assert b2["items"][0]["is_manual"] is True
        assert b2["items"][0]["file_path"] == "s2.mp3"
        assert b2["items"][1]["source_id"] == "br3_live"


async def test_manual_catalog_kind_filter_and_file_validation(
    tmp_path: Path,
) -> None:
    """Verify kind=podcast bypasses file limit and invalid files reject."""
    async with _manual_client(tmp_path) as (svc, client):
        (svc.resolver.media_dir / "notes.txt").write_text("hi")
        (svc.resolver.media_dir / ".hidden.mp3").write_bytes(b"0")
        sub = svc.resolver.media_dir / "rock"
        sub.mkdir()
        (sub / "jam.mp3").write_bytes(b"0")
        sub_src = svc.db.create_source(
            SourcePayload(name="Rock", type="file", path="rock")
        )
        cat = await client.get(
            "/api/stream/upcoming/catalog?kind=podcast&limit=1"
        )
        assert cat.status_code == HTTP_OK
        assert cat.json()["items"][0]["source_type"] == "podcast"
        bad_cases = [
            ("nas_default", "missing.mp3", 404),
            ("nas_default", ".", 404),
            ("nas_default", "notes.txt", 400),
            ("nas_default", ".hidden.mp3", 400),
            (sub_src.id, "s1.mp3", 400),
        ]
        for sid, fp, expected in bad_cases:
            r = await _add_manual(client, {"source_id": sid, "file_path": fp})
            assert r.status_code == expected


def _make_pod_slot_active(
    prog_id: str, pod: Source
) -> tuple[SlotMatch, ActivePlayback]:
    """Build synthetic active podcast slot with end_on_episode_conclude=True."""
    slot = ProgramSlot(
        id="s_pod",
        name="Pod",
        start_minute=480,
        end_minute=510,
        end_on_episode_conclude=True,
        source_ids=[pod.id],
    )
    now = datetime(2026, 4, 6, 8, 5, tzinfo=timezone.utc)
    sm = SlotMatch(slot=slot, window_start=now, window_end=now, is_hourly=False)
    plan = TrackPlan(
        pod,
        "https://example.com/1.mp3",
        True,
        "Ep",
        TrackDetails(slot_match=sm),
    )
    return sm, ActivePlayback(
        prog_id, plan, _make_active_radio(prog_id, pod).worker, 0.0
    )


async def test_manual_eof_completes_podcast_slot_and_failure_isolates(
    tmp_path: Path,
) -> None:
    """Verify EOF marks podcast slot done and manual failure avoids poison."""
    async with _manual_client(tmp_path) as (svc, client):
        await _add_manual(
            client, {"source_id": "nas_default", "file_path": "s1.mp3"}
        )
        ctrl = svc.engine._ctrl  # pylint: disable=protected-access
        deps = ctrl._deps  # pylint: disable=protected-access
        prog = svc.db.get_active_program()
        pod = svc.db.get_source("ard_0630")
        assert pod is not None
        sm, pod_act = _make_pod_slot_active(prog.id, pod)
        out, _ = await engine_switch.resolve_eof_next(
            deps, ctrl.runtime, prog, pod_act
        )
        assert sm.instance_key in ctrl.runtime.skipped_for(prog.id)
        assert out.plan is not None and out.plan.details.is_manual
        man_act = ActivePlayback(
            prog.id, out.plan, _make_active_radio(prog.id, pod).worker, 0.0
        )
        await engine_switch.resolve_failure_next(
            deps, ctrl.runtime, prog, man_act, "decode_failed"
        )
        assert "nas_default" not in ctrl.runtime.failed_sources
