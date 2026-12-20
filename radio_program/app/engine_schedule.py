from datetime import datetime

from app.core_bridge import is_radio_content_playable
from app.engine_state import ActivePlayback
from app.models import ProgramDetail, Source
from app.models_api import FadeSettingsPayload
from app.scheduler import SlotMatch, active_slot_matches


def is_overrunning_podcast(
    active: ActivePlayback,
    now: datetime,
    mono_now: float,
    overrun_cap_sec: float,
) -> bool:
    """Return True if a podcast slot is actively overrunning within cap."""
    match = active.plan.details.slot_match
    if (
        match is None
        or active.plan.details.on_fallback
        or active.plan.source.type != "podcast"
    ):
        return False
    if not match.slot.end_on_episode_conclude or now < match.window_end:
        return False
    if active.trackers.overrun_started_mono is None:
        active.trackers.overrun_started_mono = mono_now
    return (mono_now - active.trackers.overrun_started_mono) < overrun_cap_sec


def _is_timed_radio_active(src: Source | None, now: datetime) -> bool:
    """Return True if src is a Radio Content whose time window is open now."""
    if src is None or src.type != "radio" or src.content_config is None:
        return False
    if src.content_config.radio_window is None:
        return False
    return is_radio_content_playable(src, now)


def _priority_chain(program: ProgramDetail, top: SlotMatch | None) -> list[str]:
    """Return ordered priority source IDs for current schedule context."""
    if top is None:
        return program.effective_source_ids()
    return (
        list(top.slot.source_ids) if top.slot.selection_mode == "queue" else []
    )


def _higher_radio_opened(
    cur_id: str,
    chain: list[str],
    now: datetime,
    radio_ctx: tuple[dict[str, Source], set[str]] | None,
) -> bool:
    """Return True if an earlier timed Radio Content just became playable."""
    if not radio_ctx or not chain:
        return False
    sources, failed = radio_ctx
    limit = chain.index(cur_id) if cur_id in chain else len(chain)
    return any(
        _is_timed_radio_active(sources.get(sid), now)
        for sid in chain[:limit]
        if sid not in failed
    )


def _slot_changed(
    cur_match: SlotMatch,
    top: SlotMatch | None,
    now: datetime,
    skipped: set[tuple[str, str]],
) -> bool:
    """Return True if slot ended, was skipped, or yielded to higher."""
    if now >= cur_match.window_end or cur_match.instance_key in skipped:
        return True
    return top is not None and top.instance_key != cur_match.instance_key


def _slot_or_radio_switch(
    active: ActivePlayback,
    program: ProgramDetail,
    now: datetime,
    skipped: set[tuple[str, str]],
    radio_ctx: tuple[dict[str, Source], set[str]] | None,
) -> bool:
    """Return True if slot boundary or timed radio window requires switch."""
    matches = active_slot_matches(program.slots, now, skipped)
    top = matches[0] if matches else None
    cur_match = active.plan.details.slot_match
    if (cur_match is None and top is not None) or (
        cur_match is not None and _slot_changed(cur_match, top, now, skipped)
    ):
        return True
    if not is_radio_content_playable(active.plan.source, now):
        return True
    return _higher_radio_opened(
        active.plan.source.id, _priority_chain(program, top), now, radio_ctx
    )


def needs_schedule_switch(
    active: ActivePlayback,
    program: ProgramDetail,
    now: datetime,
    skipped: set[tuple[str, str]],
    radio_ctx: tuple[dict[str, Source], set[str]] | None = None,
) -> bool:
    """Return True if schedule or Radio Content window requires switching."""
    if active.program_id != program.id:
        return True
    if active.plan.details.is_manual:
        return False
    return _slot_or_radio_switch(active, program, now, skipped, radio_ctx)


def should_preempt_radio_for_manual(
    active: ActivePlayback,
    has_manual: bool,
    prewarm_mode: bool = False,
) -> bool:
    """Return True when live radio should yield immediately to manual queue."""
    return (
        not prewarm_mode and active.plan.source.type == "radio" and has_manual
    )


def resolve_crossfade_ms(
    old: ActivePlayback | None,
    new_source: Source,
    fade: FadeSettingsPayload,
) -> int:
    """Return effective crossfade duration; podcasts never fade."""
    if (
        old is None
        or old.plan.source.type == "podcast"
        or new_source.type == "podcast"
    ):
        return 0
    old_src = old.plan.source
    if (
        old_src.type == "file"
        and new_source.type == "file"
        and old_src.id == new_source.id
    ):
        return fade.same_source_crossfade_ms
    return fade.crossfade_ms
