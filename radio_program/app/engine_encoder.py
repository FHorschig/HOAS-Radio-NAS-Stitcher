import asyncio
import logging

from app.engine_proc import SubprocessFactory
from app.proc_utils import (
    AsyncProcess,
    build_output_cmd,
    cancel_task,
    drain_stderr,
    kill_proc,
)

LOGGER = logging.getLogger(__name__)
FANOUT_READ_BYTES = 4096
CLIENT_QUEUE_MAX = 64
PREROLL_MAX_BYTES = 49152
MPEG_SYNC_BYTE = 0xFF
MPEG_SYNC_MASK = 0xE0


def extract_mp3_preroll(buf: bytes | bytearray) -> bytes:
    """Slice buffered MP3 bytes starting at the first MPEG frame sync."""
    limit = len(buf) - 1
    for idx in range(limit):
        if buf[idx] == MPEG_SYNC_BYTE and (
            (buf[idx + 1] & MPEG_SYNC_MASK) == MPEG_SYNC_MASK
        ):
            return bytes(buf[idx:])
    return b""


def _drop_oldest(queue: asyncio.Queue[bytes]) -> None:
    """Drop the oldest buffered chunk from a full listener queue."""
    try:
        queue.get_nowait()
    except asyncio.QueueEmpty:
        pass


def _push_nonblocking(queue: asyncio.Queue[bytes], chunk: bytes) -> None:
    """Enqueue chunk without blocking, dropping oldest frame if full."""
    if queue.full():
        _drop_oldest(queue)
    try:
        queue.put_nowait(chunk)
    except asyncio.QueueFull:
        LOGGER.debug("Dropped MP3 chunk for saturated client queue")


class OutputEncoder:
    """Manages persistent FFmpeg MP3 encoder and non-blocking client fan-out."""

    def __init__(self, subprocess_factory: SubprocessFactory) -> None:
        """Initialize encoder with injectable subprocess factory."""
        self._spawn = subprocess_factory
        self._proc: AsyncProcess | None = None
        self._tasks: list[asyncio.Task[None]] = []
        self._clients: set[asyncio.Queue[bytes]] = set()
        self._preroll = bytearray()
        self._preroll_enabled = False

    @property
    def listener_count(self) -> int:
        """Return number of connected HTTP stream listeners."""
        return len(self._clients)

    def set_preroll_enabled(self, enabled: bool) -> None:
        """Enable or disable recording real-audio pre-roll chunks."""
        self._preroll_enabled = enabled

    def clear_preroll(self) -> None:
        """Clear buffered pre-roll MP3 bytes (e.g. on skip/switch)."""
        self._preroll.clear()

    def _append_preroll(self, chunk: bytes) -> None:
        """Append MP3 chunk to bounded pre-roll ring buffer."""
        self._preroll.extend(chunk)
        excess = len(self._preroll) - PREROLL_MAX_BYTES
        if excess > 0:
            del self._preroll[:excess]

    def _seed_preroll(self, queue: asyncio.Queue[bytes]) -> None:
        """Push synced pre-roll MP3 frames to a newly registered listener."""
        synced = extract_mp3_preroll(self._preroll)
        for pos in range(0, len(synced), FANOUT_READ_BYTES):
            _push_nonblocking(queue, synced[pos : pos + FANOUT_READ_BYTES])

    def register_client(self) -> asyncio.Queue[bytes]:
        """Register and return a bounded MP3 queue seeded with pre-roll."""
        queue: asyncio.Queue[bytes] = asyncio.Queue(maxsize=CLIENT_QUEUE_MAX)
        self._seed_preroll(queue)
        self._clients.add(queue)
        return queue

    def unregister_client(self, queue: asyncio.Queue[bytes]) -> None:
        """Remove a disconnected listener queue."""
        self._clients.discard(queue)

    async def ensure_started(self) -> None:
        """Spawn the persistent MP3 encoder if not currently running."""
        if self._proc is not None and self._proc.returncode is None:
            return
        await self.stop()
        self._proc = await self._spawn(build_output_cmd(), True)
        self._tasks = [
            asyncio.create_task(self._fanout_loop()),
            asyncio.create_task(self._drain_stderr()),
        ]

    async def write_pcm(self, pcm_bytes: bytes) -> None:
        """Write one PCM tick to encoder stdin, restarting on broken pipe."""
        await self.ensure_started()
        if self._proc is None or self._proc.stdin is None:
            return
        try:
            self._proc.stdin.write(pcm_bytes)
            await self._proc.stdin.drain()
        except (BrokenPipeError, ConnectionResetError, OSError) as exc:
            await self._recover_encoder(exc)

    async def _recover_encoder(self, exc: OSError) -> None:
        """Restart encoder after a broken pipe if listeners remain."""
        LOGGER.warning("MP3 encoder pipe error (%s), restarting", exc)
        await self.stop()
        if self._clients:
            await self.ensure_started()

    async def stop(self) -> None:
        """Stop fan-out/stderr tasks, clear pre-roll, and kill encoder."""
        self._preroll_enabled = False
        self.clear_preroll()
        proc, self._proc = self._proc, None
        tasks, self._tasks = self._tasks, []
        for task in tasks:
            await cancel_task(task)
        await kill_proc(proc)

    async def _fanout_loop(self) -> None:
        """Read encoded MP3 chunks from stdout and distribute non-blockingly."""
        reader = self._proc.stdout if self._proc is not None else None
        if reader is None:
            return
        try:
            await self._pump_fanout(reader)
        except OSError as exc:
            LOGGER.debug("Encoder stdout closed: %s", exc)

    async def _pump_fanout(self, reader: asyncio.StreamReader) -> None:
        """Broadcast every MP3 chunk read from encoder stdout."""
        while chunk := await reader.read(FANOUT_READ_BYTES):
            if self._preroll_enabled:
                self._append_preroll(chunk)
            for client_q in list(self._clients):
                _push_nonblocking(client_q, chunk)

    async def _drain_stderr(self) -> None:
        """Drain encoder stderr so FFmpeg never blocks on a full stderr pipe."""
        reader = self._proc.stderr if self._proc is not None else None
        await drain_stderr(
            reader, lambda msg: LOGGER.warning("FFmpeg encoder: %s", msg)
        )
