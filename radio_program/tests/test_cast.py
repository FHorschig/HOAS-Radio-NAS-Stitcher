import json
from pathlib import Path
from types import SimpleNamespace

import httpx
import pytest

from app.cast import CastManager
from app.cast_ha import HaCastBackend
from app.cast_lan import LanCastBackend
from app.config import (
    load_config,
    resolve_lan_host,
    resolve_stream_url,
    resolve_timezone,
)

STREAM_URL = "http://192.168.1.50:8000/stream.mp3"
EXPECTED_TWO = 2


def _ha_mock_transport(
    recorded: list[tuple[str, str, dict[str, object]]],
) -> httpx.MockTransport:
    """Create MockTransport simulating HA Core /states, /template, services."""

    def handler(req: httpx.Request) -> httpx.Response:
        assert req.headers.get("Authorization") == "Bearer test-token"
        if req.url.path.endswith("/states"):
            return httpx.Response(200, json=_sample_ha_states())
        if req.url.path.endswith("/template"):
            return httpx.Response(
                200, text=json.dumps(["media_player.nest_kitchen"])
            )
        recorded.append((req.method, req.url.path, json.loads(req.content)))
        return httpx.Response(200, json=[])

    return httpx.MockTransport(handler)


async def test_ha_cast_backend_list_play_stop() -> None:
    """Verify HA Core API auth, bitmask filtering, Cast sort, and flat JSON."""
    recorded: list[tuple[str, str, dict[str, object]]] = []
    async with httpx.AsyncClient(
        transport=_ha_mock_transport(recorded)
    ) as client:
        mgr = CastManager(STREAM_URL, HaCastBackend("test-token", client))
        resp = await mgr.list_devices()
        assert resp.backend == "ha" and len(resp.devices) == EXPECTED_TWO
        assert resp.devices[0].device_id == "media_player.nest_kitchen"
        assert resp.devices[0].is_casting_us is True
        await mgr.play("media_player.nest_kitchen", "Standardprogramm")
        await mgr.stop("media_player.nest_kitchen")
    assert recorded[0][1].endswith("/services/media_player/play_media")
    assert recorded[0][2]["media_content_id"] == STREAM_URL
    assert recorded[1][1].endswith("/services/media_player/media_stop")


def _sample_ha_states() -> list[dict[str, object]]:
    """Build sample HA /states payload mixing Cast, non-Cast, unavailable."""
    return [
        {
            "entity_id": "media_player.other_tv",
            "state": "idle",
            "attributes": {"friendly_name": "AA TV", "supported_features": 512},
        },
        {
            "entity_id": "media_player.nest_kitchen",
            "state": "playing",
            "attributes": {
                "friendly_name": "Nest Kitchen",
                "supported_features": 513,
                "media_content_id": STREAM_URL,
            },
        },
        {
            "entity_id": "media_player.offline",
            "state": "unavailable",
            "attributes": {"supported_features": 512},
        },
        {
            "entity_id": "media_player.no_play_media",
            "state": "idle",
            "attributes": {"supported_features": 4},
        },
    ]


async def test_lan_cast_backend_discovery_and_cleanup() -> None:
    """Verify pychromecast calls run off-loop and stop_discovery is invoked."""
    stopped: list[object] = []
    played: list[tuple[str, str]] = []
    fake_cast = _make_fake_chromecast(played)
    fake_pyc = SimpleNamespace(
        get_chromecasts=lambda timeout=3.0: ([fake_cast], "browser-token"),
        discovery=SimpleNamespace(stop_discovery=stopped.append),
    )
    mgr = CastManager(STREAM_URL, LanCastBackend(pyc_module=fake_pyc))
    resp = await mgr.discover()
    assert resp.backend == "pychromecast"
    assert stopped == ["browser-token"]
    assert resp.devices[0].device_id == "uuid-1"
    await mgr.play("uuid-1", "Standardprogramm")
    assert played == [(STREAM_URL, "audio/mpeg")]
    await mgr.stop("uuid-1")
    await mgr.shutdown()


def _make_fake_chromecast(played: list[tuple[str, str]]) -> object:
    """Build minimal fake pychromecast Chromecast handle."""
    mc = SimpleNamespace(
        status=SimpleNamespace(player_state="IDLE", content_id=""),
        play_media=lambda url, mime, **_kw: played.append((url, mime)),
        block_until_active=lambda timeout=5.0: None,
        stop=lambda: None,
    )
    return SimpleNamespace(
        uuid="uuid-1",
        cast_info=SimpleNamespace(friendly_name="Living Room Nest"),
        media_controller=mc,
        wait=lambda timeout=5.0: None,
        disconnect=lambda timeout=1.0: None,
    )


def test_config_supervisor_cidr_strip_and_tz_fallback() -> None:
    """Supervisor /network/info strips CIDR suffix; invalid TZ falls back."""
    payload = {
        "data": {
            "interfaces": [
                {"ipv4": {"address": ["127.0.0.1/8"]}},
                {"ipv4": {"address": ["192.168.1.50/24"]}},
            ]
        }
    }
    transport = httpx.MockTransport(
        lambda _r: httpx.Response(200, json=payload)
    )
    with httpx.Client(transport=transport) as client:
        ip = resolve_lan_host({}, "sup-token", client=client)
    assert ip == "192.168.1.50"
    assert resolve_timezone({"timezone": "Invalid/Zone"}) == "Europe/Berlin"
    assert resolve_timezone({"timezone": "UTC"}) == "UTC"


def test_resolve_stream_url_validation(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Valid http(s) stream_url resolves; invalid values return None."""
    custom = "https://stream.homelab.com/stream.mp3"
    assert resolve_stream_url({"stream_url": f"  {custom}  "}) == custom
    assert resolve_stream_url({"stream_url": "stream.homelab.com"}) is None
    assert resolve_stream_url({"stream_url": "ftp://bad/stream.mp3"}) is None
    monkeypatch.setenv("STREAM_URL", "https://env.homelab.com/live")
    assert resolve_stream_url({}) == "https://env.homelab.com/live"
    monkeypatch.delenv("STREAM_URL")
    assert resolve_stream_url({}) is None


def test_load_config_stream_url_override(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """load_config applies stream_url option and falls back to lan_host."""
    custom = "https://stream.homelab.com/stream.mp3"
    opts = tmp_path / "options.json"
    opts.write_text(
        json.dumps({"lan_host": "192.168.1.50", "stream_url": custom}),
        encoding="utf-8",
    )
    monkeypatch.setenv("OPTIONS_FILE", str(opts))
    monkeypatch.setenv("DATA_DIR", str(tmp_path))
    monkeypatch.setenv("MEDIA_DIR", str(tmp_path))
    assert load_config().stream_url == custom
    opts.write_text(
        json.dumps({"lan_host": "192.168.1.50", "stream_url": ""}),
        encoding="utf-8",
    )
    assert load_config().stream_url == STREAM_URL
