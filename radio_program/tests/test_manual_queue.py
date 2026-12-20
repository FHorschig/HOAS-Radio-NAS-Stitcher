from collections.abc import AsyncIterator, Callable
from contextlib import asynccontextmanager
from datetime import datetime, timezone
from pathlib import Path
from types import SimpleNamespace

import httpx

from app import engine_switch
from app.cast import CastManager
from app.db import Database
from app.engine import EngineDeps, EngineOptions, StreamEngine
from app.engine_proc import InputWorker
from app.engine_schedule import should_preempt_radio_for_manual
from app.engine_state import (
    ActivePlayback,
    ManualQueueItem,
    TrackDetails,
    TrackPlan,
)
from app.engine_wiring import run_ctrl_step
from app.main import create_ingress_app
from app.manual_catalog import enqueue_manual_upcoming
from app.media_roots import MediaRoots
from app.models import (
    ProgramCreate,
    ProgramSlot,
    ProgramUpdate,
    Source,
    SourcePayload,
)
from app.models_upcoming import QueueManualAddRequest
from app.pcm import CHUNK_BYTES
from app.routes.deps import AppServices
from app.scheduler import EpisodeInfo, SlotMatch
from app.sources import SourceResolver
from app.sources_media import ProbeResult
from tests.helpers import (
    BERLIN_TZ,
    HTTP_BAD_REQUEST,
    FakeProcess,
    berlin_dt,
    make_source,
    make_test_config,
)
from tests.test_startup_prewarm import (
    _engine_ctx,
    _wait_async,
    _wait_until,
)
from tests.test_upcoming_routes import (
    HTTP_CONFLICT,
    HTTP_OK,
    _build_services,
    _EmptyCast,
)

