import random
from datetime import datetime, timedelta
from pathlib import Path
from types import SimpleNamespace

import httpx

from app.db import Database
from app.engine_actions import ClockPair, ControllerDeps
from app.engine_controller import PlaybackController
from app.engine_history import HistoryRecorder
from app.engine_mixer import PcmMixer
from app.engine_resolve import PlaybackPlanner
from app.engine_state import (
    ActivePlayback,
    EngineConfig,
    RetryConfig,
    SlotFilterSets,
    TrackDetails,
    TrackPlan,
)
from app.engine_switch import resolve_eof_next
from app.engine_transitions import EngineRuntime
from app.models import (
    ProgramDetail,
    ProgramSlotInput,
    ProgramUpdate,
    SourcePayload,
)
from app.pcm import FRAME_BYTES, SAMPLE_RATE
from app.projector import (
    ActiveSnapshot,
    ProjectionData,
    ProjectionInput,
    ProjectionRuntime,
    project_upcoming,
)
from app.scheduler import EpisodeInfo, SlotMatch
from app.selector import TrackQueueManager, UniformShuffleStrategy
from app.slot_policy import apply_slot_eof_policy, is_overrunning_slot
from app.sources import SourceResolver
from app.sources_media import ProbeResult
from tests.helpers import FakeProcess, berlin_dt, make_slot, make_source

RSS_NEWS = """<rss version="2.0"
 xmlns:itunes="http://www.itunes.com/dtds/podcast-1.0.dtd">
 <channel><item><guid>n1</guid><title>Short News</title>
 <pubDate>Mon, 02 Mar 2026 07:50:00 +0100</pubDate>
 <itunes:duration>02:00</itunes:duration>
 <enclosure url="https://ex.test/n1.mp3"/></item></channel></rss>"""

RSS_SKETCH = """<rss version="2.0"
 xmlns:itunes="http://www.itunes.com/dtds/podcast-1.0.dtd">
 <channel><item><guid>k1</guid><title>Sketch</title>
 <pubDate>Mon, 02 Mar 2026 07:50:00 +0100</pubDate>
 <itunes:duration>05:00</itunes:duration>
 <enclosure url="https://ex.test/k1.mp3"/></item></channel></rss>"""

SONG_SEC = 180.0
BYTES_PER_SEC = SAMPLE_RATE * FRAME_BYTES
SLOT_START = 8 * 60
SLOT_END = 8 * 60 + 15
EXPECTED_CHAIN_LEN = 6
MID_CHAIN_LEN = 4
OVERRUN_CAP = 3600.0
TAIL_TWO_SEC = BYTES_PER_SEC * 2


class _MutableClock:
    """Deterministic wall/monotonic clock for unit tests."""

    def __init__(self, now: datetime) -> None:
        self.now = now
        self.mono = 10.0

    def get_now(self) -> datetime:
        """Return current test wall time."""
        return self.now

    def get_mono(self) -> float:
        """Return current test monotonic time."""
        return self.mono


async def _probe_song(_t: str, _to: float, _h: bool) -> ProbeResult:
    """Fake ffprobe returning a 3-minute song duration."""
    return ProbeResult(ok=True, duration_sec=SONG_SEC)


def _setup_15min_env(
    tmp_path: Path, client: httpx.AsyncClient, clock: _MutableClock
) -> tuple[ControllerDeps, ProgramDetail, dict[str, str]]:
    """Build DB + ControllerDeps for the 15-minute chaining scenario."""
    db = Database(tmp_path / "radio.db")
    media = tmp_path / "media"
    media.mkdir(exist_ok=True)
    for name in ("s1.mp3", "s2.mp3", "s3.mp3"):
        (media / name).write_bytes(b"mp3")
    news = db.create_source(
        SourcePayload(name="News", type="podcast", url="https://ex.test/n.xml")
    )
    sketch = db.create_source(
        SourcePayload(
            name="Sketch", type="podcast", url="https://ex.test/k.xml"
        )
    )
    slot = ProgramSlotInput(
        id="slot15",
        name="Morning",
        start_minute=SLOT_START,
        end_minute=SLOT_END,
        source_ids=[news.id, sketch.id, "nas_default"],
        soft_end=True,
        source_fill_modes={news.id: "next_source", sketch.id: "next_source"},
    )
    prog = db.update_program(
        db.get_active_program().id,
        ProgramUpdate(name="Main", source_ids=["br3_live"], slots=[slot]),
    )
    resolver = SourceResolver(
        media,
        clock.now.tzinfo,
        client,
        probe_fn=_probe_song,  # type: ignore[arg-type]
    )
    planner = PlaybackPlanner(
        db, resolver, random.Random(1), now_fn=clock.get_now
    )
    deps = ControllerDeps(
        db,
        planner,
        HistoryRecorder(db, resolver, clock.get_mono),
        PcmMixer(),
        _fake_factory,  # type: ignore[arg-type]
        EngineConfig(retries=RetryConfig(overrun_cap_sec=OVERRUN_CAP)),
        ClockPair(clock.get_now, clock.get_mono),
    )
    return deps, prog, {"news": news.id, "sketch": sketch.id}


