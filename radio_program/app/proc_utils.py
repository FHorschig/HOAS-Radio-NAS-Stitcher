import asyncio
import logging
from typing import Protocol, TypeVar

_T = TypeVar("_T")

LOGGER = logging.getLogger(__name__)
USER_AGENT = "Mozilla/5.0 (compatible; RadioProgramStitcher/0.1)"
DRAIN_CHUNK_BYTES = 65536
KILL_WAIT_SEC = 2.0


class AsyncProcess(Protocol):
    """Minimal subprocess protocol for dependency injection and testing."""

    @property
    def returncode(self) -> int | None:
        """Process exit code or None while running."""

    @property
    def stdin(self) -> asyncio.StreamWriter | None:
        """Optional stdin writer."""

    @property
    def stdout(self) -> asyncio.StreamReader | None:
        """Optional stdout reader."""

    @property
    def stderr(self) -> asyncio.StreamReader | None:
        """Optional stderr reader."""

    def terminate(self) -> None:
        """Request graceful termination."""

    def kill(self) -> None:
        """Forcefully kill the process."""

    async def wait(self) -> int:
        """Wait for process exit and return status code."""

    async def communicate(self) -> tuple[bytes, bytes]:
        """Read stdout/stderr until EOF and wait for exit."""


async def kill_proc(
    proc: AsyncProcess | None,
    wait_sec: float = KILL_WAIT_SEC,
) -> None:
    """Terminate a subprocess gracefully, escalating to kill after timeout."""
    if proc is None or proc.returncode is not None:
        return
    if not _send_terminate(proc):
        return
    try:
        await _wait_and_drain(proc, wait_sec)
    except asyncio.TimeoutError:
        await _force_kill(proc)


async def _discard_stream(reader: asyncio.StreamReader | None) -> None:
    """Drain remaining bytes from a paused pipe so wait() can resolve."""
    if reader is None:
        return
    try:
        while await reader.read(DRAIN_CHUNK_BYTES):
            pass
    except OSError:
        pass


async def _wait_and_drain(proc: AsyncProcess, timeout_sec: float) -> None:
    """Wait for process exit while draining stdout/stderr to EOF."""
    await asyncio.wait_for(
        asyncio.gather(
            proc.wait(),
            _discard_stream(proc.stdout),
            _discard_stream(proc.stderr),
        ),
        timeout=timeout_sec,
    )


def _send_terminate(proc: AsyncProcess) -> bool:
    """Send SIGTERM, returning False if the process already exited."""
    try:
        proc.terminate()
        return True
    except ProcessLookupError:
        return False


async def _force_kill(proc: AsyncProcess) -> None:
    """Send SIGKILL and drain/reap the subprocess."""
    try:
        proc.kill()
        await _wait_and_drain(proc, KILL_WAIT_SEC)
    except (ProcessLookupError, asyncio.TimeoutError):
        LOGGER.debug("Process already exited or pipe stuck after kill")


async def cancel_task(task: asyncio.Task[_T] | None) -> None:
    """Cancel and await a background asyncio task safely."""
    if task is None:
        return
    task.cancel()
    try:
        await task
    except asyncio.CancelledError:
        pass


async def drain_stderr(
    reader: asyncio.StreamReader | None,
    on_line: object,
) -> None:
    """Drain stderr lines from a subprocess, forwarding non-empty text."""
    if reader is None:
        return
    try:
        await _read_stderr_lines(reader, on_line)
    except OSError:
        pass


async def _read_stderr_lines(
    reader: asyncio.StreamReader,
    on_line: object,
) -> None:
    """Consume lines from stderr reader until EOF."""
    while line := await reader.readline():
        text = line.decode("utf-8", errors="replace").strip()
        if text:
            on_line(text)  # type: ignore[operator]


def build_output_cmd() -> list[str]:
    """Build persistent FFmpeg MP3 encoder command with Cast-safe flags."""
    return [
        "ffmpeg",
        "-nostdin",
        "-loglevel",
        "error",
        "-fflags",
        "+nobuffer",
        "-f",
        "s16le",
        "-ar",
        "44100",
        "-ac",
        "2",
        "-i",
        "pipe:0",
        "-c:a",
        "libmp3lame",
        "-b:a",
        "128k",
        "-ar",
        "44100",
        "-ac",
        "2",
        "-write_xing",
        "0",
        "-id3v2_version",
        "0",
        "-flush_packets",
        "1",
        "-f",
        "mp3",
        "pipe:1",
    ]


def build_http_input_cmd(url: str, seek_sec: float = 0.0) -> list[str]:
    """Build FFmpeg decoder command for HTTP(S) radio/podcast streams."""
    seek_args = ["-ss", f"{seek_sec:.2f}"] if seek_sec > 0.0 else []
    return [
        "ffmpeg",
        "-nostdin",
        "-loglevel",
        "error",
        "-fflags",
        "+nobuffer",
        "-probesize",
        "131072",
        "-analyzeduration",
        "1000000",
        "-rw_timeout",
        "15000000",
        "-reconnect",
        "1",
        "-reconnect_streamed",
        "1",
        "-reconnect_on_network_error",
        "1",
        "-reconnect_delay_max",
        "5",
        "-user_agent",
        USER_AGENT,
        *seek_args,
        "-i",
        url,
        "-vn",
        "-sn",
        "-dn",
        "-map",
        "0:a:0?",
        "-f",
        "s16le",
        "-ar",
        "44100",
        "-ac",
        "2",
        "pipe:1",
    ]


def build_file_input_cmd(file_path: str, seek_sec: float = 0.0) -> list[str]:
    """Build FFmpeg decoder command for local audio files."""
    seek_args = ["-ss", f"{seek_sec:.2f}"] if seek_sec > 0.0 else []
    return [
        "ffmpeg",
        "-nostdin",
        "-loglevel",
        "error",
        *seek_args,
        "-i",
        file_path,
        "-vn",
        "-sn",
        "-dn",
        "-map",
        "0:a:0?",
        "-f",
        "s16le",
        "-ar",
        "44100",
        "-ac",
        "2",
        "pipe:1",
    ]
