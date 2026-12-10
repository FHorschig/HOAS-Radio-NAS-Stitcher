import asyncio
import hashlib
import os
from dataclasses import dataclass
from pathlib import Path
from urllib.parse import urlparse

import httpx

from app.db_podcast_cache import CachedEpisodeUpsert
from app.models import Source
from app.models_cache import (
    CachedEpisodeItem,
    ContentPrecacheResponse,
    ContentPrecacheStatusResponse,
    PodcastCacheKey,
    PodcastCacheListResponse,
)
from app.proc_utils import USER_AGENT
from app.scheduler import EpisodeInfo

AUDIO_EXTS = {".mp3", ".m4a", ".aac", ".ogg", ".opus", ".wav", ".flac"}
DEFAULT_MAX_EPISODES_PER_CONTENT = 20
DEFAULT_MAX_CACHE_BYTES = 1024 * 1024 * 1024
DEFAULT_MAX_EPISODE_BYTES = 250 * 1024 * 1024
WRITE_BUFFER_BYTES = 65_536


@dataclass(frozen=True)
class PodcastCacheLimits:
    """Episode count and storage limits enforced on pre-cache downloads."""

    max_episodes_per_content: int = DEFAULT_MAX_EPISODES_PER_CONTENT
    max_total_bytes: int = DEFAULT_MAX_CACHE_BYTES
    max_episode_bytes: int = DEFAULT_MAX_EPISODE_BYTES


@dataclass(frozen=True)
class CachedTarget:
    """Target identity and filename for downloading a cached podcast file."""

    source_id: str
    episode: EpisodeInfo
    file_name: str


class EpisodeSizeLimitError(OSError):
    """Raised when an episode download exceeds configured size caps."""


def _safe_audio_ext(url: str) -> str:
    """Return a validated lowercase audio extension from URL or .mp3."""
    ext = Path(urlparse(url).path).suffix.lower()
    return ext if ext in AUDIO_EXTS else ".mp3"


def cache_file_name(source_id: str, guid: str, url: str) -> str:
    """Build collision-free deterministic filename for a cached episode."""
    digest = hashlib.sha256(f"{source_id}\n{guid}".encode()).hexdigest()[:24]
    return f"{digest}{_safe_audio_ext(url)}"


def _write_chunk(path: Path, data: bytes, append: bool) -> None:
    """Write buffered audio bytes synchronously inside a worker thread."""
    with path.open("ab" if append else "wb") as handle:
        handle.write(data)


async def _flush_buf(tmp: Path, buf: bytearray, wrote_any: bool) -> bool:
    """Flush accumulated download buffer to disk via asyncio.to_thread."""
    if not buf:
        return wrote_any
    await asyncio.to_thread(_write_chunk, tmp, bytes(buf), wrote_any)
    buf.clear()
    return True


def _append_chunk(
    buf: bytearray, size: int, chunk: bytes, max_bytes: int
) -> int:
    """Validate cumulative byte cap and append chunk into write buffer."""
    size += len(chunk)
    if size > max_bytes:
        raise EpisodeSizeLimitError("Episode exceeds cache size limit")
    buf.extend(chunk)
    return size


async def _copy_stream(resp: httpx.Response, tmp: Path, max_bytes: int) -> int:
    """Stream HTTP body into tmp with off-loop buffered disk writes."""
    buf, size, wrote_any = bytearray(), 0, False
    async for chunk in resp.aiter_bytes():
        size = _append_chunk(buf, size, chunk, max_bytes)
        if len(buf) >= WRITE_BUFFER_BYTES:
            wrote_any = await _flush_buf(tmp, buf, wrote_any)
    await _flush_buf(tmp, buf, wrote_any)
    return size


async def _stream_to_tmp(
    http: httpx.AsyncClient, url: str, tmp: Path, max_bytes: int
) -> int:
    """Fetch HTTP audio stream into temporary .part file; reject empty."""
    async with http.stream(
        "GET",
        url,
        headers={"User-Agent": USER_AGENT},
        follow_redirects=True,
        timeout=60.0,
    ) as resp:
        resp.raise_for_status()
        size = await _copy_stream(resp, tmp, max_bytes)
    if size <= 0:
        raise OSError("Empty podcast audio response")
    return size


