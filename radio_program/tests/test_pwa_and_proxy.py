import json
from dataclasses import replace
from pathlib import Path

import httpx
import pytest

from app.cast import CastManager
from app.config import PortConfig, load_config, resolve_proxy_secret
from app.db import Database
from app.engine import EngineDeps, EngineOptions, StreamEngine
from app.main import create_ingress_app, create_stream_app
from app.routes.deps import AppServices
from app.sources import SourceResolver
from app.sources_media import ProbeResult
from tests.helpers import (
    BERLIN_TZ,
    HTTP_NOT_FOUND,
    HTTP_OK,
    FakeProcess,
    make_test_config,
)
from tests.test_routes import _StubCastBackend

HTTP_FORBIDDEN = 403


def _build_services(
    tmp_path: Path,
    client: httpx.AsyncClient,
    proxy_secret: str | None = None,
) -> AppServices:
    """Build isolated AppServices with optional proxy_secret configured."""
    media = tmp_path / "media"
    media.mkdir(parents=True, exist_ok=True)
    cfg = replace(
        make_test_config(tmp_path, media),
        ports=PortConfig(proxy_secret=proxy_secret),
    )
    db = Database(cfg.db_path)

    async def fake_probe(_t: str, _to: float, _h: bool) -> ProbeResult:
        return ProbeResult(ok=True, duration_sec=60.0)

    async def fake_spawn(_cmd: list[str], need_stdin: bool) -> FakeProcess:
        return FakeProcess(stall=True, is_encoder=need_stdin)

    resolver = SourceResolver(media, BERLIN_TZ, client, probe_fn=fake_probe)
    opts = EngineOptions(subprocess_factory=fake_spawn)
    engine = StreamEngine(
        EngineDeps(db, resolver, BERLIN_TZ, cfg.timezone, cfg.stream_url, opts)
    )
    cast_mgr = CastManager(cfg.stream_url, _StubCastBackend())
    return AppServices(cfg, BERLIN_TZ, db, resolver, engine, cast_mgr)


