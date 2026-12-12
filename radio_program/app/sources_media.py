import asyncio
import json
import os
from collections.abc import Awaitable, Callable
from dataclasses import dataclass
from pathlib import Path
from typing import Protocol

from app.core_bridge import rc
from app.models_api import (
    NextEpisodePreview,
    SourceTestPreview,
    SourceTestResponse,
)
from app.proc_utils import USER_AGENT, AsyncProcess, kill_proc
from app.scheduler import EpisodeInfo

AUDIO_EXTENSIONS = frozenset(
    {
        ".mp3",
        ".flac",
        ".m4a",
        ".m4b",
        ".aac",
        ".ogg",
        ".oga",
        ".opus",
        ".wav",
        ".weba",
        ".webm",
    }
)
MAX_FOLDER_DEPTH = 3


@dataclass(frozen=True)
class ProbeResult:
    """Result of probing a media file or stream with ffprobe."""

    ok: bool
    duration_sec: float | None = None


ProbeFn = Callable[[str, float, bool], Awaitable[ProbeResult]]


class PodcastCachePort(Protocol):
    """Typed port connecting SourceResolver/engine to PodcastCacheManager."""

    async def resolve_cached_path(
        self, source_id: str, guid: str
    ) -> Path | None:
        """Return existing local audio Path for (source_id, guid) or None."""

    async def auto_delete_if_enabled(
        self, source_id: str, episode_guid: str
    ) -> bool:
        """Delete cached episode when auto-delete setting is active."""

    async def shutdown(self) -> None:
        """Cancel any pending background downloads."""


def podcast_test_response(matched: list[EpisodeInfo]) -> SourceTestResponse:
    """Build SourceTestResponse preview for matched podcast episodes."""
    if not matched:
        return SourceTestResponse(
            ok=True,
            code="test_ok_podcast_empty",
            preview=SourceTestPreview(matched_episodes=0),
        )
    nxt = matched[0]
    pub_iso = nxt.published_at.isoformat() if nxt.published_at else None
    preview = SourceTestPreview(
        matched_episodes=len(matched),
        next_episode=NextEpisodePreview(title=nxt.title, published_at=pub_iso),
    )
    return SourceTestResponse(ok=True, code="test_ok_podcast", preview=preview)


class SourceResolveError(Exception):
    """Structured error raised when resolving a media source fails."""

    def __init__(self, code: str, detail: str) -> None:
        """Initialize resolve error with i18n code and detail."""
        super().__init__(detail)
        self.code = code
        self.detail = detail


def validate_media_subpath(media_dir: Path, rel_path: str | None) -> Path:
    """Resolve and verify rel_path stays strictly inside media_dir."""
    if rel_path is None or Path(rel_path).is_absolute():
        raise SourceResolveError("invalid_path", "Relative path is required")
    root = media_dir.resolve()
    target = (root / rel_path).resolve()
    if not target.is_relative_to(root):
        raise SourceResolveError("invalid_path", "Path escapes media directory")
    return target


def _is_hidden(name: str) -> bool:
    """Return True for hidden files/dirs (.*) and macOS forks (._*)."""
    return name.startswith(".")


def _is_audio_file(filename: str) -> bool:
    """Return True if filename is a non-hidden supported audio file."""
    if _is_hidden(filename):
        return False
    return Path(filename).suffix.lower() in AUDIO_EXTENSIONS


def scan_audio_files(media_dir: Path, rel_path: str) -> list[str]:
    """Recursively list audio files relative to media_dir, skipping hidden."""
    target = validate_media_subpath(media_dir, rel_path)
    if not target.is_dir():
        return []
    return _walk_audio(media_dir.resolve(), target)


def _rel_dir_prefix(root: Path, cur_root: str) -> str:
    """Return POSIX relative directory prefix with trailing slash or ''."""
    rel = Path(cur_root).relative_to(root).as_posix()
    return "" if rel == "." else f"{rel}/"


