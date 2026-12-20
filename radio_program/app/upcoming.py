import asyncio
from datetime import datetime

from app.errors import ApiError
from app.models import ProgramDetail
from app.models_upcoming import (
    QueueMoveRequest,
    QueueRemoveRequest,
    QueueReshuffleRequest,
    QueueRestoreSlotsRequest,
    QueueSkipSlotRequest,
    UpcomingResponse,
)
from app.projector import (
    ProjectionData,
    ProjectionInput,
    ProjectionRuntime,
    project_upcoming,
)
from app.projector_time import count_future_skipped, remove_future_skipped
from app.upcoming_loader import (
    EngineHooks,
    FetchedInputs,
    UpcomingContext,
    active_slot_key,
    active_snapshot,
    collect_paths,
    fetch_inputs,
    load_program_sources,
    parse_slot_start,
    peek_all,
    require_file_source,
    require_source_exists,
    snapshot_consumed,
)

__all__ = ["EngineHooks", "UpcomingContext", "UpcomingService"]


class UpcomingService:
    """Coordinates schedule projection and interactive deck mutations."""

    def __init__(self, ctx: UpcomingContext) -> None:
        """Initialize service with engine hooks, lock, and caches."""
        self._ctx = ctx

    @property
    def ctx(self) -> UpcomingContext:
        """Return UpcomingContext for modular queue helper operations."""
        return self._ctx

    async def get_upcoming(self, limit: int = 30) -> UpcomingResponse:
        """Compute current playback and next N scheduled entries cleanly."""
        program = await self._ctx.db.run(self._ctx.db.get_active_program)
        act = self._ctx.hooks.active_fn()
        extra = {
            m.source.id for m in self._ctx.runtime.manual_queue_for(program.id)
        } | ({act.plan.source.id} if act is not None else set())
        sources = await load_program_sources(self._ctx.db, program, extra)
        inputs = await fetch_inputs(
            self._ctx.db, self._ctx.resolver, program.id, sources
        )
        paths = await self._gather_paths(program.id, inputs.files_by_src, limit)
        durs, prob = await self._ctx.resolver.metadata.resolve_durations(paths)
        return await self._project_response(
            program, inputs, durs, (limit, prob)
        )

    async def _gather_paths(
        self,
        program_id: str,
        files_by_src: dict[str, list[str]],
        limit: int,
    ) -> list[str]:
        """Snapshot upcoming file paths under lock off event loop."""
        async with self._ctx.lock:
            now_iso = self._ctx.clocks.now_fn().isoformat()
            await self._ctx.planner.vote_sync.sync_if_stale(now_iso)
            peeked = await asyncio.to_thread(
                peek_all, self._ctx, program_id, files_by_src, limit
            )
            manual = self._ctx.runtime.manual_queue_for(program_id)
            mpaths = [m.file_path for m in manual if m.file_path is not None]
            return collect_paths(peeked, self._ctx.hooks.active_fn(), mpaths)

    async def _project_response(
        self,
        program: ProgramDetail,
        inputs: FetchedInputs,
        durations: dict[str, float | None],
        meta: tuple[int, int],
    ) -> UpcomingResponse:
        """Build final UpcomingResponse atomically under engine lock."""
        async with self._ctx.lock:
            peeked = await asyncio.to_thread(
                peek_all, self._ctx, program.id, inputs.files_by_src, meta[0]
            )
            return await asyncio.to_thread(
                self._build_locked_resp,
                program,
                inputs,
                (durations, peeked),
                meta,
            )

    def _build_proj_input(
        self,
        program: ProgramDetail,
        inputs: FetchedInputs,
        dur_peeked: tuple[dict[str, float | None], dict[str, list[str]]],
        limit: int,
    ) -> tuple[ProjectionInput, datetime, set[tuple[str, str]]]:
        """Construct ProjectionInput snapshot while engine lock is held."""
        durations, peeked = dur_peeked
        now = self._ctx.clocks.now_fn()
        snap = active_snapshot(
            self._ctx.hooks.active_fn(), program.id, self._ctx.clocks.mono_fn()
        )
        skipped = set(self._ctx.runtime.skipped_for(program.id))
        data = ProjectionData(
            inputs.sources,
            peeked,
            durations,
            inputs.episodes_by_src,
            inputs.played_by_src,
            list(self._ctx.runtime.manual_queue_for(program.id)),
            snapshot_consumed(self._ctx.runtime, program.id),
        )
        rt = ProjectionRuntime(
            now, limit, skipped, snap, self._ctx.hooks.overrun_cap_sec
        )
        return (
            ProjectionInput(program, self._ctx.planner.picker, data, rt),
            now,
            skipped,
        )

    def _build_locked_resp(
        self,
        program: ProgramDetail,
        inputs: FetchedInputs,
        dur_peeked: tuple[dict[str, float | None], dict[str, list[str]]],
        meta: tuple[int, int],
    ) -> UpcomingResponse:
        """Project timeline synchronously while engine lock is held."""
        limit, probing = meta
        inp, now, skipped = self._build_proj_input(
            program, inputs, dur_peeked, limit
        )
        current, items = project_upcoming(inp)
        return UpcomingResponse(
            program_id=program.id,
            program_name=program.name,
            state=self._ctx.hooks.state_fn(),
            generated_at=now.isoformat(),
            probing_remaining=probing,
            skipped_slot_count=count_future_skipped(skipped, now),
            manual_queue_count=len(inp.data.manual_queue),
            current=current,
            items=items,
        )

    def _finish_deck_edit(self, ok: bool) -> None:
        """Bump deck generation on success or raise 409 queue_item_changed."""
        if not ok:
            raise ApiError(409, "queue_item_changed")
        self._ctx.runtime.bump_deck_gen()

    async def move_item(self, req: QueueMoveRequest) -> UpcomingResponse:
        """Move one queued NAS item inside active program's shuffled deck."""
        prog = await self._ctx.db.run(self._ctx.db.get_active_program)
        files = await require_file_source(self._ctx, req.source_id)
        async with self._ctx.lock:
            ok = await asyncio.to_thread(
                self._ctx.planner.picker.move,
                (prog.id, req.source_id),
                files,
                req.file_path,
                (req.from_index, req.to_index),
            )
            self._finish_deck_edit(ok)
        return await self.get_upcoming(req.limit)

    async def remove_item(self, req: QueueRemoveRequest) -> UpcomingResponse:
        """Remove one queued NAS occurrence from active program's deck."""
        prog = await self._ctx.db.run(self._ctx.db.get_active_program)
        files = await require_file_source(self._ctx, req.source_id)
        async with self._ctx.lock:
            ok = await asyncio.to_thread(
                self._ctx.planner.picker.remove,
                (prog.id, req.source_id),
                files,
                req.file_path,
                req.deck_index,
            )
            self._finish_deck_edit(ok)
        return await self.get_upcoming(req.limit)

    async def reshuffle(self, req: QueueReshuffleRequest) -> UpcomingResponse:
        """Reshuffle upcoming queue(s) for active program and refresh view."""
        prog = await self._ctx.db.run(self._ctx.db.get_active_program)
        await require_source_exists(self._ctx, req.source_id)
        async with self._ctx.lock:
            keep = active_slot_key(self._ctx.hooks.active_fn(), prog.id)
            self._ctx.planner.picker.reshuffle(
                prog.id, req.source_id, keep_slot=keep
            )
            self._ctx.runtime.bump_deck_gen()
        return await self.get_upcoming(req.limit)

    async def skip_slot_occurrence(
        self,
        req: QueueSkipSlotRequest,
    ) -> UpcomingResponse:
        """Skip either the currently active slot or a future slot occurrence."""
        parse_slot_start(req.slot_window_start)
        program = await self._ctx.db.run(self._ctx.db.get_active_program)
        target = (req.slot_id, req.slot_window_start)
        if await self._mark_or_detect_active(program.id, target):
            await self._ctx.hooks.skip_active_slot_fn()
        return await self.get_upcoming(req.limit)

    async def _mark_or_detect_active(
        self,
        program_id: str,
        target: tuple[str, str],
    ) -> bool:
        """Return True if target is active now; else add to future skipped."""
        async with self._ctx.lock:
            if (
                active_slot_key(self._ctx.hooks.active_fn(), program_id)
                == target
            ):
                return True
            self._ctx.runtime.skipped_for(program_id).add(target)
            return False

    async def restore_skipped_slots(
        self,
        req: QueueRestoreSlotsRequest,
    ) -> UpcomingResponse:
        """Restore all future skipped slot occurrences for active program."""
        program = await self._ctx.db.run(self._ctx.db.get_active_program)
        async with self._ctx.lock:
            remove_future_skipped(
                self._ctx.runtime.skipped_for(program.id),
                self._ctx.clocks.now_fn(),
            )
        return await self.get_upcoming(req.limit)
