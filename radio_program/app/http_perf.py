from pathlib import Path

from fastapi.staticfiles import StaticFiles
from starlette.middleware.gzip import GZipMiddleware
from starlette.responses import Response
from starlette.types import ASGIApp, Receive, Scope, Send

GZIP_MIN_BYTES = 500
_ROOT_HTML_PATHS = frozenset({"", ".", "index.html"})


class StreamSafeGZipMiddleware:
    """Compress text/JSON responses while bypassing live audio streams."""

    def __init__(self, app: ASGIApp) -> None:
        """Wrap downstream ASGI app with prebuilt GZipMiddleware."""
        self._app = app
        self._gzip = GZipMiddleware(app, minimum_size=GZIP_MIN_BYTES)

    async def __call__(
        self,
        scope: Scope,
        receive: Receive,
        send: Send,
    ) -> None:
        """Bypass compression on non-HTTP scopes and /stream.mp3."""
        if scope["type"] != "http":
            await self._app(scope, receive, send)
            return
        path = str(scope.get("path", ""))
        if path.endswith(("/stream.mp3", "/api/songs/preview")):
            await self._app(scope, receive, send)
            return
        await self._gzip(scope, receive, send)


def build_static_preload_header(directory: Path) -> str:
    """Build RFC 8288 Link preload hints for static CSS and ES modules."""
    if not directory.is_dir():
        return ""
    hints: list[str] = []
    if (directory / "styles.css").is_file():
        hints.append("<./styles.css>; rel=preload; as=style")
    for path in sorted(directory.glob("*.js")):
        if path.name != "sw.js":
            hints.append(f"<./{path.name}>; rel=modulepreload")
    return ", ".join(hints)


class NoCacheStaticFiles(StaticFiles):
    """Serve static Web UI files with ETag revalidation and preload hints."""

    def __init__(self, *, directory: str, html: bool = True) -> None:
        """Precompute static preload Link header once at app startup."""
        super().__init__(directory=directory, html=html)
        self._preload_header = build_static_preload_header(Path(directory))

    async def get_response(self, path: str, scope: Scope) -> Response:
        """Attach Cache-Control: no-cache, manifest MIME, and preload hints."""
        resp = await super().get_response(path, scope)
        resp.headers["Cache-Control"] = "no-cache, must-revalidate"
        if path.endswith(".webmanifest"):
            resp.headers["Content-Type"] = (
                "application/manifest+json; charset=utf-8"
            )
        if path in _ROOT_HTML_PATHS and self._preload_header:
            resp.headers["Link"] = self._preload_header
        return resp
