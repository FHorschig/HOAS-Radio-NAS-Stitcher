import asyncio
import math

from app.engine_proc import InputWorker
from app.engine_state import CrossfadeState
from app.pcm import (
    CHUNK_BYTES,
    FRAME_BYTES,
    RAMP_DOWN_FRAMES,
    SAMPLE_RATE,
    TICK_FRAMES,
    CrossfadeSlice,
    crossfade_chunks,
    mix_ramp_down,
    pad_or_trim,
    silence_chunk,
)


class PcmMixer:
    """Produces 100 ms PCM ticks from active and crossfading InputWorkers."""

    def __init__(self) -> None:
        """Initialize mixer with no active crossfade."""
        self.crossfade: CrossfadeState | None = None
        self._retiring: set[asyncio.Task[None]] = set()
        self._ramping_out: tuple[InputWorker, float] | None = None

    def retire_worker(self, worker: InputWorker) -> None:
        """Schedule asynchronous worker stop without blocking PCM pump."""
        task = asyncio.create_task(worker.stop())
        self._retiring.add(task)
        task.add_done_callback(self._retiring.discard)

    def begin_crossfade(
        self,
        outgoing: InputWorker,
        crossfade_ms: int,
        preserve_eof_tail: bool = False,
    ) -> None:
        """Hold outgoing worker until incoming is ready, then crossfade."""
        if (
            outgoing.is_drained
            or not outgoing.has_pcm
            or not outgoing.ready_for_tick()
        ):
            self.retire_worker(outgoing)
            return
        if self.crossfade is not None:
            self._supersede_crossfade(self.crossfade)
        total_frames = int(SAMPLE_RATE * max(0, crossfade_ms) / 1000.0)
        self.crossfade = CrossfadeState(
            outgoing, total_frames, 0, False, preserve_eof_tail
        )

    def _retire_ramping(self) -> None:
        """Retire any unconsumed ramping-out worker immediately."""
        if self._ramping_out is not None:
            worker, _ = self._ramping_out
            self._ramping_out = None
            self.retire_worker(worker)

    def _supersede_crossfade(self, prev: CrossfadeState) -> None:
        """Stage superseded outgoing worker for 50 ms ramp-down."""
        self._retire_ramping()
        if prev.outgoing.is_drained:
            self.retire_worker(prev.outgoing)
            return
        self._ramping_out = (prev.outgoing, _outgoing_gain(prev))

    def next_tick(self, current: InputWorker | None) -> bytes:
        """Synchronously produce one 100 ms s16le PCM chunk."""
        chunk = self._produce_tick(current)
        if self._ramping_out is None:
            return chunk
        ramping, self._ramping_out = self._ramping_out, None
        return self._apply_ramping(chunk, ramping)

    def _produce_tick(self, current: InputWorker | None) -> bytes:
        """Produce base 100 ms tick from active crossfade or current worker."""
        fade = self.crossfade
        if fade is None:
            return _read_worker_chunk(current)
        if not fade.started:
            return self._tick_waiting_crossfade(fade, current)
        return self._mix_crossfade(fade, current)

    def _apply_ramping(
        self, chunk: bytes, ramping: tuple[InputWorker, float]
    ) -> bytes:
        """Mix 50 ms ramp-down tail of superseded worker and retire it."""
        worker, gain = ramping
        tail = worker.pop_pcm(RAMP_DOWN_FRAMES * FRAME_BYTES)
        self.retire_worker(worker)
        if not tail:
            return chunk
        return mix_ramp_down(chunk, tail, gain)

    def _tick_waiting_crossfade(
        self,
        fade: CrossfadeState,
        current: InputWorker | None,
    ) -> bytes:
        """Hold outgoing at full gain until incoming ready and fade window."""
        if (
            current is None
            or not current.ready_for_tick()
            or _waiting_for_fade_window(fade)
        ):
            return self._hold_outgoing(fade, current)
        return self._activate_crossfade(fade, current)

    def _hold_outgoing(
        self,
        fade: CrossfadeState,
        current: InputWorker | None,
    ) -> bytes:
        """Play outgoing at full gain, or switch to current once drained."""
        if fade.outgoing.is_drained:
            self._finish_crossfade()
            return _read_worker_chunk(current)
        chunk = _read_worker_chunk(fade.outgoing)
        if fade.outgoing.is_drained:
            self._finish_crossfade()
        return chunk

    def _activate_crossfade(
        self,
        fade: CrossfadeState,
        current: InputWorker,
    ) -> bytes:
        """Start blending outgoing into ready incoming worker."""
        if not fade.outgoing.ready_for_tick() or fade.total_frames <= 0:
            self._finish_crossfade()
            return _read_worker_chunk(current)
        fade.started = True
        if fade.outgoing.eof:
            avail = fade.outgoing.buffered_bytes // FRAME_BYTES
            fade.total_frames = min(fade.total_frames, avail)
        return self._mix_crossfade(fade, current)

    def _mix_crossfade(
        self,
        fade: CrossfadeState,
        current: InputWorker | None,
    ) -> bytes:
        """Blend outgoing worker PCM into current PCM and advance offset."""
        old_pcm = _read_worker_chunk(fade.outgoing)
        cur_pcm = _read_worker_chunk(current)
        slice_spec = CrossfadeSlice(fade.total_frames, fade.offset_frames)
        mixed = crossfade_chunks(old_pcm, cur_pcm, slice_spec)
        fade.offset_frames += TICK_FRAMES
        if fade.offset_frames >= fade.total_frames or fade.outgoing.is_drained:
            self._finish_crossfade()
        return mixed

    def _finish_crossfade(self) -> None:
        """Detach active crossfade and retire its outgoing worker."""
        if self.crossfade is not None:
            outgoing = self.crossfade.outgoing
            self.crossfade = None
            self.retire_worker(outgoing)

    async def clear(self) -> None:
        """Stop any outgoing/retiring workers and wait until terminated."""
        self._finish_crossfade()
        self._retire_ramping()
        if self._retiring:
            await asyncio.gather(*list(self._retiring), return_exceptions=True)


def _waiting_for_fade_window(fade: CrossfadeState) -> bool:
    """Return True while an EOF outgoing worker still exceeds fade length."""
    if not fade.preserve_eof_tail:
        return False
    return fade.outgoing.buffered_bytes > fade.total_frames * FRAME_BYTES


def _outgoing_gain(fade: CrossfadeState) -> float:
    """Return current equal-power gain (0.0..1.0) of outgoing worker."""
    if not fade.started or fade.total_frames <= 0:
        return 1.0
    ratio = min(1.0, max(0.0, fade.offset_frames / fade.total_frames))
    return math.cos(ratio * math.pi / 2.0)


def _read_worker_chunk(worker: InputWorker | None) -> bytes:
    """Pop one 100 ms tick from worker or return silence if empty/buffering."""
    if worker is None:
        return silence_chunk()
    data = worker.pop_tick()
    if not data:
        return silence_chunk()
    return pad_or_trim(data, CHUNK_BYTES)
