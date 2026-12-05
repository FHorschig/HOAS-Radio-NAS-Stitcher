from pathlib import Path

import httpx
import pytest

from app.media_roots import MediaRoots
from app.models import SourceTestRequest
from app.sources import SourceResolver
from app.sources_media import ProbeResult, SourceResolveError
from tests.helpers import BERLIN_TZ, berlin_dt

EXPECTED_THREE = 3
EXPECTED_TWO = 2
EXPECTED_DUR_SEC = 60.0


async def _ok_probe(
    _target: str,
    _timeout: float,
    _is_http: bool,
) -> ProbeResult:
    """Fake ffprobe returning ok=True and 60 s duration."""
    return ProbeResult(ok=True, duration_sec=EXPECTED_DUR_SEC)


def test_single_root_env_is_backward_compatible(tmp_path: Path) -> None:
    """Single-path MEDIA_DIR behaves identically without alias prefixes."""
    (tmp_path / "rock").mkdir()
    (tmp_path / "rock" / "a.mp3").write_bytes(b"1")
    roots = MediaRoots.from_env(str(tmp_path))
    assert not roots.is_multi
    assert roots.primary == tmp_path
    assert roots.scan_audio_files("") == ["rock/a.mp3"]
    assert roots.list_media_folders() == ["", "rock"]
    assert roots.validate_file_path("rock/a.mp3") == (
        tmp_path.resolve() / "rock" / "a.mp3"
    )
    with pytest.raises(SourceResolveError):
        roots.validate_dir_path("../escape")


def test_multi_root_named_and_dedup_aliases(tmp_path: Path) -> None:
    """Colon-separated MEDIA_DIR supports aliases and deduplicates names."""
    dir_a = tmp_path / "a" / "music"
    dir_b = tmp_path / "b" / "music"
    dir_a.mkdir(parents=True)
    dir_b.mkdir(parents=True)
    named = MediaRoots.from_env(f"perm={dir_a}:lib={dir_b}")
    assert named.is_multi
    assert named.named_roots == (("perm", dir_a), ("lib", dir_b))
    dedup = MediaRoots.from_env(f"{dir_a}:{dir_b}")
    assert dedup.named_roots == (("music", dir_a), ("music_2", dir_b))


def test_multi_root_scan_folders_and_traversal_guard(tmp_path: Path) -> None:
    """Multi-root scans prefix aliases and enforce strict containment."""
    perm = tmp_path / "perm"
    lib = tmp_path / "lib"
    (perm / "jingles").mkdir(parents=True)
    (lib / "rock" / "90s" / "deep").mkdir(parents=True)
    (perm / "jingles" / "intro.mp3").write_bytes(b"1")
    (lib / "rock" / "90s" / "song.mp3").write_bytes(b"2")
    roots = MediaRoots.from_env(f"perm={perm}:lib={lib}")
    assert roots.list_media_folders() == [
        "",
        "perm",
        "perm/jingles",
        "lib",
        "lib/rock",
        "lib/rock/90s",
    ]
    assert roots.scan_audio_files("") == [
        "lib/rock/90s/song.mp3",
        "perm/jingles/intro.mp3",
    ]
    assert roots.scan_audio_files("perm") == ["perm/jingles/intro.mp3"]
    assert roots.validate_file_path("lib/rock/90s/song.mp3") == (
        lib.resolve() / "rock" / "90s" / "song.mp3"
    )
    for bad in ("perm/../escape", "unknown/a.mp3", "/etc/passwd"):
        with pytest.raises(SourceResolveError):
            roots.validate_file_path(bad)


def _seed_two_roots(tmp_path: Path) -> MediaRoots:
    """Create two separate root directories with sample MP3 files."""
    perm = tmp_path / "perm"
    lib = tmp_path / "lib"
    perm.mkdir()
    (lib / "rock").mkdir(parents=True)
    (perm / "jingle.mp3").write_bytes(b"1")
    (lib / "rock" / "a.mp3").write_bytes(b"2")
    (lib / "rock" / "b.mp3").write_bytes(b"3")
    return MediaRoots.from_env(f"perm={perm}:lib={lib}")


async def test_source_resolver_with_multiple_media_roots(
    tmp_path: Path,
) -> None:
    """SourceResolver exposes folders, scans, tests, and probes across roots."""
    roots = _seed_two_roots(tmp_path)
    now = berlin_dt(2026, 3, 2, 8, 0)
    async with httpx.AsyncClient(
        transport=httpx.MockTransport(lambda _r: httpx.Response(404))
    ) as client:
        res = SourceResolver(roots, BERLIN_TZ, client, probe_fn=_ok_probe)
        assert await res.list_folders() == ["", "perm", "lib", "lib/rock"]
        assert await res.list_nas_files("perm") == ["perm/jingle.mp3"]
        assert len(await res.list_nas_files("")) == EXPECTED_THREE
        tested = await res.test_source(
            SourceTestRequest(type="file", path="lib"), now
        )
        assert tested.ok and tested.preview.file_count == EXPECTED_TWO
        assert await res.probe_file_duration("lib/rock/a.mp3") == (
            EXPECTED_DUR_SEC
        )
        await res.shutdown()