def test_resolve_proxy_secret_and_load_config(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Resolve proxy_secret from options/env with blank fallback to None."""
    assert resolve_proxy_secret({"proxy_secret": "  abc123  "}) == "abc123"
    assert resolve_proxy_secret({"proxy_secret": "   "}) is None
    monkeypatch.setenv("PROXY_SECRET", "env-secret")
    assert resolve_proxy_secret({}) == "env-secret"
    monkeypatch.delenv("PROXY_SECRET")
    assert resolve_proxy_secret({}) is None
    opts = tmp_path / "options.json"
    opts.write_text(
        json.dumps({"lan_host": "192.168.1.50", "proxy_secret": "opt-sec"}),
        encoding="utf-8",
    )
    monkeypatch.setenv("OPTIONS_FILE", str(opts))
    monkeypatch.setenv("DATA_DIR", str(tmp_path))
    monkeypatch.setenv("MEDIA_DIR", str(tmp_path))
    assert load_config().proxy_secret == "opt-sec"


async def test_proxy_secret_rejects_external_and_allows_valid_secret(
    tmp_path: Path,
) -> None:
    """External peer requires matching X-Radio-Proxy-Secret on :8099."""
    async with httpx.AsyncClient(
        transport=httpx.MockTransport(lambda _r: httpx.Response(200))
    ) as http_client:
        svc = _build_services(tmp_path, http_client, proxy_secret="s3cr3t")
        tr = httpx.ASGITransport(
            app=create_ingress_app(svc), client=("192.168.1.99", 50000)
        )
        async with httpx.AsyncClient(transport=tr, base_url="http://t") as c:
            missing = await c.get("/api/status")
            wrong = await c.get(
                "/api/status", headers={"X-Radio-Proxy-Secret": "bad"}
            )
            ok_api = await c.get(
                "/api/status", headers={"X-Radio-Proxy-Secret": "s3cr3t"}
            )
            ok_ui = await c.get("/", headers={"X-Radio-Proxy-Secret": "s3cr3t"})
            assert missing.status_code == HTTP_FORBIDDEN
            assert missing.json()["code"] == "forbidden"
            assert wrong.status_code == HTTP_FORBIDDEN
            assert ok_api.status_code == HTTP_OK
            assert ok_ui.status_code == HTTP_OK
            assert (await c.get("/health")).status_code == HTTP_OK


async def test_proxy_secret_bypasses_supervisor_ingress_peers(
    tmp_path: Path,
) -> None:
    """HA Supervisor IPv4 and IPv4-mapped IPv6 bypass proxy_secret check."""
    async with httpx.AsyncClient(
        transport=httpx.MockTransport(lambda _r: httpx.Response(200))
    ) as http_client:
        svc = _build_services(tmp_path, http_client, proxy_secret="s3cr3t")
        app = create_ingress_app(svc)
        for peer in ("172.30.32.2", "::ffff:172.30.32.2"):
            tr = httpx.ASGITransport(app=app, client=(peer, 50000))
            async with httpx.AsyncClient(
                transport=tr, base_url="http://t"
            ) as c:
                assert (await c.get("/api/status")).status_code == HTTP_OK
                assert (await c.get("/")).status_code == HTTP_OK


async def test_stream_app_unaffected_by_proxy_secret(tmp_path: Path) -> None:
    """Port 8000 serves HEAD /stream.mp3 without secret and blocks /api."""
    async with httpx.AsyncClient(
        transport=httpx.MockTransport(lambda _r: httpx.Response(200))
    ) as http_client:
        svc = _build_services(tmp_path, http_client, proxy_secret="s3cr3t")
        tr = httpx.ASGITransport(
            app=create_stream_app(svc), client=("192.168.1.99", 50000)
        )
        async with httpx.AsyncClient(transport=tr, base_url="http://t") as c:
            assert (await c.head("/stream.mp3")).status_code == HTTP_OK
            assert (await c.get("/api/status")).status_code == HTTP_NOT_FOUND


async def test_pwa_manifest_and_icons_served(tmp_path: Path) -> None:
    """Serve manifest.webmanifest with exact MIME type and PNG icons."""
    async with httpx.AsyncClient(
        transport=httpx.MockTransport(lambda _r: httpx.Response(200))
    ) as http_client:
        svc = _build_services(tmp_path, http_client)
        tr = httpx.ASGITransport(app=create_ingress_app(svc))
        async with httpx.AsyncClient(transport=tr, base_url="http://t") as c:
            mf = await c.get("/manifest.webmanifest")
            assert mf.status_code == HTTP_OK
            assert "application/manifest+json" in mf.headers["content-type"]
            body = mf.json()
            assert body["display"] == "standalone"
            assert body["start_url"] == "./" and body["scope"] == "./"
            for icon in body["icons"]:
                ir = await c.get(icon["src"].removeprefix("."))
                assert ir.status_code == HTTP_OK
                assert ir.headers["content-type"] == "image/png"


async def test_pwa_sw_no_cache_and_not_preloaded(tmp_path: Path) -> None:
    """Serve sw.js with no-cache and exclude sw.js from modulepreload Link."""
    async with httpx.AsyncClient(
        transport=httpx.MockTransport(lambda _r: httpx.Response(200))
    ) as http_client:
        svc = _build_services(tmp_path, http_client)
        tr = httpx.ASGITransport(app=create_ingress_app(svc))
        async with httpx.AsyncClient(transport=tr, base_url="http://t") as c:
            sw = await c.get("/sw.js")
            assert sw.status_code == HTTP_OK
            assert "no-cache" in sw.headers["cache-control"]
            link = (await c.get("/")).headers.get("link", "")
            assert "<./app.js>; rel=modulepreload" in link
            assert "<./pwa.js>; rel=modulepreload" in link
            assert "sw.js" not in link
