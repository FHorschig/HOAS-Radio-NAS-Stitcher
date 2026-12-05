import asyncio
import json
import os
import re
from collections.abc import Awaitable, Callable
from dataclasses import dataclass
from pathlib import Path

from app.proc_utils import USER_AGENT, AsyncProcess, kill_proc

AUDIO_EXTENSIONS = frozenset({".mp3", ".flac", ".m4a", ".ogg", ".wav"})
PLS_FILE_RE = re.compile(r"^File\d+=(https?://.+)$", re.IGNORECASE)
MAX_FOLDER_DEPTH = 3


@dataclass(frozen=True)
class ProbeResult:
    """Result of probing a media file or stream with ffprobe."""

    ok: bool
    duration_sec: float | None = None


ProbeFn = Callable[[str, float, bool], Awaitable[ProbeResult]]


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
    for line in text.splitlines():
        match = PLS_FILE_RE.match(line.strip())
        if match:
            return match.group(1).strip()
    return None


def parse_m3u_text(text: str, original_url: str) -> str | None:
    """Parse plain .m3u playlist or return original_url for HLS manifests."""
    cleaned = text.lstrip("\ufeff")
    if "#EXT-X-" in cleaned:
        return original_url
    for raw in cleaned.splitlines():
        line = raw.strip()
        if (
            line
            and not line.startswith("#")
            and line.startswith(("http://", "https://"))
        ):
            return line
    return None


def _build_ffprobe_cmd(target: str, is_http: bool) -> list[str]:
    """Build ffprobe command for local files or HTTP(S) streams."""
    cmd = ["ffprobe", "-v", "error", "-print_format", "json", "-show_format"]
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