def _walk_audio(root: Path, target: Path) -> list[str]:
    """Walk target directory collecting sorted relative audio paths."""
    found: list[str] = []
    for cur_root, dirs, files in os.walk(target):
        dirs[:] = sorted(d for d in dirs if not _is_hidden(d))
        prefix = _rel_dir_prefix(root, cur_root)
        found.extend(
            f"{prefix}{fname}"
            for fname in sorted(files)
            if _is_audio_file(fname)
        )
    return found


def list_media_folders(
    media_dir: Path,
    max_depth: int = MAX_FOLDER_DEPTH,
) -> list[str]:
    """List subdirectories relative to media_dir up to max_depth."""
    root = media_dir.resolve()
    folders = [""]
    if not root.is_dir():
        return folders
    _collect_folders(str(root), "", 0, folders, max_depth)
    return folders


def _collect_folders(
    current: str,
    prefix: str,
    depth: int,
    out: list[str],
    max_depth: int = MAX_FOLDER_DEPTH,
) -> None:
    """Recursively append non-hidden subdirectories up to max_depth."""
    if depth >= max_depth:
        return
    for name in _sorted_subdirs(current):
        rel = f"{prefix}{name}"
        out.append(rel)
        child = os.path.join(current, name)
        _collect_folders(child, f"{rel}/", depth + 1, out, max_depth)


def _sorted_subdirs(current: str) -> list[str]:
    """Return sorted non-hidden subdirectory names via os.scandir."""
    with os.scandir(current) as entries:
        return sorted(
            e.name
            for e in entries
            if not _is_hidden(e.name) and e.is_dir(follow_symlinks=False)
        )


def parse_pls_text(text: str) -> str | None:
    """Extract the first HTTP(S) FileN= URL from a .pls playlist."""
    return rc.parse_pls_text(text)


def parse_m3u_text(text: str, original_url: str) -> str | None:
    """Parse plain .m3u playlist or return original_url for HLS manifests."""
    return rc.parse_m3u_text(text, original_url)


_FFPROBE_BASE = (
    "ffprobe -v error -probesize 131072 -analyzeduration 500000 "
    "-print_format json -show_format"
).split()


def _build_ffprobe_cmd(target: str, is_http: bool) -> list[str]:
    """Build ffprobe command for local files or HTTP(S) streams."""
    cmd = list(_FFPROBE_BASE)
    if is_http:
        cmd.extend(["-user_agent", USER_AGENT])
    cmd.append(target)
    return cmd


def _extract_duration(stdout: bytes) -> float | None:
    """Parse positive float duration from ffprobe JSON stdout."""
    try:
        payload = json.loads(stdout.decode("utf-8", errors="ignore"))
        raw = payload.get("format", {}).get("duration")
        val = float(raw) if raw is not None else None
        return val if val is not None and val > 0 else None
    except (ValueError, TypeError, AttributeError):
        return None


async def ffprobe_media(
    target: str,
    timeout_sec: float = 3.0,
    is_http: bool = False,
) -> ProbeResult:
    """Probe media reachability and optional duration via ffprobe."""
    proc = await asyncio.create_subprocess_exec(
        *_build_ffprobe_cmd(target, is_http),
        stdin=asyncio.subprocess.DEVNULL,
        stdout=asyncio.subprocess.PIPE,
        stderr=asyncio.subprocess.DEVNULL,
    )
    return await _read_probe(proc, timeout_sec)


async def _read_probe(
    proc: AsyncProcess,
    timeout_sec: float,
) -> ProbeResult:
    """Wait for ffprobe with timeout and return ProbeResult."""
    try:
        stdout, _ = await asyncio.wait_for(
            proc.communicate(),
            timeout=timeout_sec,
        )
    except asyncio.TimeoutError:
        await kill_proc(proc)
        return ProbeResult(ok=False)
    if proc.returncode != 0:
        return ProbeResult(ok=False)
    return ProbeResult(ok=True, duration_sec=_extract_duration(stdout))
