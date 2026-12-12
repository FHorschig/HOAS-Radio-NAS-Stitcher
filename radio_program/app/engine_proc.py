import asyncio
import logging
import time
from collections import deque
from collections.abc import Awaitable, Callable
from dataclasses import dataclass, field

from app.pcm import CHUNK_BYTES, FRAME_BYTES, ReadyThresholds
from app.proc_utils import AsyncProcess, cancel_task, drain_stderr, kill_proc

LOGGER = logging.getLogger(__name__)
LIVE_MAX_BUFFER_BYTES = CHUNK_BYTES * 120
FILE_MAX_BUFFER_BYTES = CHUNK_BYTES * 90
READ_SIZE = CHUNK_BYTES
_PIPE = asyncio.subprocess.PIPE

SubprocessFactory = Callable[[list[str], bool], Awaitable[AsyncProcess]]


async def default_subprocess_factory(
    cmd: list[str], need_stdin: bool
) -> AsyncProcess:
    """Spawn a real FFmpeg subprocess with DEVNULL or PIPE stdin."""
    stdin = _PIPE if need_stdin else asyncio.subprocess.DEVNULL
    return await asyncio.create_subprocess_exec(
        *cmd, stdin=stdin, stdout=_PIPE, stderr=_PIPE
    )


@dataclass
class WorkerStatus:
    """Health, watchdog, and EOF status for one InputWorker."""

    last_pcm_at: float
    has_pcm: bool = False
    eof: bool = False
    clean_eof: bool = False
    stderr_lines: deque[str] = field(default_factory=lambda: deque(maxlen=20))
    min_ready_bytes: int = CHUNK_BYTES
    buffering: bool = False


@dataclass
class WorkerSync:
    """Internal readiness events and two-stage startup threshold tracking."""

    space: asyncio.Event
    ready: asyncio.Event
    initial_ready_bytes: int = CHUNK_BYTES
    started_once: bool = False


def _init_worker_state(
    mono_now: float, spec: int | ReadyThresholds
) -> tuple[WorkerStatus, WorkerSync]:
    """Build initial WorkerStatus and WorkerSync from threshold spec."""
    init_b, rebuf_b = (
        (spec.initial_bytes, spec.rebuffer_bytes)
        if isinstance(spec, ReadyThresholds)
        else (spec, spec)
    )
    space = asyncio.Event()
    space.set()
    status = WorkerStatus(
        last_pcm_at=mono_now,
        min_ready_bytes=rebuf_b,
        buffering=init_b > CHUNK_BYTES,
    )
    started = init_b <= CHUNK_BYTES
    return status, WorkerSync(space, asyncio.Event(), init_b, started)