MAX_MANUAL = 5
_RADIO_PCM = b"\x01\x00" * (CHUNK_BYTES // 2)
_FILE_PCM = b"\x02\x00" * (CHUNK_BYTES // 2)
_MP3_SYNC = b"\xff\xfb\x90\x00" + (b"a" * 413)
_EXP_TWO = 2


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
    """Build synthetic active podcast slot with soft_end=True."""
    slot = ProgramSlot(
        id="s_pod",
        name="Pod",
        start_minute=480,
        end_minute=510,
        soft_end=True,
        source_fill_modes={pod.id: "end_early"},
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


def _seed_multi_roots(tmp_path: Path) -> MediaRoots:
    """Create two aliased media roots with audio tracks for scope tests."""
    dir_a, dir_b = tmp_path / "ra", tmp_path / "rb"
    (dir_a / "rock").mkdir(parents=True)
    dir_b.mkdir(parents=True)
    (dir_a / "s1.mp3").write_bytes(b"mp3")
    (dir_a / "rock" / "jam.mp3").write_bytes(b"mp3")
    (dir_b / "s2.mp3").write_bytes(b"mp3")
    return MediaRoots.from_env(f"a={dir_a}:b={dir_b}")


@asynccontextmanager
async def _multi_root_client(
    tmp_path: Path, transport: httpx.MockTransport | None = None
) -> AsyncIterator[tuple[AppServices, httpx.AsyncClient]]:
    """Yield multi-root (AppServices, AsyncClient) with clean teardown."""
    roots = _seed_multi_roots(tmp_path)
    cfg = make_test_config(tmp_path, roots.primary)
    db = Database(cfg.db_path)

    async def _probe(_t: str, _to: float, _h: bool) -> ProbeResult:
        return ProbeResult(ok=True, duration_sec=60.0)

    async with httpx.AsyncClient(
        transport=transport or _mock_transport()
    ) as http_client:
        res = SourceResolver(roots, BERLIN_TZ, http_client, probe_fn=_probe)
        opts = EngineOptions(now_fn=lambda: berlin_dt(2026, 3, 2, 10, 0))
        deps = EngineDeps(db, res, BERLIN_TZ, cfg.timezone, None, opts)
        svc = AppServices(
            cfg,
            BERLIN_TZ,
            db,
            res,
            StreamEngine(deps),
            CastManager(cfg.stream_url, _EmptyCast()),  # type: ignore[arg-type]
        )
        app_tr = httpx.ASGITransport(app=create_ingress_app(svc))
        try:
            async with httpx.AsyncClient(
                transport=app_tr, base_url="http://multi-test"
            ) as client:
                yield svc, client
        finally:
            await svc.engine.shutdown()
            await svc.resolver.shutdown()


async def test_manual_queue_multi_root_media_dir_scope(tmp_path: Path) -> None:
    """Multi-root nas_default & alias folder sources pass scope checks."""
    async with _multi_root_client(tmp_path) as (svc, client):
        src_a = svc.db.create_source(
            SourcePayload(name="A", type="file", path="a")
        )
        src_r = svc.db.create_source(
            SourcePayload(name="Rock", type="file", path="a/rock")
        )
        for sid, fp in [(src_a.id, "b/s2.mp3"), (src_r.id, "a/s1.mp3")]:
            bad = await _add_manual(client, {"source_id": sid, "file_path": fp})
            assert bad.status_code == HTTP_BAD_REQUEST
        ok_cases = [
            ("nas_default", "a/s1.mp3"),
            ("nas_default", "b/s2.mp3"),
            (src_a.id, "a/s1.mp3"),
            (src_a.id, "a/rock/jam.mp3"),
            (src_r.id, "a/rock/jam.mp3"),
        ]
        for sid, fp in ok_cases:
            assert (
                await _add_manual(client, {"source_id": sid, "file_path": fp})
            ).status_code == HTTP_OK


def _mount_synthetic_active(
    svc: AppServices, source: Source, det: TrackDetails, title: str
) -> str:
    """Mount synthetic active playback item on engine controller."""
    prog = svc.db.get_active_program()
    target = det.file_path or (det.episode.url if det.episode else "")
    plan = TrackPlan(source, target, source.type != "file", title, det)
    act = ActivePlayback(
        prog.id, plan, _make_active_radio(prog.id, source).worker, 0.0
    )
    svc.engine._ctrl.active = act  # pylint: disable=protected-access
    svc.engine._ctrl.state = "playing"  # pylint: disable=protected-access
    return prog.id


async def test_skip_song_on_manual_podcast_marks_played_and_switches(
    tmp_path: Path,
) -> None:
    """skip_song on manual podcast episode records played & plays next."""
    async with _manual_client(tmp_path) as (svc, client):
        await _add_manual(
            client, {"source_id": "nas_default", "file_path": "s1.mp3"}
        )
        pod = svc.db.get_source("ard_0630")
        assert pod is not None
        ep = EpisodeInfo("ep-skip", "Skip", "https://ex.com/s.mp3", None)
        pid = _mount_synthetic_active(
            svc, pod, TrackDetails(episode=ep, is_manual=True), ep.title
        )
        res = await client.post("/api/stream/skip-song")
        assert res.status_code == HTTP_OK
        assert "ep-skip" in svc.db.history.get_played_guids(pid, pod.id)
        act = svc.engine._ctrl.active  # pylint: disable=protected-access
        assert act is not None and act.plan.details.file_path == "s1.mp3"


async def test_skip_regular_song_pops_first_manual_keeping_second(
    tmp_path: Path,
) -> None:
    """skip_song on regular music plays 1st manual and preserves 2nd."""
    async with _manual_client(tmp_path) as (svc, client):
        for fp in ("s1.mp3", "s2.mp3"):
            await _add_manual(
                client, {"source_id": "nas_default", "file_path": fp}
            )
        nas = svc.db.get_source("nas_default")
        assert nas is not None
        pid = _mount_synthetic_active(
            svc, nas, TrackDetails(file_path="s3.mp3", is_manual=False), "s3"
        )
        assert (
            await client.post("/api/stream/skip-song")
        ).status_code == HTTP_OK
        act = svc.engine._ctrl.active  # pylint: disable=protected-access
        assert act is not None and act.plan.details.file_path == "s1.mp3"
        rest = svc.engine._ctrl.runtime.manual_queue_for(pid)  # pylint: disable=protected-access
        assert [m.file_path for m in rest] == ["s2.mp3"]


async def test_enqueue_during_rss_fetch_uses_new_active_program(
    tmp_path: Path,
) -> None:
    """Active program change mid-RSS fetch queues into new active program."""
    holder: list[tuple[AppServices, str]] = []

    def handler(_req: httpx.Request) -> httpx.Response:
        if holder:
            svc_ref, new_pid = holder[0]
            svc_ref.db.set_active_program_id(new_pid)
        return httpx.Response(200, text=_fake_rss_xml())

    async with _multi_root_client(tmp_path, httpx.MockTransport(handler)) as (
        svc,
        client,
    ):
        p2 = svc.db.create_program(
            ProgramCreate(name="Evening", source_ids=["nas_default"])
        )
        holder.append((svc, p2.id))
        res = await _add_manual(
            client, {"source_id": "ard_0630", "episode_guid": "ep-morning-1"}
        )
        assert res.status_code == HTTP_OK
        rt = svc.engine._ctrl.runtime  # pylint: disable=protected-access
        assert len(rt.manual_queue_for(p2.id)) == 1
        assert not rt.manual_queue_for("standardprogramm")


async def test_delete_program_prunes_runtime_manual_and_skips(
    tmp_path: Path,
) -> None:
    """DELETE /api/programs/{id} clears runtime manual_queue and skipped."""
    async with _manual_client(tmp_path) as (svc, client):
        p2 = svc.db.create_program(
            ProgramCreate(name="Temp", source_ids=["nas_default"])
        )
        svc.db.set_active_program_id(p2.id)
        await _add_manual(
            client, {"source_id": "nas_default", "file_path": "s1.mp3"}
        )
        rt = svc.engine._ctrl.runtime  # pylint: disable=protected-access
        rt.skipped_for(p2.id).add(("s1", "2026-04-06T08:00"))
        res = await client.delete(f"/api/programs/{p2.id}")
        assert res.status_code == HTTP_OK
        assert p2.id not in rt.manual_queue
        assert p2.id not in rt.skipped_slots


def _pcm_proc(chunk: bytes, count: int) -> FakeProcess:
    """Create open stalled FakeProcess preloaded with repeated PCM chunks."""
    proc = FakeProcess(stall=True)
    for _ in range(count):
        proc.push_pcm(chunk)
    return proc


def _set_program_sources(db: Database, source_ids: list[str]) -> str:
    """Replace active program source chain and return program ID."""
    prog = db.get_active_program()
    db.update_program(
        prog.id,
        ProgramUpdate(name=prog.name, source_ids=source_ids, crossfade_ms=500),
    )
    return prog.id


def _has_aligned_chunk(buf: bytearray, target: bytes) -> bool:
    """Return True if target appears at a CHUNK_BYTES boundary in buf."""
    return any(
        buf[pos : pos + CHUNK_BYTES] == target
        for pos in range(0, len(buf), CHUNK_BYTES)
    )


def _active_of_type(src_type: str) -> ActivePlayback:
    """Build minimal ActivePlayback for the requested source type."""
    return _make_active_radio("p1", make_source(f"s_{src_type}", src_type))


def test_should_preempt_radio_for_manual_policy() -> None:
    """Pure predicate matches only non-prewarm live radio with manual item."""
    radio = _active_of_type("radio")
    nas = _active_of_type("file")
    pod = _active_of_type("podcast")
    assert should_preempt_radio_for_manual(radio, True, False) is True
    assert should_preempt_radio_for_manual(radio, False, False) is False
    assert should_preempt_radio_for_manual(radio, True, True) is False
    assert should_preempt_radio_for_manual(nas, True, False) is False
    assert should_preempt_radio_for_manual(pod, True, False) is False


async def _wait_status_source(
    engine: StreamEngine, source_id: str, state: str = "playing"
) -> None:
    """Poll engine status until state and active_source_id match."""

    async def _pred() -> bool:
        st = await engine.get_status()
        return st.state == state and st.active_source_id == source_id

    await _wait_async(_pred)


def _make_radio_or_file_dec(
    file_procs: list[FakeProcess] | None = None,
    count: int = 60,
) -> Callable[[list[str]], FakeProcess]:
    """Return fake decoder factory producing distinct radio vs file PCM."""

    def _dec(cmd: list[str]) -> FakeProcess:
        if "http" in " ".join(cmd):
            return _pcm_proc(_RADIO_PCM, count)
        proc = _pcm_proc(_FILE_PCM, 20 if file_procs is not None else count)
        if file_procs is not None:
            file_procs.append(proc)
        return proc

    return _dec


async def _start_live_radio(env: object) -> tuple[object, object]:
    """Subscribe to live radio and wait for aligned radio PCM output."""
    engine = env.engine  # type: ignore[attr-defined]
    sub = engine.subscribe()
    await anext(sub)
    await _wait_status_source(engine, "br3_live")
    enc = env.encoders[0].stdin  # type: ignore[attr-defined]
    assert enc is not None
    await _wait_until(lambda: _has_aligned_chunk(enc.written, _RADIO_PCM))
    return sub, enc


async def _assert_live_radio_preempt_and_return(
    env: object,
    file_procs: list[FakeProcess],
) -> None:
    """Subscribe live radio, enqueue song, assert PCM handoff and return."""
    engine = env.engine  # type: ignore[attr-defined]
    sub, enc = await _start_live_radio(env)
    req = QueueManualAddRequest(source_id="nas_default", file_path="a.mp3")
    up = await enqueue_manual_upcoming(engine.upcoming, req)
    assert up.current is not None and up.current.is_manual
    assert up.current.file_path == "a.mp3"
    assert not any(it.is_manual for it in up.items)
    await _wait_until(
        lambda: (
            env.decoders[0].terminated  # type: ignore[attr-defined]
            and _has_aligned_chunk(enc.written, _FILE_PCM)  # type: ignore[attr-defined]
        )
    )
    file_procs[0].finish(0)
    await _wait_status_source(engine, "br3_live")
    await sub.aclose()  # type: ignore[attr-defined]


async def test_live_engine_queue_now_preempts_radio_audio_and_returns_to_radio(
    tmp_path: Path,
) -> None:
    """Queue Now preempts live radio PCM, plays song, then resumes radio."""
    file_procs: list[FakeProcess] = []
    dec = _make_radio_or_file_dec(file_procs)
    async with _engine_ctx(tmp_path, dec, burst=3) as env:
        _set_program_sources(env.db, ["br3_live", "nas_default"])
        await _assert_live_radio_preempt_and_return(env, file_procs)


async def _seed_preroll(engine: StreamEngine, enc_proc: FakeProcess) -> None:
    """Enable preroll and feed valid MP3 sync frames into fake encoder."""
    enc = engine._encoder  # pylint: disable=protected-access
    enc.set_preroll_enabled(True)
    enc_proc.push_pcm(_MP3_SYNC * _EXP_TWO)
    await _wait_until(lambda: enc.preroll_bytes > 0)


def _mount_live_radio_with_manual(
    db: Database,
    ctrl: object,
    pid: str,
) -> None:
    """Mount live radio worker and append a manual item without preemption."""
    radio = db.get_source("br3_live")
    nas = db.get_source("nas_default")
    assert radio is not None and nas is not None
    worker = InputWorker(_pcm_proc(_RADIO_PCM, 40), True)
    plan = TrackPlan(radio, radio.url or "", True, radio.name)
    ctrl.active = ActivePlayback(pid, plan, worker, 0.0)  # type: ignore[attr-defined]
    ctrl.state = "playing"  # type: ignore[attr-defined]
    ctrl.runtime.manual_queue_for(pid).append(  # type: ignore[attr-defined]
        ManualQueueItem("m1", nas, "a", file_path="a.mp3")
    )


async def _step_live_radio_with_manual(env: object, pid: str) -> None:
    """Start encoder, mount live radio with manual item, and run one step."""
    engine = env.engine  # type: ignore[attr-defined]
    enc = engine._encoder  # pylint: disable=protected-access
    await enc.ensure_started()
    await _seed_preroll(engine, env.encoders[0])  # type: ignore[attr-defined]
    _mount_live_radio_with_manual(env.db, engine._ctrl, pid)  # type: ignore[attr-defined]  # pylint: disable=protected-access
    await run_ctrl_step(engine._pctx, engine._tasks.lock)  # pylint: disable=protected-access


async def test_ctrl_step_preempts_live_radio_when_manual_queue_populated(
    tmp_path: Path,
) -> None:
    """run_ctrl_step preempts live radio if manual_queue is non-empty."""
    dec = _make_radio_or_file_dec(count=40)
    async with _engine_ctx(tmp_path, dec, burst=3) as env:
        pid = _set_program_sources(env.db, ["br3_live"])
        await _step_live_radio_with_manual(env, pid)
        ctrl = env.engine._ctrl  # pylint: disable=protected-access
        enc = env.engine._encoder  # pylint: disable=protected-access
        assert ctrl.active is not None and ctrl.active.plan.details.is_manual
        assert ctrl.active.plan.details.file_path == "a.mp3"
        assert not ctrl.runtime.manual_queue_for(pid)
        assert enc.preroll_bytes == 0


def _mount_fallback_nas(
    db: Database,
    media: Path,
    ctrl: object,
    pid: str,
) -> None:
    """Mount active NAS fallback track while br3_live is marked failed."""
    nas = db.get_source("nas_default")
    assert nas is not None
    det = TrackDetails(file_path="a.mp3", on_fallback=True)
    fb_plan = TrackPlan(nas, str(media / "a.mp3"), False, "a", det)
    worker = InputWorker(_pcm_proc(_FILE_PCM, 20), False)
    ctrl.active = ActivePlayback(pid, fb_plan, worker, 0.0)  # type: ignore[attr-defined]
    ctrl.state = "playing"  # type: ignore[attr-defined]
    ctrl.runtime.failed_sources.add("br3_live")  # type: ignore[attr-defined]


async def _mount_and_queue_fallback(env: object, pid: str) -> None:
    """Mount NAS fallback and enqueue b.mp3 without preempting fallback."""
    ctrl = env.engine._ctrl  # type: ignore[attr-defined]  # pylint: disable=protected-access
    _mount_fallback_nas(env.db, env.media, ctrl, pid)  # type: ignore[attr-defined]
    req = QueueManualAddRequest(source_id="nas_default", file_path="b.mp3")
    await enqueue_manual_upcoming(env.engine.upcoming, req)  # type: ignore[attr-defined]
    assert ctrl.active is not None
    assert ctrl.active.plan.details.file_path == "a.mp3"
    assert len(ctrl.runtime.manual_queue_for(pid)) == 1


async def test_fallback_recovery_plays_manual_queue_instead_of_radio(
    tmp_path: Path,
) -> None:
    """Fallback recovery switches to queued manual song instead of radio."""
    async with _engine_ctx(
        tmp_path, lambda _c: _pcm_proc(_FILE_PCM, 20), burst=3
    ) as env:
        pid = _set_program_sources(env.db, ["br3_live", "nas_default"])
        await _mount_and_queue_fallback(env, pid)
        ctrl = env.engine._ctrl  # pylint: disable=protected-access
        await ctrl._retry_recovery(env.db.get_active_program(), 999.0)  # pylint: disable=protected-access
        assert "br3_live" not in ctrl.runtime.failed_sources
        assert ctrl.active is not None and ctrl.active.plan.details.is_manual
        assert ctrl.active.plan.details.file_path == "b.mp3"
        assert not ctrl.runtime.manual_queue_for(pid)
        assert not any("br3" in " ".join(c) for c, _ in env.spawns)


async def _prewarm_radio_ready(env: object) -> None:
    """Prewarm active radio program and seed encoder preroll bytes."""
    engine = env.engine  # type: ignore[attr-defined]
    ctrl = engine._ctrl  # pylint: disable=protected-access
    await engine.prewarm(wait_ready_sec=0.05)
    await _wait_until(
        lambda: (
            ctrl.active is not None
            and ctrl.active.plan.source.id == "br3_live"
            and bool(env.encoders)  # type: ignore[attr-defined]
        )
    )
    await _seed_preroll(engine, env.encoders[0])  # type: ignore[attr-defined]


async def _assert_prewarm_swapped(env: object) -> None:
    """Queue a.mp3 over parked radio; assert swap and preroll clear."""
    engine = env.engine  # type: ignore[attr-defined]
    ctrl = engine._ctrl  # pylint: disable=protected-access
    req = QueueManualAddRequest(source_id="nas_default", file_path="a.mp3")
    up = await enqueue_manual_upcoming(engine.upcoming, req)
    assert ctrl.prewarm_mode is True and up.current is None
    assert up.state == "dormant" and up.items[0].is_manual is True
    assert ctrl.active is not None and ctrl.active.plan.details.is_manual
    await _wait_until(lambda: env.decoders[0].terminated)  # type: ignore[attr-defined]
    preroll = bytes(engine._encoder._preroll)  # pylint: disable=protected-access
    assert _MP3_SYNC not in preroll


async def _assert_promoted_manual(env: object, pid: str) -> None:
    """Subscribe to swapped parked manual track and verify clean promotion."""
    engine = env.engine  # type: ignore[attr-defined]
    ctrl = engine._ctrl  # pylint: disable=protected-access
    sub = engine.subscribe()
    await anext(sub)
    await _wait_status_source(engine, "nas_default")
    assert (await engine.get_status()).current_file_path == "a.mp3"
    assert not ctrl.runtime.manual_queue_for(pid)
    assert len(env.decoders) == _EXP_TWO  # type: ignore[attr-defined]
    await sub.aclose()


async def test_prewarmed_radio_swaps_to_parked_manual_and_promotes_cleanly(
    tmp_path: Path,
) -> None:
    """Queue Now swaps prewarmed radio to parked manual and promotes cleanly."""
    dec = _make_radio_or_file_dec(count=60)
    async with _engine_ctx(tmp_path, dec, burst=3) as env:
        pid = _set_program_sources(env.db, ["br3_live", "nas_default"])
        await _prewarm_radio_ready(env)
        await _assert_prewarm_swapped(env)
        await _assert_promoted_manual(env, pid)