async def _stream_and_replace(
    http: httpx.AsyncClient, url: str, paths: tuple[Path, Path], max_bytes: int
) -> int:
    """Stream to tmp then atomically move to destination."""
    tmp, dest = paths
    size = await _stream_to_tmp(http, url, tmp, max_bytes)
    await asyncio.to_thread(os.replace, tmp, dest)
    return size


async def download_audio_file(
    http: httpx.AsyncClient,
    url: str,
    dest: Path,
    max_bytes: int = DEFAULT_MAX_EPISODE_BYTES,
) -> int:
    """Stream podcast audio into dest atomically, always cleaning .part."""
    tmp = dest.with_suffix(f"{dest.suffix}.part")
    try:
        return await _stream_and_replace(http, url, (tmp, dest), max_bytes)
    finally:
        tmp.unlink(missing_ok=True)


def remove_cached_files(cache_dir: Path, names: list[str]) -> int:
    """Delete cached episode files from disk and return freed byte count."""
    freed = 0
    for name in names:
        target = cache_dir / name
        if target.is_file():
            freed += target.stat().st_size
            target.unlink(missing_ok=True)
    return freed


def matches_cache_key(
    item: CachedEpisodeItem, exclude: PodcastCacheKey | None
) -> bool:
    """Return True when cached item matches the optional excluded key."""
    if exclude is None:
        return False
    return (
        item.source_id == exclude.source_id
        and item.episode_guid == exclude.episode_guid
    )


def precache_contents(sources: list[Source]) -> list[Source]:
    """Filter Source list to podcast Contents with precache_episodes on."""
    return [
        src
        for src in sources
        if src.type == "podcast"
        and src.content_config is not None
        and src.content_config.precache_episodes
    ]


def stats_to_response(stats: list[int]) -> ContentPrecacheResponse:
    """Convert [downloaded, cached, failed] counters into response model."""
    return ContentPrecacheResponse(
        downloaded_count=stats[0],
        cached_count=stats[1],
        failed_count=stats[2],
    )


def done_precache_status(
    content_id: str, res: ContentPrecacheResponse
) -> ContentPrecacheStatusResponse:
    """Build completed ContentPrecacheStatusResponse from sync result."""
    return ContentPrecacheStatusResponse(
        content_id=content_id,
        status="done",
        downloaded_count=res.downloaded_count,
        cached_count=res.cached_count,
        failed_count=res.failed_count,
    )


def calc_download_cap(limits: PodcastCacheLimits, used: int) -> int:
    """Return max allowed bytes for next download or 0 if cache is full."""
    rem = limits.max_total_bytes - used
    return 0 if rem <= 0 else min(limits.max_episode_bytes, rem)


def build_cache_upsert(target: CachedTarget, size: int) -> CachedEpisodeUpsert:
    """Create CachedEpisodeUpsert DB parameter record from CachedTarget."""
    return CachedEpisodeUpsert(
        source_id=target.source_id,
        file_name=target.file_name,
        file_size_bytes=size,
        episode=target.episode,
    )


def played_cache_keys(
    items: list[CachedEpisodeItem], exclude: PodcastCacheKey | None
) -> list[PodcastCacheKey]:
    """Collect PodcastCacheKey entries for already-played cached items."""
    return [
        PodcastCacheKey(source_id=it.source_id, episode_guid=it.episode_guid)
        for it in items
        if it.is_played and not matches_cache_key(it, exclude)
    ]


def build_cache_list_response(
    items: list[CachedEpisodeItem], auto_del: bool
) -> PodcastCacheListResponse:
    """Build PodcastCacheListResponse summarizing items and byte size."""
    total = sum(max(0, item.file_size_bytes) for item in items)
    return PodcastCacheListResponse(
        episodes=items,
        total_bytes=total,
        auto_delete_played_episodes=auto_del,
    )
