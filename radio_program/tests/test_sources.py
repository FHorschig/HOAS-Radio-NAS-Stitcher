import asyncio
from collections.abc import Awaitable, Callable
from pathlib import Path

import httpx
import pytest

from app.models import SourceTestRequest
from app.proc_utils import USER_AGENT
from app.sources import SourceResolver
from app.sources_cache import NasScanCache
from app.sources_media import ProbeResult, SourceResolveError
from app.sources_rss import parse_itunes_duration, parse_pub_date
from tests.helpers import BERLIN_TZ, berlin_dt, make_source

RSS_SAMPLE = """<?xml version="1.0" encoding="UTF-8"?>
<rss version="2.0" xmlns:itunes="http://www.itunes.com/dtds/podcast-1.0.dtd">
  <channel>
    <item>
      <guid>ep-today</guid>
      <title>Morning News</title>
      <pubDate>Mon, 02 Mar 2026 05:30:00</pubDate>
      <itunes:duration>12:30</itunes:duration>
      <enclosure url="https://cdn.example.com/ep1.mp3" type="audio/mpeg" />
    </item>
  </channel>
</rss>"""

EXPECTED_DUR_MMSS = 750.0
EXPECTED_DUR_HHMMSS = 3665.0
EXPECTED_DUR_SS = 45.0
EXPECTED_HOUR_BERLIN = 6
EXPECTED_ONE = 1
EXPECTED_TWO = 2
CACHE_TTL_SEC = 10.0
CACHE_ADVANCE_SEC = 15.0


async def _ok_probe(
    _target: str,
    _timeout: float,
    _is_http: bool,
) -> ProbeResult:
    """Fake ffprobe returning ok=True and 180 s duration."""
    return ProbeResult(ok=True, duration_sec=180.0)


async def test_radio_resolution_never_fetches_live_or_m3u8(
    tmp_path: Path,
) -> None:
    """Direct MP3 and .m3u8 bypass httpx; .pls and .m3u parse properly."""
    calls: list[str] = []

    def handler(req: httpx.Request) -> httpx.Response:
        calls.append(str(req.url))
        assert req.headers.get("User-Agent") == USER_AGENT
        if str(req.url).endswith(".pls"):
            return httpx.Response(200, text="[playlist]\nFile1=https://x/s.mp3")
        if "hls.m3u" in str(req.url):
            return httpx.Response(200, text="#EXTM3U\n#EXT-X-VERSION:3\n")
        return httpx.Response(
            200, text="\ufeff# comment\nhttps://br.de/a.mp3\n"
        )

    async with httpx.AsyncClient(
        transport=httpx.MockTransport(handler)
    ) as client:
        res = SourceResolver(tmp_path, BERLIN_TZ, client, probe_fn=_ok_probe)
        assert await res.resolve_radio_url("https://live/a.mp3") == (
            "https://live/a.mp3"
        )
        assert await res.resolve_radio_url("https://live/a.m3u8?x=1") == (
            "https://live/a.m3u8?x=1"
        )
        assert not calls
        assert (
            await res.resolve_radio_url("https://r/a.pls") == "https://x/s.mp3"
        )
        assert await res.resolve_radio_url("https://r/hls.m3u") == (
            "https://r/hls.m3u"
        )
        assert await res.resolve_radio_url("https://r/br3.m3u") == (
            "https://br.de/a.mp3"
        )


async def test_nas_scanning_skips_hidden_and_rejects_traversal(
    tmp_path: Path,
) -> None:
    """NAS scan skips .* and ._* files and blocks parent path traversal."""
    (tmp_path / "rock").mkdir()
    (tmp_path / "rock" / "song.mp3").write_bytes(b"123")
    (tmp_path / "rock" / "._song.mp3").write_bytes(b"mac")
    (tmp_path / ".hidden").mkdir()
    (tmp_path / ".hidden" / "secret.mp3").write_bytes(b"x")
    async with httpx.AsyncClient(
        transport=httpx.MockTransport(lambda _r: httpx.Response(404))
    ) as client:
        res = SourceResolver(tmp_path, BERLIN_TZ, client, probe_fn=_ok_probe)
        files = await res.list_nas_files("")
        assert files == ["rock/song.mp3"]
        folders = await res.list_folders()
        assert folders == ["", "rock"]
        with pytest.raises(SourceResolveError):
            await res.list_nas_files("../escape")


