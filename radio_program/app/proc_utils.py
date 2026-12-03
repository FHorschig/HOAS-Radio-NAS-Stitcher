import asyncio
import logging
from typing import Protocol

LOGGER = logging.getLogger(__name__)
USER_AGENT = "Mozilla/5.0 (compatible; RadioProgramStitcher/0.1)"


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


async def kill_proc(proc: AsyncProcess | None, wait_sec: float = 2.0) -> None:
    """Terminate a subprocess gracefully, escalating to kill after timeout."""
    if proc is None or proc.returncode is not None:
        return
    if not _send_terminate(proc):
        return
    try:
        await asyncio.wait_for(proc.wait(), timeout=wait_sec)
    except asyncio.TimeoutError:
        await _force_kill(proc)


def _send_terminate(proc: AsyncProcess) -> bool:
    """Send SIGTERM, returning False if the process already exited."""
    try:
        proc.terminate()
        return True
    except ProcessLookupError:
        return False


async def _force_kill(proc: AsyncProcess) -> None:
    """Send SIGKILL and reap the subprocess."""
    try:
        proc.kill()
        await proc.wait()
    except ProcessLookupError:
        LOGGER.debug("Process already exited before kill")


async def cancel_task(task: asyncio.Task[None] | None) -> None:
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


def build_http_input_cmd(url: str) -> list[str]:
    """Build FFmpeg decoder command for HTTP(S) radio/podcast streams."""
    return [
        "ffmpeg",
        "-nostdin",
        "-loglevel",
        "error",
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


def build_file_input_cmd(file_path: str) -> list[str]:
    """Build FFmpeg decoder command for local NAS audio files."""
    return [
        "ffmpeg",
        "-nostdin",
        "-loglevel",
        "error",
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
