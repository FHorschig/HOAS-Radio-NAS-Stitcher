import asyncio
from dataclasses import dataclass
from typing import TYPE_CHECKING

from app import engine_switch
from app.engine_encoder import OutputEncoder
from app.engine_mixer import PcmMixer
from app.engine_proc import InputWorker
from app.engine_state import ActivePlayback, EngineConfig
from app.pcm import CHUNK_BYTES

if TYPE_CHECKING:
    from app.engine_controller import PlaybackController

BURST_RESERVE_BYTES = CHUNK_BYTES * 5
EOF_BURST_KEEP_BYTES = CHUNK_BYTES * (engine_switch.EOF_PREROLL_MS // 100)
MAX_STEADY_TICKS = 3


@dataclass(frozen=True)
class PumpContext:
    """Bundled controller, mixer, encoder, coordinator, and config refs."""

    ctrl: "PlaybackController"
    mixer: PcmMixer
    encoder: OutputEncoder
    coord: "PumpCoordinator"
    cfg: EngineConfig


def burst_keep_bytes(worker: InputWorker) -> int:
    """Return minimum PCM bytes to retain inside worker during cold burst."""
    eof_keep = EOF_BURST_KEEP_BYTES if worker.eof else 0
    return max(BURST_RESERVE_BYTES, worker.status.min_ready_bytes, eof_keep)


def can_burst_chunk(
    worker: InputWorker | None,
    mixer: PcmMixer,
    burst_remaining: int,
) -> bool:
    """Return True if an extra PCM chunk can be burst-flushed safely."""
    if burst_remaining <= 0 or mixer.crossfade is not None or worker is None:
        return False
    return (
        worker.ready_for_tick()
        and worker.buffered_bytes >= burst_keep_bytes(worker) + CHUNK_BYTES
    )


def _file_prewarm_parked(worker: InputWorker, burst_remaining: int) -> bool:
    """Return True when a prewarmed file filled its burst or hit EOF cap."""
    if burst_remaining <= 0:
        return True
    return worker.eof and worker.buffered_bytes <= EOF_BURST_KEEP_BYTES


def is_prewarm_parked(
    prewarm_mode: bool,
    active: ActivePlayback | None,
    burst_remaining: int,
) -> bool:
    """Return True when pump should pause to avoid consuming media."""
    if not prewarm_mode or active is None:
        return False
    src_type = active.plan.source.type
    if src_type == "podcast":
        return True
    if src_type == "file":
        return _file_prewarm_parked(active.worker, burst_remaining)
    return False


def is_prewarm_satisfied(
    prewarm_mode: bool,
    active: ActivePlayback | None,
    encoder: OutputEncoder,
    burst_remaining: int,
) -> bool:
    """Return True once prewarm has buffered playable media for listeners."""
    if active is None or not active.worker.ready_for_tick():
        return False
    if not prewarm_mode:
        return True
    src_type = active.plan.source.type
    if src_type == "podcast":
        return True
    if src_type == "file":
        return encoder.preroll_bytes > 0 or _file_prewarm_parked(
            active.worker, burst_remaining
        )
    return encoder.preroll_bytes > 0


async def _wait_timeout(delay: float) -> bool:
    """Sleep delay seconds and return False."""
    await asyncio.sleep(delay)
    return False


async def _wait_event_flag(evt: asyncio.Event) -> bool:
    """Wait for evt and return True to signal early wakeup."""
    await evt.wait()
    return True


def _collect_wait_tasks(
    delay: float,
    wake_evt: asyncio.Event,
    worker: InputWorker | None,
) -> list[asyncio.Task[bool]]:
    """Build bounded delay and readiness waiter tasks for pump sleep."""
    tasks = [
        asyncio.create_task(_wait_timeout(delay)),
        asyncio.create_task(_wait_event_flag(wake_evt)),
    ]
    if (
        worker is not None
        and not worker.ready_for_tick()
        and not worker.ready_event.is_set()
    ):
        tasks.append(asyncio.create_task(_wait_event_flag(worker.ready_event)))
    return tasks


async def _cancel_unfinished(tasks: list[asyncio.Task[bool]]) -> None:
    """Cancel any unfinished waiter tasks and await their completion."""
    pending = [t for t in tasks if not t.done()]
    for task in pending:
        task.cancel()
    if pending:
        await asyncio.gather(*pending, return_exceptions=True)


class PumpCoordinator:
    """Coordinates cold-start burst credits and event-driven pump wakeups."""

    def __init__(self) -> None:
        """Initialize dormant burst/wake synchronization primitives."""
        self.burst_remaining: int = 0
        self.steady_ticks: int = 0
        self.wake_event = asyncio.Event()
        self.ready_event = asyncio.Event()

    def reset_for_start(self, burst_ticks: int) -> None:
        """Arm fresh cold-start burst credits and clear ready waiter."""
        self.burst_remaining = max(0, burst_ticks)
        self.steady_ticks = 0
        self.ready_event.clear()
        self.wake_event.set()

    def reset_for_teardown(self) -> None:
        """Disarm burst credits and unblock any pending waiters on stop."""
        self.burst_remaining = 0
        self.wake_event.set()
        self.ready_event.set()

    def wake(self) -> None:
        """Signal pump loop to run immediately."""
        self.wake_event.set()

    def mark_ready(self) -> None:
        """Signal that prewarm has buffered playable audio."""
        self.ready_event.set()

    async def wait_ready(self, timeout_sec: float) -> bool:
        """Wait up to timeout_sec for prewarm buffer readiness."""
        if self.ready_event.is_set():
            return True
        try:
            await asyncio.wait_for(self.ready_event.wait(), timeout=timeout_sec)
            return True
        except asyncio.TimeoutError:
            return False

    async def wait_wake_or_tick(
        self,
        delay_sec: float,
        worker: InputWorker | None,
    ) -> bool:
        """Sleep delay_sec or return True early on wake/worker readiness."""
        tasks = _collect_wait_tasks(delay_sec, self.wake_event, worker)
        try:
            done, _ = await asyncio.wait(
                tasks, return_when=asyncio.FIRST_COMPLETED
            )
        finally:
            await _cancel_unfinished(tasks)
        self.wake_event.clear()
        return any(t.result() for t in done if not t.cancelled())


def _can_continue_burst(pctx: PumpContext, worker: InputWorker | None) -> bool:
    """Return True while worker stays active, unparked, and burst-ready."""
    cur = pctx.ctrl.active.worker if pctx.ctrl.active else None
    if worker is None or cur is not worker:
        return False
    if is_prewarm_parked(
        pctx.ctrl.prewarm_mode, pctx.ctrl.active, pctx.coord.burst_remaining
    ):
        return False
    return can_burst_chunk(worker, pctx.mixer, pctx.coord.burst_remaining)


async def flush_burst(pctx: PumpContext, worker: InputWorker | None) -> int:
    """Flush available buffered PCM chunks into encoder on cold start."""
    count = 0
    while _can_continue_burst(pctx, worker):
        assert worker is not None
        await pctx.encoder.write_pcm(pctx.mixer.next_tick(worker))
        pctx.coord.burst_remaining -= 1
        count += 1
    return count


async def pump_and_burst(pctx: PumpContext, worker: InputWorker | None) -> int:
    """Write one PCM tick, consume a credit when audio is ready, then burst."""
    ready = (
        worker is not None
        and worker.ready_for_tick()
        and pctx.mixer.crossfade is None
    )
    await pctx.encoder.write_pcm(pctx.mixer.next_tick(worker))
    if ready and pctx.coord.burst_remaining > 0:
        pctx.coord.burst_remaining -= 1
    return await flush_burst(pctx, worker)


def sync_steady_state(
    pctx: PumpContext,
    worker: InputWorker | None,
    bursted: int,
) -> None:
    """Expire unused cold-start burst credits and mark prewarm readiness."""
    coord, ctrl = pctx.coord, pctx.ctrl
    if (
        bursted == 0
        and not ctrl.prewarm_mode
        and worker
        and worker.ready_for_tick()
    ):
        coord.steady_ticks += 1
        if coord.steady_ticks >= MAX_STEADY_TICKS:
            coord.burst_remaining = 0
    if is_prewarm_satisfied(
        ctrl.prewarm_mode, ctrl.active, pctx.encoder, coord.burst_remaining
    ):
        coord.mark_ready()
