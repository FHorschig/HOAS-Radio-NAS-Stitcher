import email.utils
import time
import xml.etree.ElementTree as ET
from collections.abc import Callable
from dataclasses import dataclass
from datetime import datetime, timezone
from zoneinfo import ZoneInfo

import httpx

from app.proc_utils import USER_AGENT
from app.scheduler import EpisodeInfo

ITUNES_NS = "http://www.itunes.com/dtds/podcast-1.0.dtd"
ITUNES_DURATION_TAG = f"{{{ITUNES_NS}}}duration"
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
    """Parse <itunes:duration> supporting SS, MM:SS, and HH:MM:SS."""
    if not raw or not raw.strip():
        return None
    parts = raw.strip().split(":")
    try:
        nums = [float(p) for p in parts]
    except ValueError:
        return None
    return _combine_duration_parts(nums)


MM_SS_PARTS = 2
HH_MM_SS_PARTS = 3


def _combine_duration_parts(nums: list[float]) -> float | None:
    """Convert 1-, 2-, or 3-part duration numbers into positive seconds."""
    if len(nums) == 1:
        total = nums[0]
    elif len(nums) == MM_SS_PARTS:
        total = nums[0] * 60 + nums[1]
    elif len(nums) == HH_MM_SS_PARTS:
        total = nums[0] * 3600 + nums[1] * 60 + nums[2]
    else:
        return None
    return total if total > 0 else None


def parse_pub_date(raw: str | None, local_tz: ZoneInfo) -> datetime | None:
    """Parse RFC-2822 pubDate, attaching UTC if naive, then convert to TZ."""
    if not raw or not raw.strip():
        return None
    try:
        parsed = email.utils.parsedate_to_datetime(raw.strip())
    except (TypeError, ValueError, IndexError):
        return None
    if parsed.tzinfo is None:
        parsed = parsed.replace(tzinfo=timezone.utc)
    return parsed.astimezone(local_tz)


def _enclosure_url(item: ET.Element) -> str | None:
    """Return validated HTTP(S) enclosure URL from an RSS item or None."""
    enclosure = item.find("enclosure")
    url = (
        (enclosure.attrib.get("url") or "").strip()
        if enclosure is not None
        else ""
    )
    return url if url.startswith(("http://", "https://")) else None


def _parse_item(item: ET.Element, local_tz: ZoneInfo) -> EpisodeInfo | None:
    """Parse one RSS <item> element into an EpisodeInfo if playable."""
    url = _enclosure_url(item)
    if url is None:
        return None
    guid_text = (item.findtext("guid") or "").strip() or url
    title = (item.findtext("title") or "").strip() or guid_text
    pub_at = parse_pub_date(item.findtext("pubDate"), local_tz)
    dur = parse_itunes_duration(item.findtext(ITUNES_DURATION_TAG))
    return EpisodeInfo(guid_text, title, url, pub_at, dur)


def parse_rss_xml(xml_text: str, local_tz: ZoneInfo) -> list[EpisodeInfo]:
    """Parse RSS XML string into a list of valid EpisodeInfo entries."""
    try:
        root = ET.fromstring(xml_text)
    except ET.ParseError as exc:
        raise RssFetchError("rss_parse_error", str(exc)) from exc
    items = root.findall("./channel/item")
    return [ep for item in items if (ep := _parse_item(item, local_tz))]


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