class InputWorker:
    """Manages one input FFmpeg decoder, its PCM buffer, and stderr drain."""

    def __init__(
        self,
        proc: AsyncProcess,
        is_live: bool,
        mono_fn: Callable[[], float] = time.monotonic,
        min_ready_bytes: int | ReadyThresholds = CHUNK_BYTES,
    ) -> None:
        """Start background stdout reader and stderr drain tasks."""
        self.proc, self.is_live, self._mono = proc, is_live, mono_fn
        self.status, self._sync = _init_worker_state(mono_fn(), min_ready_bytes)
        self._buf = bytearray()
        self._tasks = (
            asyncio.create_task(self._read_stdout()),
            asyncio.create_task(self._drain_stderr()),
        )

    @property
    def ready_event(self) -> asyncio.Event:
        """Return Event signaled when initial audio is ready or stopped."""
        return self._sync.ready

    async def wait_ready(self) -> None:
        """Wait until initial audio is ready, EOF arrives, or stopped."""
        await self._sync.ready.wait()

    @property
    def has_pcm(self) -> bool:
        """Return True once at least one PCM byte has been decoded."""
        return self.status.has_pcm

    @property
    def eof(self) -> bool:
        """Return True after decoder stdout reached EOF."""
        return self.status.eof

    @property
    def buffered_bytes(self) -> int:
        """Return complete frame-aligned PCM bytes currently buffered."""
        return len(self._buf) - (len(self._buf) % FRAME_BYTES)

    @property
    def is_drained(self) -> bool:
        """Return True once EOF is reached and buffered PCM is empty."""
        return self.status.eof and self.buffered_bytes == 0

    @property
    def clean_eof(self) -> bool:
        """Return True if decoder exited cleanly after producing PCM."""
        return self.status.clean_eof

    def ready_for_tick(self, min_bytes: int | None = None) -> bool:
        """Return True when buffered PCM or EOF tail audio is ready."""
        avail = self.buffered_bytes
        if min_bytes is not None:
            return avail >= min_bytes or (self.status.eof and avail > 0)
        if self.status.buffering:
            return False
        return avail >= CHUNK_BYTES or (self.status.eof and avail > 0)

    def pop_pcm(self, num_bytes: int = CHUNK_BYTES) -> bytes:
        """Pop up to num_bytes of frame-aligned PCM from the worker buffer."""
        take = min(self.buffered_bytes, num_bytes)
        if take <= 0:
            return b""
        chunk = bytes(self._buf[:take])
        del self._buf[:take]
        self._update_backpressure()
        return chunk

    def pop_tick(self) -> bytes:
        """Pop one full 100 ms tick, rebuffering on non-EOF underruns."""
        if self.status.buffering:
            return b""
        if self.buffered_bytes >= CHUNK_BYTES or self.status.eof:
            return self.pop_pcm(CHUNK_BYTES)
        if self.status.min_ready_bytes > CHUNK_BYTES:
            self.status.buffering = True
        return b""

    def is_stalled(self, watchdog_sec: float) -> bool:
        """Return True if no PCM arrived within watchdog_sec."""
        if self.status.eof or (
            not self.is_live and self.buffered_bytes >= FILE_MAX_BUFFER_BYTES
        ):
            return False
        return (self._mono() - self.status.last_pcm_at) >= watchdog_sec

    async def stop(self) -> None:
        """Cancel readers, clear buffer, and terminate subprocess."""
        self._sync.space.set()
        self._sync.ready.set()
        self.status.eof = True
        self._buf.clear()
        for task in self._tasks:
            await cancel_task(task)
        await kill_proc(self.proc)

    async def _read_stdout(self) -> None:
        """Read PCM bytes from subprocess stdout into bounded buffer."""
        try:
            await self._pump_stdout(self.proc.stdout)
        except OSError as exc:
            LOGGER.debug("Input stdout error: %s", exc)
        await self._finalize_eof()

    async def _pump_stdout(self, reader: asyncio.StreamReader | None) -> None:
        """Loop reading stdout chunks while honoring live/file buffer caps."""
        if reader is None:
            return
        while data := await self._next_chunk(reader):
            self._append_pcm(data)

    async def _next_chunk(self, reader: asyncio.StreamReader) -> bytes:
        """Wait for buffer space if non-live, then read next stdout chunk."""
        if not self.is_live:
            await self._sync.space.wait()
        return await reader.read(READ_SIZE)

    def _clear_buffering_if_ready(self) -> None:
        """Exit buffering once initial/rebuffer threshold or EOF arrives."""
        st, sy = self.status, self._sync
        need = st.min_ready_bytes if sy.started_once else sy.initial_ready_bytes
        if st.buffering and (self.buffered_bytes >= need or st.eof):
            st.buffering = False
            sy.started_once = True
        if self.ready_for_tick() or st.eof:
            sy.ready.set()

    def _append_pcm(self, data: bytes) -> None:
        """Append PCM data, dropping oldest whole frames for live overflow."""
        self._buf.extend(data)
        self.status.has_pcm = True
        self.status.last_pcm_at = self._mono()
        if self.is_live and len(self._buf) > LIVE_MAX_BUFFER_BYTES:
            self._trim_live_overflow()
        self._clear_buffering_if_ready()
        self._update_backpressure()

    def _trim_live_overflow(self) -> None:
        """Drop oldest whole 4-byte PCM frames beyond live buffer limit."""
        excess = len(self._buf) - LIVE_MAX_BUFFER_BYTES
        rem = excess % FRAME_BYTES
        del self._buf[: excess + ((FRAME_BYTES - rem) % FRAME_BYTES)]

    def _update_backpressure(self) -> None:
        """Pause/resume non-live reads so OS pipe backpressure paces files."""
        if self.is_live:
            return
        if len(self._buf) >= FILE_MAX_BUFFER_BYTES:
            self._sync.space.clear()
        else:
            self._sync.space.set()

    async def _finalize_eof(self) -> None:
        """Mark EOF and clean_eof once subprocess exits."""
        code = await self._wait_exit_code()
        self.status.eof = True
        self.status.clean_eof = self.status.has_pcm and (code == 0)
        self._clear_buffering_if_ready()

    async def _wait_exit_code(self) -> int | None:
        """Wait briefly for process return code after stdout EOF."""
        if self.proc.returncode is not None:
            return self.proc.returncode
        try:
            return await asyncio.wait_for(self.proc.wait(), timeout=2.0)
        except asyncio.TimeoutError:
            return None

    async def _drain_stderr(self) -> None:
        """Drain subprocess stderr into bounded diagnostics ring buffer."""
        await drain_stderr(self.proc.stderr, self.status.stderr_lines.append)
