import random

from app.engine_state import TrackDetails, TrackPlan
from app.models import ProgramDetail
from app.projector import (
    ActiveSnapshot,
    ProjectionData,
    ProjectionInput,
    ProjectionRuntime,
    project_upcoming,
)
from app.scheduler import EpisodeInfo
from app.selector import TrackQueueManager
from tests.helpers import berlin_dt, make_slot, make_source

THIRTY = 30
FIVE_ITEMS = 5
SONG_DUR_SEC = 360.0
POD_DUR_SEC = 900.0
SEED_VAL = 9
MIN_HOURLY_START = 0
MIN_HOURLY_END = 5
MIN_POD_START = 8 * 60 + 10
MIN_POD_END = 8 * 60 + 20
MIN_DAILY_START = 9 * 60
MIN_DAILY_END = 9 * 60 + 10
ELAPSED_SEC = 100.0
OPEN_ENDED_COUNT = 1


def _build_mixed_program() -> tuple[ProgramDetail, dict]:
    """Construct program + sources for mixed slot/NAS/podcast tests."""
    nas = make_source("nas", "file", path="")
    hr_rad = make_source("hr_radio", "radio")
    pod = make_source("pod", "podcast", url="https://example.com/feed.xml")
    day_rad = make_source("day_radio", "radio")
    hourly = make_slot(
        "s_hr", MIN_HOURLY_START, MIN_HOURLY_END, ["hr_radio"], True
    )
    pod_slot = make_slot("s_pod", MIN_POD_START, MIN_POD_END, ["pod"])
    daily = make_slot("s_day", MIN_DAILY_START, MIN_DAILY_END, ["day_radio"])
    prog = ProgramDetail(
        id="p1",
        name="Mixed",
        default_source_id="nas",
        fallback_source_id="hr_radio",
        crossfade_ms=500,
        created_at="2026-01-01T00:00:00+00:00",
        updated_at="2026-01-01T00:00:00+00:00",
        slots=[hourly, pod_slot, daily],
    )
    return prog, {s.id: s for s in (nas, hr_rad, pod, day_rad)}


def _assert_mixed_items(items: list) -> None:
    """Verify hourly truncation, podcast overrun, and daily priority."""
    assert items[1].truncated and items[2].slot_id == "s_hr"
    pod_items = [i for i in items if i.slot_id == "s_pod"]
    assert len(pod_items) == 1
    assert pod_items[0].starts_at.startswith("2026-03-02T08:10:00")
    assert (pod_items[0].ends_at or "").startswith("2026-03-02T08:25:00")
    at_nine = [i for i in items if "T09:00:00" in i.starts_at]
    assert at_nine and at_nine[0].slot_id == "s_day"


def test_30_entry_mixed_schedule_projection() -> None:
    """Mixed NAS/hourly/podcast-overrun/daily schedule projects accurately."""
    prog, sources = _build_mixed_program()
    now = berlin_dt(2026, 3, 2, 7, 50)
    picker = TrackQueueManager(random.Random(SEED_VAL))
    files = ["s1.mp3", "s2.mp3", "s3.mp3"]
    ep = EpisodeInfo(
        "g1", "News Ep", "https://example.com/1.mp3", now, POD_DUR_SEC
    )
    data = ProjectionData(
        sources=sources,
        peeked_decks={"nas": picker.peek(("p1", "nas"), files, THIRTY)},
        durations={f: SONG_DUR_SEC for f in files},
        episodes_by_source={"pod": [ep]},
        played_guids={},
    )
    cur, items = project_upcoming(
        ProjectionInput(
            prog, picker, data, ProjectionRuntime(now, THIRTY, set())
        )
    )
    assert cur is None and len(items) == THIRTY
    _assert_mixed_items(items)


def _simple_data() -> tuple[ProgramDetail, TrackQueueManager, ProjectionData]:
    """Create basic 2-track program + ProjectionData fixture."""
    nas = make_source("nas", "file", path="")
    rad = make_source("rad", "radio")
    prog = ProgramDetail(
        id="p1",
        name="Simple",
        default_source_id="nas",
        fallback_source_id="rad",
        crossfade_ms=500,
        created_at="2026-01-01T00:00:00+00:00",
        updated_at="2026-01-01T00:00:00+00:00",
        slots=[],
    )
    picker = TrackQueueManager(random.Random(SEED_VAL))
    data = ProjectionData(
        {"nas": nas, "rad": rad},
        {"nas": picker.peek(("p1", "nas"), ["a.mp3", "b.mp3"], THIRTY)},
        {"a.mp3": SONG_DUR_SEC, "b.mp3": SONG_DUR_SEC},
        {},
        {},
    )
    return prog, picker, data


def test_active_snapshot_projection_timing() -> None:
    """Active playback sets current entry and starts item 0 at its end."""
    prog, picker, data = _simple_data()
    now = berlin_dt(2026, 3, 2, 10, 0)
    plan = TrackPlan(
        data.sources["nas"],
        "/a.mp3",
        False,
        "a",
        TrackDetails(file_path="a.mp3"),
    )
    snap = ActiveSnapshot(plan, ELAPSED_SEC, SONG_DUR_SEC)
    rt = ProjectionRuntime(now, FIVE_ITEMS, set(), snap)
    cur, items = project_upcoming(ProjectionInput(prog, picker, data, rt))
    assert cur is not None and cur.is_current
    assert items[0].starts_at == cur.ends_at


def test_open_ended_radio_projection() -> None:
    """Open-ended live radio default returns one endless entry without loop."""
    prog, picker, data = _simple_data()
    now = berlin_dt(2026, 3, 2, 10, 0)
    radio_prog = prog.model_copy(update={"default_source_id": "rad"})
    cur, items = project_upcoming(
        ProjectionInput(
            radio_prog, picker, data, ProjectionRuntime(now, THIRTY, set())
        )
    )
    assert cur is None and len(items) == OPEN_ENDED_COUNT
    assert items[0].ends_at is None


def test_third_fallback_when_first_two_empty() -> None:
    """When default and first fallback are empty, projection uses 3rd."""
    prog, picker, data = _simple_data()
    empty_pod = make_source("pod", "podcast", url="https://ex.com/feed.xml")
    data.sources["pod"] = empty_pod
    data.peeked_decks["nas"] = []
    cascade_prog = prog.model_copy(
        update={
            "default_source_id": "nas",
            "fallback_source_id": "pod",
            "source_ids": ["nas", "pod", "rad"],
        }
    )
    now = berlin_dt(2026, 3, 2, 10, 0)
    cur, items = project_upcoming(
        ProjectionInput(
            cascade_prog, picker, data, ProjectionRuntime(now, THIRTY, set())
        )
    )
    assert cur is None and len(items) == OPEN_ENDED_COUNT
    assert items[0].source_id == "rad" and items[0].on_fallback is True
