from dataclasses import dataclass
from datetime import datetime
from pathlib import Path
from urllib.parse import urlparse
from zoneinfo import ZoneInfo

import httpx

from app.core_bridge import rc_filter_music_files
from app.media_metadata import MediaMetadataCache
from app.media_roots import MediaRoots, ensure_media_roots
from app.models import Source, SourceTestRequest
from app.models_api import SourceTestPreview, SourceTestResponse
from app.proc_utils import USER_AGENT
from app.scheduler import (
    EpisodeInfo,
    filter_content_episodes,
    filter_podcast_episodes,
)
from app.sources_cache import NasScanCache
from app.sources_media import (
    PodcastCachePort,
    ProbeFn,
    SourceResolveError,
    ffprobe_media,
    parse_m3u_text,
    parse_pls_text,
    podcast_test_response,
)
from app.sources_rss import RssFeedClient, RssFetchError


@dataclass
class _ResolverStores:
    """Bundled RSS, NAS scan, and metadata caches for SourceResolver."""

    rss: RssFeedClient
    nas_cache: NasScanCache
    metadata: MediaMetadataCache


class SourceResolver:
    """Resolves radio playlists, NAS folders, RSS feeds, and source tests."""

    def __init__(
        self,
        media_dir: Path | MediaRoots,
        local_tz: ZoneInfo,
        http_client: httpx.AsyncClient,
        probe_fn: ProbeFn = ffprobe_media,
    ) -> None:
        """Initialize resolver with injectable media dir, HTTP, and ffprobe."""
        self.media_roots = ensure_media_roots(media_dir)
        self.local_tz = local_tz
        self._http = http_client
        self._probe = probe_fn
        self._stores = _ResolverStores(
            RssFeedClient(http_client, local_tz),
            NasScanCache(self.media_roots),
            MediaMetadataCache(self.media_roots, probe_fn),
        )
        self.podcast_cache: PodcastCachePort | None = None

    @property
    def rss(self) -> RssFeedClient:
        """Return RSS feed client."""
        return self._stores.rss

    @rss.setter
    def rss(self, value: RssFeedClient) -> None:
        """Override RSS feed client (used by tests with fake clocks)."""
        self._stores.rss = value

    @property
    def nas_cache(self) -> NasScanCache:
        """Return NAS folder scan cache."""
        return self._stores.nas_cache

    @nas_cache.setter
    def nas_cache(self, value: NasScanCache) -> None:
        """Override NAS scan cache (used by tests with fake clocks)."""
        self._stores.nas_cache = value

    @property
    def metadata(self) -> MediaMetadataCache:
        """Return local file duration metadata cache."""
        return self._stores.metadata

    @property
    def media_dir(self) -> Path:
        """Return primary media root path."""
        return self.media_roots.primary

    async def resolve_radio_url(self, url: str | None) -> str:
        """Resolve .pls/.m3u URLs while passing .m3u8/direct straight."""
        if not url or not url.startswith(("http://", "https://")):
            raise SourceResolveError("invalid_url", "Invalid radio URL")
        suffix = Path(urlparse(url).path).suffix.lower()
        if suffix == ".pls":
            return await self._resolve_playlist(url, is_pls=True)
        if suffix == ".m3u":
            return await self._resolve_playlist(url, is_pls=False)
        return url

    async def _resolve_playlist(self, url: str, is_pls: bool) -> str:
        """Fetch and parse a .pls or .m3u text playlist via httpx."""
        text = await self._fetch_text(url)
        resolved = parse_pls_text(text) if is_pls else parse_m3u_text(text, url)
        if not resolved:
            raise SourceResolveError("playlist_empty", f"No stream in {url}")
        return resolved

    async def _fetch_text(self, url: str) -> str:
        """Download a small playlist file using shared USER_AGENT."""
        try:
            resp = await self._http.get(
                url,
                headers={"User-Agent": USER_AGENT},
                follow_redirects=True,
                timeout=10.0,
            )
            resp.raise_for_status()
            return resp.text
        except httpx.HTTPError as exc:
            raise SourceResolveError("stream_unreachable", str(exc)) from exc

    async def list_nas_files(
        self,
        rel_path: str,
        bypass_cache: bool = False,
    ) -> list[str]:
        """Scan a relative NAS folder off the asyncio event loop."""
        return await self.nas_cache.get_files(
            rel_path,
            bypass_cache=bypass_cache,
        )

    async def list_source_files(
        self,
        source: Source,
        bypass_cache: bool = False,
    ) -> list[str]:
        """Scan NAS files for a file Source or filtered Music Content."""
        files = await self.list_nas_files(
            source.path or "", bypass_cache=bypass_cache
        )
        if source.parent_source_id and source.content_config is not None:
            return rc_filter_music_files(files, source.content_config)
        return files

    def warm_nas_cache(self, rel_paths: list[str]) -> None:
        """Warm NAS scan cache in the background without blocking startup."""
        self.nas_cache.warm_paths(rel_paths)

    async def shutdown(self) -> None:
        """Cancel in-flight scans, probes, and podcast downloads cleanly."""
        if self.podcast_cache is not None:
            await self.podcast_cache.shutdown()
        await self.metadata.shutdown()
        await self.nas_cache.shutdown()

    async def list_folders(self) -> list[str]:
        """List relative subdirectories under media_dir up to depth 3."""
        return await self.nas_cache.get_folders()

    def resolve_file_path(self, rel_path: str) -> Path:
        """Resolve and validate a relative audio file path across roots."""
        return self.media_roots.validate_file_path(rel_path)

    async def probe_file_duration(self, rel_path: str) -> float | None:
        """Probe or return cached duration of a local NAS audio file."""
        return await self.metadata.get_or_probe(rel_path)

    async def probe_http_duration(
        self, url: str, timeout_sec: float = 5.0, is_http: bool = True
    ) -> float | None:
        """Probe duration of a stream or local cached podcast file."""
        return (await self._probe(url, timeout_sec, is_http)).duration_sec

    async def get_eligible_episodes(
        self,
        source: Source,
        played_guids: set[str],
        now: datetime,
        bypass_cache: bool = False,
    ) -> list[EpisodeInfo]:
        """Fetch RSS episodes and apply source or content episode filtering."""
        episodes = await self.rss.fetch(source.url, bypass_cache=bypass_cache)
        return filter_content_episodes(episodes, source, played_guids, now)

    async def test_source(
        self,
        req: SourceTestRequest,
        now: datetime,
    ) -> SourceTestResponse:
        """Validate and preview a radio, file, or podcast source."""
        if req.type == "file":
            return await self._test_file(req.path)
        if req.type == "podcast":
            return await self._test_podcast(req, now)
        return await self._test_radio(req.url)

    async def _test_file(self, rel_path: str | None) -> SourceTestResponse:
        """Test a local NAS folder and return its audio file count."""
        try:
            files = await self.list_nas_files(rel_path or "", bypass_cache=True)
        except SourceResolveError as exc:
            return SourceTestResponse(
                ok=False, code=exc.code, detail=exc.detail
            )
        code = "test_ok_files" if files else "folder_empty"
        return SourceTestResponse(
            ok=bool(files),
            code=code,
            preview=SourceTestPreview(file_count=len(files)),
        )

    async def _test_radio(self, url: str | None) -> SourceTestResponse:
        """Test radio URL resolution and reachability via ffprobe (7 s)."""
        try:
            resolved = await self.resolve_radio_url(url)
        except SourceResolveError as exc:
            return SourceTestResponse(
                ok=False, code=exc.code, detail=exc.detail
            )
        result = await self._probe(resolved, 7.0, True)
        code = "test_ok_radio" if result.ok else "stream_unreachable"
        return SourceTestResponse(ok=result.ok, code=code)

    async def _test_podcast(
        self,
        req: SourceTestRequest,
        now: datetime,
    ) -> SourceTestResponse:
        """Test an RSS feed bypassing cache and return episode preview."""
        try:
            episodes = await self.rss.fetch(req.url, bypass_cache=True)
        except RssFetchError as exc:
            return SourceTestResponse(
                ok=False, code=exc.code, detail=exc.detail
            )
        matched = filter_podcast_episodes(
            episodes, req.podcast_age_filter, req.podcast_order, set(), now
        )
        return podcast_test_response(matched)
