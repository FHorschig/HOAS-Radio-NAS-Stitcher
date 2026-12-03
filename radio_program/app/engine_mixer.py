from dataclasses import dataclass
from datetime import datetime
from typing import Literal

from app.engine_proc import InputWorker
from app.engine_state import ActivePlayback, CrossfadeState
from app.engine_transitions import RuntimeFeedback
from app.models import Language, ProgramDetail, StreamState
from app.models_api import StatusResponse
from app.pcm import (
    CHUNK_BYTES,
    SAMPLE_RATE,
    TICK_FRAMES,
    CrossfadeSlice,
    crossfade_chunks,
    pad_or_trim,
    silence_chunk,
)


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
    current_vote: Literal[-1, 0, 1]
    feedback: RuntimeFeedback


class PcmMixer:
    """Produces 100 ms PCM ticks from active and crossfading InputWorkers."""

    def __init__(self) -> None:
        """Initialize mixer with no active crossfade."""
        self.crossfade: CrossfadeState | None = None

    async def start_crossfade(
        self,
        outgoing: InputWorker,
        crossfade_ms: int,
    ) -> None:
        """Replace any prior outgoing worker and begin crossfading."""
        await self.clear()
        total_frames = int(SAMPLE_RATE * max(0, crossfade_ms) / 1000.0)
        if total_frames <= 0:
            await outgoing.stop()
            return
        self.crossfade = CrossfadeState(outgoing, total_frames)

    async def next_tick(self, current: InputWorker | None) -> bytes:
        """Produce one 100 ms s16le PCM chunk, mixing crossfade if active."""
        cur_pcm = _read_worker_chunk(current)
        if self.crossfade is None:
            return cur_pcm
        return await self._mix_crossfade(cur_pcm)

    async def _mix_crossfade(self, cur_pcm: bytes) -> bytes:
        """Blend outgoing worker PCM into current PCM and advance offset."""
        fade = self.crossfade
        assert fade is not None
        old_pcm = _read_worker_chunk(fade.outgoing)
        mixed = crossfade_chunks(
            old_pcm,
            cur_pcm,
            CrossfadeSlice(fade.total_frames, fade.offset_frames),
        )
        fade.offset_frames += TICK_FRAMES
        if fade.offset_frames >= fade.total_frames or fade.outgoing.eof:
            await self.clear()
        return mixed

    async def clear(self) -> None:
        """Stop any outgoing crossfade worker and clear fade state."""
        if self.crossfade is not None:
            outgoing = self.crossfade.outgoing
            self.crossfade = None
            await outgoing.stop()


def _read_worker_chunk(worker: InputWorker | None) -> bytes:
    """Pop one 100 ms chunk from worker or return silence if empty."""
    if worker is None:
        return silence_chunk()
    data = worker.pop_pcm(CHUNK_BYTES)
    if not data:
        return silence_chunk()
    return pad_or_trim(data, CHUNK_BYTES)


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
        current_vote=ctx.current_vote if can_vote else 0,
        can_skip_slot=is_playing and det.slot_match is not None,
        can_skip_song=is_playing and is_file,
        on_fallback=det.on_fallback,
    )
