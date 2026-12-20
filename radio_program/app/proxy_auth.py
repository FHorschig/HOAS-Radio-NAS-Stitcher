import hmac
import logging

from starlette.responses import JSONResponse
from starlette.types import ASGIApp, Receive, Scope, Send

LOGGER = logging.getLogger(__name__)
PROXY_SECRET_HEADER = b"x-radio-proxy-secret"
HA_SUPERVISOR_IP = "172.30.32.2"
_BYPASS_PATHS = frozenset({"/health"})


def _normalize_peer_ip(scope: Scope) -> str:
    """Return normalized peer IPv4/IPv6 string from ASGI client tuple."""
    client = scope.get("client")
    if not client:
        return ""
    return str(client[0]).removeprefix("::ffff:")


def _extract_header(scope: Scope, name: bytes) -> str:
    """Return decoded value for the first matching raw ASGI header."""
    for key, val in scope.get("headers", ()):
        if key.lower() == name:
            return bytes(val).decode("latin-1").strip()
    return ""


class ProxySecretMiddleware:
    """Require X-Radio-Proxy-Secret for non-Ingress HTTP requests on :8099."""

    def __init__(
        self,
        app: ASGIApp,
        secret: str,
        ingress_ips: frozenset[str] = frozenset({HA_SUPERVISOR_IP}),
    ) -> None:
        """Initialize middleware with shared secret and trusted Ingress IPs."""
        self._app = app
        self._secret = secret
        self._ingress_ips = ingress_ips

    def _is_authorized(self, scope: Scope) -> bool:
        """Allow /health, trusted HA Ingress peers, or valid proxy secret."""
        if str(scope.get("path", "")) in _BYPASS_PATHS:
            return True
        if _normalize_peer_ip(scope) in self._ingress_ips:
            return True
        provided = _extract_header(scope, PROXY_SECRET_HEADER)
        return bool(provided) and hmac.compare_digest(provided, self._secret)

    async def __call__(
        self,
        scope: Scope,
        receive: Receive,
        send: Send,
    ) -> None:
        """Gate HTTP requests behind proxy secret check before routing."""
        if scope["type"] != "http" or self._is_authorized(scope):
            await self._app(scope, receive, send)
            return
        LOGGER.warning("Rejected request to :8099: invalid proxy secret")
        resp = JSONResponse(
            {"code": "forbidden", "detail": "Invalid or missing proxy secret"},
            status_code=403,
        )
        await resp(scope, receive, send)