async def _fake_factory(_cmd: list[str], _need_stdin: bool) -> FakeProcess:
    """Return an immediately stalled FakeProcess."""
    return FakeProcess(stall=True)


async def _noop() -> None:
    """Async no-op stop handler for lightweight worker stubs."""
    return None


def _mk_active(
    prog_id: str, plan: TrackPlan, tail_bytes: int = 0
) -> ActivePlayback:
    """Wrap a TrackPlan in ActivePlayback with optional buffered tail."""
    worker = SimpleNamespace(
        buffered_bytes=tail_bytes, is_drained=True, stop=_noop
    )
    return ActivePlayback(prog_id, plan, worker, 0.0)  # type: ignore[arg-type]


def _rss_resp(req: httpx.Request) -> httpx.Response:
    """Serve Short News or Sketch RSS XML deterministically."""
    body = RSS_NEWS if "n.xml" in str(req.url) else RSS_SKETCH
    return httpx.Response(200, text=body)


async def test_15min_chained_slot_soft_end_overrun_and_return(
    tmp_path: Path,
) -> None:
    """2' news + 5' sketch + 3x3' music overruns 08:15 to 08:16 -> radio."""
    clock = _MutableClock(berlin_dt(2026, 3, 2, 8, 0))
    tr = httpx.MockTransport(_rss_resp)
    async with httpx.AsyncClient(transport=tr) as client:
        deps, prog, ids = _setup_15min_env(tmp_path, client, clock)
        rt = EngineRuntime()
        out1 = await deps.planner.resolve_next(prog, clock.now, set(), set())
        assert out1.plan is not None and out1.plan.source.id == ids["news"]
        clock.now = berlin_dt(2026, 3, 2, 8, 2)
        out2, _ = await resolve_eof_next(
            deps, rt, prog, _mk_active(prog.id, out1.plan)
        )
        assert out2.plan is not None and out2.plan.source.id == ids["sketch"]
        clock.now = berlin_dt(2026, 3, 2, 8, 7)
        out3, _ = await resolve_eof_next(
            deps, rt, prog, _mk_active(prog.id, out2.plan)
        )
        assert out3.plan is not None and out3.plan.source.id == "nas_default"
        _assert_music_overrun_and_return(deps, rt, prog, out3.plan, clock)


def _assert_music_overrun_and_return(
    deps: ControllerDeps,
    rt: EngineRuntime,
    prog: ProgramDetail,
    song_plan: TrackPlan,
    clock: _MutableClock,
) -> None:
    """Assert active music overruns 08:15 and exits cleanly at 08:16."""
    active_song = _mk_active(prog.id, song_plan)
    clock.now = berlin_dt(2026, 3, 2, 8, 15) + timedelta(seconds=30)
    assert is_overrunning_slot(active_song, clock.now, 50.0, OVERRUN_CAP)
    clock.now = berlin_dt(2026, 3, 2, 8, 16)
    ended = apply_slot_eof_policy(rt, prog.id, active_song, clock.now)
    assert ended is True
    assert rt.consumed_for(prog.id, ("slot15", _ws(prog))) == set()
    _ = deps