def _counting_rss_transport(counter: list[int]) -> httpx.MockTransport:
    """Create MockTransport serving RSS_SAMPLE while counting GET calls."""

    def handler(_req: httpx.Request) -> httpx.Response:
        counter.append(1)
        return httpx.Response(200, text=RSS_SAMPLE)

    return httpx.MockTransport(handler)


async def test_rss_cache_and_empty_url_guard(tmp_path: Path) -> None:
    """RSS cache hits normally and empty podcast URL fails cleanly."""
    hits: list[int] = []
    now = berlin_dt(2026, 3, 2, 8, 0)
    src = make_source("p1", "podcast", url="https://feeds.example.com/rss")
    async with httpx.AsyncClient(
        transport=_counting_rss_transport(hits)
    ) as client:
        res = SourceResolver(tmp_path, BERLIN_TZ, client, probe_fn=_ok_probe)
        bad = await res.test_source(
            SourceTestRequest(type="podcast", url=""), now
        )
        assert not bad.ok and bad.code == "invalid_url"
        assert len(await res.get_eligible_episodes(src, set(), now)) == 1
        assert len(await res.get_eligible_episodes(src, set(), now)) == 1
    assert len(hits) == EXPECTED_ONE


async def test_rss_test_source_bypasses_cache_and_previews(
    tmp_path: Path,
) -> None:
    """POST /api/sources/test bypasses 120 s RSS cache and returns preview."""
    hits: list[int] = []
    now = berlin_dt(2026, 3, 2, 8, 0)
    src = make_source("p1", "podcast", url="https://feeds.example.com/rss")
    async with httpx.AsyncClient(
        transport=_counting_rss_transport(hits)
    ) as client:
        res = SourceResolver(tmp_path, BERLIN_TZ, client, probe_fn=_ok_probe)
        await res.get_eligible_episodes(src, set(), now)
        req = SourceTestRequest(
            type="podcast", url=src.url, podcast_age_filter="today"
        )
        tested = await res.test_source(req, now)
    assert len(hits) == EXPECTED_ONE + 1 and tested.ok
    assert tested.preview.matched_episodes == EXPECTED_ONE
    assert tested.preview.next_episode is not None
    assert tested.preview.next_episode.title == "Morning News"


def test_itunes_duration_and_naive_pubdate_utc_conversion() -> None:
    """Verify SS/MM:SS/HH:MM:SS duration parsing and naive UTC -> Berlin TZ."""
    assert parse_itunes_duration("45") == EXPECTED_DUR_SS
    assert parse_itunes_duration("12:30") == EXPECTED_DUR_MMSS
    assert parse_itunes_duration("01:01:05") == EXPECTED_DUR_HHMMSS
    assert parse_itunes_duration("bad") is None
    dt = parse_pub_date("Mon, 02 Mar 2026 05:30:00", BERLIN_TZ)
    assert dt is not None and dt.hour == EXPECTED_HOUR_BERLIN


