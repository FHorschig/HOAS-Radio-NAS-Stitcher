import asyncio
import json
import logging
from dataclasses import dataclass
from pathlib import Path
from typing import Mapping

from app.proc_utils import AsyncProcess, kill_proc

LOGGER = logging.getLogger(__name__)

AUDIO_MIME_TYPES: dict[str, str] = {
    ".mp3": "audio/mpeg",
    ".flac": "audio/flac",
    ".m4a": "audio/mp4",
    ".m4b": "audio/mp4",
    ".aac": "audio/aac",
    ".ogg": "audio/ogg",
    ".oga": "audio/ogg",
    ".opus": "audio/ogg",
    ".wav": "audio/wav",
    ".weba": "audio/webm",
    ".webm": "audio/webm",
}

_FFPROBE_CMD = ("ffprobe", "-v", "error", "-print_format", "json")
_FORMAT_LABELS = {"mp3": "MP3", "flac": "FLAC", "ogg": "OGG", "wav": "WAV"}


@dataclass(frozen=True)
class SongTags:
    """Optional descriptive ID3/Vorbis metadata tags for one song."""

    title: str | None = None
    artist: str | None = None
    album: str | None = None
    year: str | None = None
    genre: str | None = None


@dataclass(frozen=True)
class SongAudioInfo:
    """Probed audio container metadata and nested tags for one song."""

    duration_sec: float | None = None
    format_name: str | None = None
    bitrate_kbps: int | None = None
    tags: SongTags = SongTags()


def audio_mime_for(path: Path) -> str:
    """Return browser-playable MIME type for a local audio file suffix."""
    return AUDIO_MIME_TYPES.get(path.suffix.lower(), "application/octet-stream")


def _clean_tag(tags: Mapping[str, object], *keys: str) -> str | None:
    """Extract first non-empty lowercase-matched tag value."""
    for key in keys:
        raw = tags.get(key)
        text = str(raw).strip() if raw is not None else ""
        if text:
            return text
    return None


def _parse_pos_float(raw: object) -> float | None:
    """Parse strictly positive float value or return None."""
    try:
        val = float(str(raw)) if raw is not None else 0.0
    except (ValueError, TypeError):
        return None
    return val if val > 0.0 else None


def _parse_bitrate_kbps(raw: object) -> int | None:
    """Convert raw ffprobe bit_rate (bps) into rounded kbps."""
    bps = _parse_pos_float(raw)
    return int(round(bps / 1000.0)) if bps is not None else None


def _format_label(raw_fmt: object, suffix: str) -> str:
    """Map ffprobe format_name or file suffix into a concise display label."""
    text = str(raw_fmt or "").lower()
    for token, label in _FORMAT_LABELS.items():
        if token in text:
            return label
    clean_ext = suffix.lstrip(".").upper()
    return clean_ext or text.upper() or "AUDIO"


def _parse_probe_stdout(stdout: bytes, suffix: str) -> SongAudioInfo:
    """Decode ffprobe JSON output into SongAudioInfo safely."""
    try:
        payload = json.loads(stdout.decode("utf-8", errors="ignore"))
        fmt = payload.get("format") or {}
        raw_tags = fmt.get("tags") or {}
        tags = {str(k).lower(): v for k, v in raw_tags.items()}
    except (ValueError, TypeError, AttributeError):
        return SongAudioInfo(format_name=_format_label("", suffix))
    return _info_from_format(fmt, tags, suffix)


def _info_from_format(
    fmt: Mapping[str, object],
    tags: Mapping[str, object],
    suffix: str,
) -> SongAudioInfo:
    """Construct SongAudioInfo from parsed ffprobe format and tag dicts."""
    return SongAudioInfo(
        duration_sec=_parse_pos_float(fmt.get("duration")),
        format_name=_format_label(fmt.get("format_name"), suffix),
        bitrate_kbps=_parse_bitrate_kbps(fmt.get("bit_rate")),
        tags=SongTags(
            title=_clean_tag(tags, "title"),
            artist=_clean_tag(tags, "artist", "album_artist"),
            album=_clean_tag(tags, "album"),
            year=_clean_tag(tags, "date", "year"),
            genre=_clean_tag(tags, "genre"),
        ),
    )


async def _wait_probe(
    proc: AsyncProcess, timeout_sec: float, suffix: str
) -> SongAudioInfo:
    """Await ffprobe stdout with kill_proc timeout guard."""
    try:
        stdout, _ = await asyncio.wait_for(
            proc.communicate(), timeout=timeout_sec
        )
    except asyncio.TimeoutError:
        await kill_proc(proc)
        return SongAudioInfo(format_name=_format_label("", suffix))
    if proc.returncode != 0:
        return SongAudioInfo(format_name=_format_label("", suffix))
    return _parse_probe_stdout(stdout, suffix)


async def probe_song_info(
    full_path: Path, timeout_sec: float = 3.0
) -> SongAudioInfo:
    """Probe local audio file metadata, bitrate, duration, and tags."""
    suffix = full_path.suffix.lower()
    try:
        proc = await asyncio.create_subprocess_exec(
            *_FFPROBE_CMD,
            "-show_format",
            str(full_path),
            stdin=asyncio.subprocess.DEVNULL,
            stdout=asyncio.subprocess.PIPE,
            stderr=asyncio.subprocess.DEVNULL,
        )
    except OSError as exc:
        LOGGER.warning("ffprobe unavailable for %s: %s", full_path, exc)
        return SongAudioInfo(format_name=_format_label("", suffix))
    return await _wait_probe(proc, timeout_sec, suffix)