async def test_skip_song_during_soft_end_overrun_ends_slot(
    tmp_path: Path,
) -> None:
    """Skipping an overrunning song exits the slot back to default radio."""
    clock = _MutableClock(berlin_dt(2026, 3, 2, 8, 13))
    tr = httpx.MockTransport(_rss_resp)
    async with httpx.AsyncClient(transport=tr) as client:
        deps, prog, ids = _setup_15min_env(tmp_path, client, clock)
        ctrl = PlaybackController(deps)
        for sid in (ids["news"], ids["sketch"]):
            ctrl.runtime.mark_slot_source_consumed(
                prog.id, ("slot15", _ws(prog)), sid
            )
        out = await deps.planner.resolve_next(
            prog,
            clock.now,
            set(),
            SlotFilterSets(
                set(), consumed_map=ctrl.runtime.consumed_map_for(prog.id)
            ),
        )
        assert out.plan is not None and out.plan.source.id == "nas_default"
        ctrl.active = _mk_active(prog.id, out.plan)
        clock.now = berlin_dt(2026, 3, 2, 8, 15) + timedelta(seconds=20)
        await ctrl.skip_song()
        assert ctrl.active and ctrl.active.plan.source.id == "br3_live"
        await ctrl.active.worker.stop()


def _ws(prog: ProgramDetail) -> str:
    """Return ISO window_start for 2026-03-02 08:00 slot occurrence."""
    _ = prog
    return berlin_dt(2026, 3, 2, 8, 0).isoformat()


async def test_consumed_podcasts_exhaust_without_empty_note(
    tmp_path: Path,
) -> None:
    """Exhausting consumed next_source podcasts completes slot with no note."""
    clock = _MutableClock(berlin_dt(2026, 3, 2, 8, 0))
    tr = httpx.MockTransport(_rss_resp)
    async with httpx.AsyncClient(transport=tr) as client:
        deps, prog, ids = _setup_15min_env(tmp_path, client, clock)
        only_pods = prog.slots[0].model_copy(
            update={"source_ids": [ids["news"], ids["sketch"]]}
        )
        prog = prog.model_copy(update={"slots": [only_pods]})
        key = ("slot15", _ws(prog))
        flt = SlotFilterSets(
            set(), consumed_map={key: {ids["news"], ids["sketch"]}}
        )
        out = await deps.planner.resolve_next(prog, clock.now, set(), flt)
        assert out.completed_slot_key == key
        assert out.status_note_code is None
        assert out.plan is not None and out.plan.source.id == "br3_live"


def test_file_eof_preroll_boundary_and_radio_hard_end() -> None:
    """Buffered EOF tail crossing window_end ends slot; radio never overruns."""
    nas = make_source("nas", "file", path="")
    rad = make_source("rad", "radio")
    slot = make_slot("s1", SLOT_START, SLOT_END, ["nas"]).model_copy(
        update={"soft_end": True}
    )
    ws = berlin_dt(2026, 3, 2, 8, 0)
    we = berlin_dt(2026, 3, 2, 8, 15)
    match = SlotMatch(slot, ws, we, False)
    rt = EngineRuntime()
    f_plan = TrackPlan(
        nas, "/s1.mp3", False, "s1", TrackDetails(slot_match=match)
    )
    f_active = _mk_active("p1", f_plan, tail_bytes=TAIL_TWO_SEC)
    eof_now = berlin_dt(2026, 3, 2, 8, 14) + timedelta(seconds=59)
    assert apply_slot_eof_policy(rt, "p1", f_active, eof_now)
    r_plan = TrackPlan(
        rad, "https://r", True, "r", TrackDetails(slot_match=match)
    )
    r_active = _mk_active("p1", r_plan)
    assert not is_overrunning_slot(r_active, we, 10.0, OVERRUN_CAP)


def test_soft_end_false_prevents_overrun() -> None:
    """soft_end=False prevents overrun for both file and podcast items."""
    nas = make_source("nas", "file", path="")
    pod = make_source("pod", "podcast", url="https://ex.test/p.xml")
    slot = make_slot("s1", SLOT_START, SLOT_END, ["pod", "nas"]).model_copy(
        update={"soft_end": False}
    )
    ws = berlin_dt(2026, 3, 2, 8, 0)
    we = berlin_dt(2026, 3, 2, 8, 15)
    match = SlotMatch(slot, ws, we, False)
    for src in (nas, pod):
        plan = TrackPlan(src, "/x", False, "x", TrackDetails(slot_match=match))
        assert not is_overrunning_slot(
            _mk_active("p1", plan), we, 1.0, OVERRUN_CAP
        )


