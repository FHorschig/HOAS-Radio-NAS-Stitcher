from dataclasses import dataclass
from datetime import datetime

from app.content_helpers import history_source_id
from app.engine_state import ActivePlayback, EngineDeps
from app.engine_transitions import RuntimeFeedback
from app.models import Language, ProgramDetail, StreamState
from app.models_api import StatusResponse
from app.models_cache import PodcastCacheKey
from app.vote_bridge import TrackVote


@dataclass(frozen=True)
class ServerMeta:
    """Static and clock metadata for StatusResponse."""

    now: datetime
    timezone: str
    stream_url: str
    language: Language


@dataclass(frozen=True)
class StatusContext:
    """Snapshot of engine metadata needed to build StatusResponse."""

    state: StreamState
    listeners: int
    program: ProgramDetail
    meta: ServerMeta
    active: ActivePlayback | None
    vote_state: TrackVote
    feedback: RuntimeFeedback


@dataclass(frozen=True)
class LiveStatusInput:
    """Live engine state snapshot passed to fetch_live_status."""

    state: StreamState
    listeners: int
    active: ActivePlayback | None
    feedback: RuntimeFeedback
    now: datetime


def build_status_response(ctx: StatusContext) -> StatusResponse:
    """Build exact GET /api/status payload respecting dormancy semantics."""
    if ctx.state == "dormant" or ctx.active is None:
        return _dormant_status(ctx)
    return _active_status(ctx, ctx.active)


def _dormant_status(ctx: StatusContext) -> StatusResponse:
    """Build dormant/starting/error StatusResponse with nulled active fields."""
    fb = ctx.feedback
    return StatusResponse(
        state=ctx.state,
        listeners=ctx.listeners,
        language=ctx.meta.language,
        active_program_id=ctx.program.id,
        active_program_name=ctx.program.name,
        local_time=ctx.meta.now.isoformat(),
        timezone=ctx.meta.timezone,
        stream_url=ctx.meta.stream_url,
        status_note_code=fb.status_note_code,
        last_error_code=fb.last_error_code,
        last_error_detail=fb.last_error_detail,
    )


def _active_status(
    ctx: StatusContext,
    active: ActivePlayback,
) -> StatusResponse:
    """Build active StatusResponse with exact vote/skip capability flags."""
    plan = active.plan
    det = plan.details
    fb = ctx.feedback
    is_playing = ctx.state == "playing"
    is_file = plan.source.type == "file"
    can_vote = is_playing and is_file and det.file_path is not None
    vote = ctx.vote_state if can_vote else TrackVote("")
    return StatusResponse(
        state=ctx.state,
        listeners=ctx.listeners,
        language=ctx.meta.language,
        active_program_id=ctx.program.id,
        active_program_name=ctx.program.name,
        local_time=ctx.meta.now.isoformat(),
        timezone=ctx.meta.timezone,
        stream_url=ctx.meta.stream_url,
        status_note_code=fb.status_note_code,
        last_error_code=fb.last_error_code,
        last_error_detail=fb.last_error_detail,
        active_source_id=plan.source.id,
        active_source_name=plan.source.name,
        active_source_type=plan.source.type,
        active_slot_id=det.slot_match.slot.id if det.slot_match else None,
        active_slot_name=det.slot_match.slot.name if det.slot_match else None,
        current_title=plan.title,
        current_file_path=det.file_path,
        can_vote=can_vote,
        current_vote=vote.vote,
        current_hotness=vote.effective_hotness,
        current_like_count=vote.like_count,
        can_skip_slot=is_playing and det.slot_match is not None,
        can_skip_song=is_playing and (is_file or det.is_manual),
        on_fallback=det.on_fallback,
    )


async def fetch_live_status(
    deps: EngineDeps,
    snap: LiveStatusInput,
) -> StatusResponse:
    """Read cached program/language and build live StatusResponse."""
    program = await deps.db.run(deps.db.get_active_program)
    language = await deps.db.run(deps.db.get_language)
    vote = await _current_vote(deps, snap.active, snap.now.isoformat())
    meta = ServerMeta(
        snap.now,
        deps.timezone_name,
        deps.stream_url,
        language,
    )
    ctx = StatusContext(
        snap.state,
        snap.listeners,
        program,
        meta,
        snap.active,
        vote,
        snap.feedback,
    )
    return build_status_response(ctx)


async def _current_vote(
    deps: EngineDeps,
    active: ActivePlayback | None,
    now_iso: str,
) -> TrackVote:
    """Fetch persisted global vote and hotness for playing NAS file."""
    if active is None or active.plan.details.file_path is None:
        return TrackVote(file_path="")
    return await deps.db.run(
        deps.db.history.get_vote_state,
        active.plan.details.file_path,
        now_iso,
    )


def active_podcast_key_for(
    active: ActivePlayback | None,
) -> PodcastCacheKey | None:
    """Extract PodcastCacheKey for active podcast playback, else None."""
    if active is None or active.plan.source.type != "podcast":
        return None
    ep = active.plan.details.episode
    if ep is None:
        return None
    return PodcastCacheKey(
        source_id=history_source_id(active.plan.source),
        episode_guid=ep.guid,
    )