async def test_nas_cache_hit_bypass_and_stale_refresh(tmp_path: Path) -> None:
    """NAS cache returns hits, bypasses on test_source, refreshes stale."""
    clock = [0.0]
    (tmp_path / "a.mp3").write_bytes(b"1")
    now = berlin_dt(2026, 3, 2, 8, 0)
    async with httpx.AsyncClient(
        transport=httpx.MockTransport(lambda _r: httpx.Response(404))
    ) as client:
        res = SourceResolver(tmp_path, BERLIN_TZ, client, probe_fn=_ok_probe)
        res.nas_cache = NasScanCache(tmp_path, lambda: clock[0], CACHE_TTL_SEC)
        assert await res.list_nas_files("") == ["a.mp3"]
        (tmp_path / "b.mp3").write_bytes(b"2")
        assert await res.list_nas_files("") == ["a.mp3"]
        tested = await res.test_source(
            SourceTestRequest(type="file", path=""), now
        )
        assert tested.ok and tested.preview.file_count == EXPECTED_TWO
        assert await res.list_nas_files("") == ["a.mp3", "b.mp3"]
        await _verify_stale_refresh(res, tmp_path, clock)


async def _wait_equal(
    fn: Callable[[], Awaitable[list[str]]],
    expected: list[str],
) -> None:
    """Poll async list getter briefly until background refresh completes."""
    for _ in range(150):
        if await fn() == expected:
            return
        await asyncio.sleep(0.002)
    raise AssertionError(f"Timed out waiting for {expected}")


async def _verify_stale_refresh(
    res: SourceResolver,
    tmp_path: Path,
    clock: list[float],
) -> None:
    """Verify expired cache returns stale immediately and refreshes async."""
    (tmp_path / "c.mp3").write_bytes(b"3")
    clock[0] += CACHE_ADVANCE_SEC
    assert await res.list_nas_files("") == ["a.mp3", "b.mp3"]
    await _wait_equal(
        lambda: res.list_nas_files(""), ["a.mp3", "b.mp3", "c.mp3"]
    )


async def test_nas_cache_warmup_dedup_and_shutdown(tmp_path: Path) -> None:
    """warm_nas_cache preloads files in background and shutdown cleans up."""
    (tmp_path / "nested").mkdir()
    (tmp_path / "nested" / "song.mp3").write_bytes(b"1")
    async with httpx.AsyncClient(
        transport=httpx.MockTransport(lambda _r: httpx.Response(404))
    ) as client:
        res = SourceResolver(tmp_path, BERLIN_TZ, client, probe_fn=_ok_probe)
        res.warm_nas_cache(["", ""])
        assert await res.list_nas_files("") == ["nested/song.mp3"]
        await res.shutdown()


async def test_nas_folders_cache_and_stale_refresh(tmp_path: Path) -> None:
    """Folder cache hits within TTL and refreshes stale entries async."""
    clock = [0.0]
    (tmp_path / "rock").mkdir()
    async with httpx.AsyncClient(
        transport=httpx.MockTransport(lambda _r: httpx.Response(404))
    ) as client:
        res = SourceResolver(tmp_path, BERLIN_TZ, client, probe_fn=_ok_probe)
        res.nas_cache = NasScanCache(tmp_path, lambda: clock[0], CACHE_TTL_SEC)
        assert await res.list_folders() == ["", "rock"]
        (tmp_path / "jazz").mkdir()
        assert await res.list_folders() == ["", "rock"]
        clock[0] += CACHE_ADVANCE_SEC
        assert await res.list_folders() == ["", "rock"]
        await _wait_equal(res.list_folders, ["", "jazz", "rock"])
        await res.shutdown()


async def test_scan_audio_files_detects_opus_and_extended_formats(
    tmp_path: Path,
) -> None:
    """NAS scanner indexes .opus/.OPUS/.aac/.oga/.m4b/.weba and skips text."""
    for name in ("track.opus", "LOUD.OPUS", "clip.aac", "notes.txt", ".h.opus"):
        (tmp_path / name).write_bytes(b"data")
    async with httpx.AsyncClient(
        transport=httpx.MockTransport(lambda _r: httpx.Response(404))
    ) as client:
        res = SourceResolver(tmp_path, BERLIN_TZ, client, probe_fn=_ok_probe)
        found = await res.list_nas_files("", bypass_cache=True)
        assert found == ["LOUD.OPUS", "clip.aac", "track.opus"]
        await res.shutdown()
