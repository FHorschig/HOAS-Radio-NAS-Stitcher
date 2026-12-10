import asyncio
import logging
import signal
from pathlib import Path

import httpx
import uvicorn
from fastapi import FastAPI
from fastapi.staticfiles import StaticFiles
from starlette.responses import Response
from starlette.types import Scope

from app.cast import CastManager, create_cast_backend
from app.config import AppConfig, get_zoneinfo, load_config
from app.db import Database
from app.engine import EngineDeps, StreamEngine
from app.errors import register_error_handlers
from app.podcast_cache import PodcastCacheManager
from app.routes import cast as cast_routes
from app.routes import config_io as config_io_routes
from app.routes import contents as content_routes
from app.routes import podcast_cache as podcast_cache_routes
from app.routes import programs as program_routes
from app.routes import sources as source_routes
from app.routes import stream as stream_routes
from app.routes import upcoming as upcoming_routes
from app.routes.deps import AppServices
from app.sources import SourceResolver

LOGGER = logging.getLogger(__name__)
STATIC_DIR = Path(__file__).resolve().parent / "static"


class NoCacheStaticFiles(StaticFiles):
    """Serve static Web UI files with revalidation headers across updates."""

    async def get_response(self, path: str, scope: Scope) -> Response:
        """Attach Cache-Control: no-cache so browsers revalidate on update."""
        resp = await super().get_response(path, scope)
        resp.headers["Cache-Control"] = "no-cache, must-revalidate"
        return resp


def _attach_podcast_cache(
    config: AppConfig,
    db: Database,
    resolver: SourceResolver,
    http_client: httpx.AsyncClient,
) -> PodcastCacheManager:
    """Create PodcastCacheManager and attach it onto SourceResolver."""
    pc = PodcastCacheManager(
        config.data_dir / "podcast_cache", db, resolver, http_client
    )
    resolver.podcast_cache = pc
    return pc


def build_services(
    config: AppConfig,
    http_client: httpx.AsyncClient,
) -> AppServices:
    """Wire shared Database, SourceResolver, StreamEngine, and CastManager."""
    local_tz = get_zoneinfo(config.timezone)
    db = Database(config.db_path)
    resolver = SourceResolver(config.media_roots, local_tz, http_client)
    _attach_podcast_cache(config, db, resolver, http_client)
    engine = StreamEngine(
        EngineDeps(db, resolver, local_tz, config.timezone, config.stream_url)
    )
    cast_manager = CastManager(
        config.stream_url,
        create_cast_backend(config.supervisor_token, http_client),
    )
    return AppServices(
        config,
        local_tz,
        db,
        resolver,
        engine,
        cast_manager,
    )


def _mount_ingress_routes(app: FastAPI) -> None:
    """Register API routers before mounting static assets on Ingress app."""
    for router in (
        program_routes.router,
        source_routes.router,
        content_routes.router,
        podcast_cache_routes.router,
        config_io_routes.router,
        stream_routes.api_router,
        upcoming_routes.router,
        stream_routes.public_router,
        cast_routes.router,
    ):
        app.include_router(router)
    if STATIC_DIR.is_dir():
        app.mount("/", NoCacheStaticFiles(directory=str(STATIC_DIR), html=True))


def create_ingress_app(services: AppServices) -> FastAPI:
    """Build authenticated HA Ingress app (:8099) with API + static GUI."""
    app = FastAPI(title="Radio Program Stitcher (Ingress)")
    app.state.services = services
    register_error_handlers(app)
    _mount_ingress_routes(app)
    return app


def create_stream_app(services: AppServices) -> FastAPI:
    """Build LAN stream app (:8000) serving ONLY /stream.mp3 and /health."""
    app = FastAPI(title="Radio Program Stitcher (Stream)")
    app.state.services = services
    register_error_handlers(app)
    app.include_router(stream_routes.public_router)
    return app


def _make_server(app: FastAPI, port: int) -> uvicorn.Server:
    """Create a uvicorn Server with per-server signal handlers disabled."""
    cfg = uvicorn.Config(app, host="0.0.0.0", port=port, log_level="info")
    server = uvicorn.Server(cfg)
    server.install_signal_handlers = lambda: None  # type: ignore[attr-defined,method-assign]
    return server


def _install_signal_handlers(servers: list[uvicorn.Server]) -> None:
    """Install one centralized SIGINT/SIGTERM handler stopping all servers."""
    loop = asyncio.get_running_loop()

    def _request_exit() -> None:
        for srv in servers:
            srv.should_exit = True

    for sig in (signal.SIGINT, signal.SIGTERM):
        _register_signal(loop, sig, _request_exit)


def _register_signal(
    loop: asyncio.AbstractEventLoop,
    sig: signal.Signals,
    callback: object,
) -> None:
    """Attach signal callback via asyncio loop with signal.signal fallback."""
    try:
        loop.add_signal_handler(sig, callback)  # type: ignore[arg-type]
    except NotImplementedError:
        signal.signal(sig, lambda *_args: callback())  # type: ignore[operator]


async def serve_all() -> None:
    """Run Ingress (:8099) and Stream (:8000) servers with clean shutdown."""
    logging.basicConfig(level=logging.INFO)
    config = load_config()
    async with httpx.AsyncClient() as http_client:
        services = build_services(config, http_client)
        await _run_dual_servers(services)


def _build_servers(services: AppServices) -> list[uvicorn.Server]:
    """Create both Ingress and Stream uvicorn Server instances."""
    return [
        _make_server(
            create_ingress_app(services), services.config.ports.ingress
        ),
        _make_server(create_stream_app(services), services.config.ports.stream),
    ]


def _warm_file_sources(services: AppServices) -> None:
    """Start non-blocking background NAS scans and podcast pre-caching."""
    paths = sorted(
        {s.path or "" for s in services.db.list_sources() if s.type == "file"}
    )
    services.resolver.warm_nas_cache(paths)
    _warm_podcast_caches(services)


def _warm_podcast_caches(services: AppServices) -> None:
    """Schedule background downloads for podcast Contents with precache on."""
    pc = services.podcast_cache
    if pc is None:
        return
    for item in services.db.list_contents():
        cfg = item.content_config
        if item.type == "podcast" and cfg is not None and cfg.precache_episodes:
            pc.schedule_content_sync(item)


async def _shutdown_services(services: AppServices) -> None:
    """Shut down StreamEngine, resolver cache, and CastManager cleanly."""
    await services.engine.shutdown()
    await services.resolver.shutdown()
    await services.cast_manager.shutdown()


def _prepare_servers(services: AppServices) -> list[uvicorn.Server]:
    """Build both uvicorn servers and install shared signal handlers."""
    servers = _build_servers(services)
    _install_signal_handlers(servers)
    return servers


async def _run_dual_servers(services: AppServices) -> None:
    """Start both uvicorn servers and cleanly shut down engine on exit."""
    servers = _prepare_servers(services)
    try:
        _warm_file_sources(services)
        await asyncio.gather(*(srv.serve() for srv in servers))
    finally:
        await _shutdown_services(services)


if __name__ == "__main__":
    asyncio.run(serve_all())
