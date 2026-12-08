import time
from collections.abc import Callable
from dataclasses import dataclass
from datetime import datetime
from zoneinfo import ZoneInfo

import httpx

from app.core_bridge import RSS_PARSE_ERR, parse_iso_dt, rc
from app.proc_utils import USER_AGENT
from app.scheduler import EpisodeInfo, episode_from_rc

RSS_CACHE_TTL_SEC = 120.0


class RssFetchError(Exception):
    """Structured error raised when fetching or parsing an RSS feed fails."""

    def __init__(self, code: str, detail: str) -> None:
        """Store i18n error code and diagnostic detail."""
        super().__init__(detail)
        self.code = code
        self.detail = detail


@dataclass(frozen=True)
class _CacheEntry:
    """Cached parsed episodes with monotonic expiration timestamp."""

    expires_at: float
    episodes: list[EpisodeInfo]


def parse_itunes_duration(raw: str | None) -> float | None:
    """Parse <itunes:duration> via shared Rust core."""
    if raw is None:
        return None
    return rc.parse_itunes_duration(raw)


def parse_pub_date(raw: str | None, local_tz: ZoneInfo) -> datetime | None:
    """Parse RFC-2822 pubDate via shared Rust core and convert to local_tz."""
    if not raw:
        return None
    iso = rc.parse_pub_date(raw, str(getattr(local_tz, "key", "UTC")))
    return parse_iso_dt(iso, local_tz)


def parse_rss_xml(xml_text: str, local_tz: ZoneInfo) -> list[EpisodeInfo]:
    """Parse RSS XML string into valid EpisodeInfo entries via Rust core."""
    tz_name = str(getattr(local_tz, "key", "UTC"))
    try:
        items = rc.parse_rss_xml(xml_text, tz_name)
    except RSS_PARSE_ERR as exc:
        raise RssFetchError("rss_parse_error", str(exc)) from exc
    return [episode_from_rc(ep, local_tz) for ep in items]


class RssFeedClient:
    """Fetches and caches parsed RSS feeds with 120 s in-memory TTL."""

    def __init__(
        self,
        http_client: httpx.AsyncClient,
        local_tz: ZoneInfo,
        mono_fn: Callable[[], float] = time.monotonic,
        ttl_sec: float = RSS_CACHE_TTL_SEC,
    ) -> None:
        """Initialize RSS client with injectable HTTP client and clock."""
        self._http = http_client
        self._tz = local_tz
        self._mono = mono_fn
        self._ttl = ttl_sec
        self._cache: dict[str, _CacheEntry] = {}

    async def fetch(
        self,
        url: str | None,
        bypass_cache: bool = False,
    ) -> list[EpisodeInfo]:
        """Return parsed episodes from cache or network."""
        if not url or not url.startswith(("http://", "https://")):
            raise RssFetchError("invalid_url", "Missing or invalid RSS URL")
        if not bypass_cache:
            cached = self._get_cached(url)
            if cached is not None:
                return cached
        episodes = await self._download_and_parse(url)
        self._cache[url] = _CacheEntry(self._mono() + self._ttl, episodes)
        return episodes

    def _get_cached(self, url: str) -> list[EpisodeInfo] | None:
        """Return unexpired cached episodes or None."""
        entry = self._cache.get(url)
        if entry is None or self._mono() >= entry.expires_at:
            return None
        return entry.episodes

    async def _download_and_parse(self, url: str) -> list[EpisodeInfo]:
        """Download RSS feed via httpx and parse items."""
        headers = {"User-Agent": USER_AGENT}
        try:
            resp = await self._http.get(
                url,
                headers=headers,
                follow_redirects=True,
                timeout=10.0,
            )
            resp.raise_for_status()
        except httpx.HTTPError as exc:
            raise RssFetchError("rss_fetch_failed", str(exc)) from exc
        return parse_rss_xml(resp.text, self._tz)