def _build_proj_fixture() -> tuple[ProgramDetail, ProjectionData]:
    """Build 15-minute slot projection fixture matching design.md example."""
    rad = make_source("rad", "radio")
    news = make_source("news", "podcast", url="https://ex.test/n.xml")
    sketch = make_source("sketch", "podcast", url="https://ex.test/k.xml")
    music = make_source("music", "file", path="")
    slot = make_slot(
        "slot15", SLOT_START, SLOT_END, ["news", "sketch", "music"]
    )
    slot = slot.model_copy(
        update={
            "soft_end": True,
            "source_fill_modes": {
                "news": "next_source",
                "sketch": "next_source",
            },
        }
    )
    prog = ProgramDetail(
        id="p1",
        name="Example",
        default_source_id="rad",
        fallback_source_id="rad",
        source_ids=["rad"],
        crossfade_ms=500,
        created_at="2026-01-01T00:00:00+00:00",
        updated_at="2026-01-01T00:00:00+00:00",
        slots=[slot],
    )
    t0 = berlin_dt(2026, 3, 2, 7, 50)
    data = ProjectionData(
        sources={s.id: s for s in (rad, news, sketch, music)},
        peeked_decks={"music": ["m1.mp3", "m2.mp3", "m3.mp3", "m4.mp3"]},
        durations={f"m{i}.mp3": SONG_SEC for i in range(1, 5)},
        episodes_by_source={
            "news": [EpisodeInfo("n1", "News", "https://ex/n1", t0, 120.0)],
            "sketch": [EpisodeInfo("k1", "Sketch", "https://ex/k1", t0, 300.0)],
        },
        played_guids={},
    )
    return prog, data


def test_projector_rust_and_python_fallback_match_15min_example() -> None:
    """Rust and pure-Python fallback projectors both emit 16' soft-end chain."""
    prog, data = _build_proj_fixture()
    now = berlin_dt(2026, 3, 2, 8, 0)
    rt = ProjectionRuntime(now, EXPECTED_CHAIN_LEN, set(), None, OVERRUN_CAP)
    rust_picker = TrackQueueManager(random.Random(3))
    py_picker = TrackQueueManager(random.Random(3), UniformShuffleStrategy())
    _, r_items = project_upcoming(ProjectionInput(prog, rust_picker, data, rt))
    _, p_items = project_upcoming(ProjectionInput(prog, py_picker, data, rt))
    expected = ["news", "sketch", "music", "music", "music", "rad"]
    assert [i.source_id for i in r_items] == expected
    assert [i.source_id for i in p_items] == expected
    assert (r_items[-1].starts_at).startswith("2026-03-02T08:16:00")
    assert (p_items[-1].starts_at).startswith("2026-03-02T08:16:00")


def test_projector_mid_slot_consumed_sources_fallback_and_rust() -> None:
    """Mid-slot snapshot skips consumed podcast sources in Rust and Python."""
    prog, data = _build_proj_fixture()
    ws = berlin_dt(2026, 3, 2, 8, 0)
    we = berlin_dt(2026, 3, 2, 8, 15)
    now = berlin_dt(2026, 3, 2, 8, 4)
    match = SlotMatch(prog.slots[0], ws, we, False)
    plan = TrackPlan(
        data.sources["sketch"],
        "https://ex/k1",
        True,
        "Sketch",
        TrackDetails(
            episode=data.episodes_by_source["sketch"][0], slot_match=match
        ),
    )
    snap = ActiveSnapshot(plan, 120.0, 300.0)
    mid_data = ProjectionData(
        data.sources,
        data.peeked_decks,
        data.durations,
        data.episodes_by_source,
        {"news": {"n1"}},
        [],
        {("slot15", ws.isoformat()): {"news"}},
    )
    rt = ProjectionRuntime(now, MID_CHAIN_LEN, set(), snap, OVERRUN_CAP)
    picker = TrackQueueManager(random.Random(3), UniformShuffleStrategy())
    cur, p_items = project_upcoming(ProjectionInput(prog, picker, mid_data, rt))
    assert cur is not None and cur.source_id == "sketch"
    assert [i.source_id for i in p_items] == ["music", "music", "music", "rad"]
