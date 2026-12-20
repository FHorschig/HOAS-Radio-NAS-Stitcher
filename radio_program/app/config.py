import json
import logging
import os
import socket
from dataclasses import dataclass
from pathlib import Path
from urllib.parse import urlparse
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

import httpx

from app.media_roots import MediaRoots, ensure_media_roots

LOGGER = logging.getLogger(__name__)
DEFAULT_TZ = "Europe/Berlin"
SUPERVISOR_NETWORK_URL = "http://supervisor/network/info"


@dataclass(frozen=True)
class PortConfig:
    """HTTP listening ports, stream URL override, and proxy secret."""

    ingress: int = 8099
    stream: int = 8000
    stream_url: str | None = None
    proxy_secret: str | None = None


@dataclass(frozen=True)
class AppConfig:
    """Runtime configuration loaded from environment and HA options."""

    data_dir: Path
    media_dir: Path | MediaRoots
    options_file: Path
    timezone: str
    lan_host: str
    supervisor_token: str | None
    ports: PortConfig = PortConfig()

    @property
    def media_roots(self) -> MediaRoots:
        """Return configured single or multi-root MediaRoots."""
        return ensure_media_roots(self.media_dir)

    @property
    def db_path(self) -> Path:
        """Return SQLite database file path."""
        return self.data_dir / "radio.db"

    @property
    def stream_url(self) -> str:
        """Return explicit stream_url override or LAN HTTP URL for Cast."""
        if self.ports.stream_url:
            return self.ports.stream_url
        return f"http://{self.lan_host}:{self.ports.stream}/stream.mp3"

    @property
    def proxy_secret(self) -> str | None:
        """Return optional reverse-proxy shared secret for port 8099."""
        return self.ports.proxy_secret


def _read_options(options_file: Path) -> dict[str, str]:
    """Read string options from options.json if present and valid."""
    if not options_file.is_file():
        return {}
    try:
        raw = json.loads(options_file.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError) as exc:
        LOGGER.warning("Failed to read options file: %s", exc)
        return {}
    return {k: v for k, v in raw.items() if isinstance(v, str)}


def resolve_timezone(options: dict[str, str]) -> str:
    """Resolve IANA timezone from options, TZ env, or Europe/Berlin."""
    candidate = options.get("timezone", "").strip()
    if not candidate:
        candidate = os.environ.get("TZ", "").strip() or DEFAULT_TZ
    try:
        ZoneInfo(candidate)
        return candidate
    except ZoneInfoNotFoundError:
        LOGGER.warning("Invalid timezone '%s', using %s", candidate, DEFAULT_TZ)
        return DEFAULT_TZ


def get_zoneinfo(tz_name: str) -> ZoneInfo:
    """Return a ZoneInfo object, safely falling back to Europe/Berlin."""
    try:
        return ZoneInfo(tz_name)
    except ZoneInfoNotFoundError:
        return ZoneInfo(DEFAULT_TZ)


def _extract_supervisor_ipv4(payload: dict[str, object]) -> str | None:
    """Extract first non-loopback IPv4 (without CIDR) from Supervisor JSON."""
    data = payload.get("data")
    interfaces = data.get("interfaces") if isinstance(data, dict) else None
    if not isinstance(interfaces, list):
        return None
    for iface in interfaces:
        ip = _ipv4_from_interface(iface)
        if ip:
            return ip
    return None


def _ipv4_from_interface(iface: object) -> str | None:
    """Extract first non-loopback IPv4 string from one interface dict."""
    if not isinstance(iface, dict):
        return None
    ipv4 = iface.get("ipv4")
    addrs = ipv4.get("address") if isinstance(ipv4, dict) else None
    if not isinstance(addrs, list):
        return None
    for addr in addrs:
        ip = str(addr).split("/", maxsplit=1)[0].strip()
        if ip and not ip.startswith("127."):
            return ip
    return None


def _get_supervisor_response(
    headers: dict[str, str],
    client: httpx.Client | None,
) -> httpx.Response:
    """Execute GET request against Supervisor network info endpoint."""
    if client is not None:
        return client.get(SUPERVISOR_NETWORK_URL, headers=headers)
    return httpx.get(SUPERVISOR_NETWORK_URL, headers=headers, timeout=5)


def _query_supervisor_ip(
    token: str,
    client: httpx.Client | None = None,
) -> str | None:
    """Fetch primary LAN IPv4 from HA Supervisor network info endpoint."""
    headers = {"Authorization": f"Bearer {token}"}
    try:
        resp = _get_supervisor_response(headers, client)
        resp.raise_for_status()
        return _extract_supervisor_ipv4(resp.json())
    except (httpx.HTTPError, ValueError) as exc:
        LOGGER.warning("Supervisor network info query failed: %s", exc)
        return None


def _probe_local_udp_ip() -> str:
    """Determine primary local IPv4 via non-transmitting UDP connect."""
    try:
        with socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as sock:
            sock.connect(("8.8.8.8", 80))
            return str(sock.getsockname()[0])
    except OSError:
        return "127.0.0.1"


def resolve_lan_host(
    options: dict[str, str],
    supervisor_token: str | None,
    client: httpx.Client | None = None,
) -> str:
    """Resolve LAN IPv4 via options, LAN_HOST, Supervisor API, or UDP probe."""
    opt_host = options.get("lan_host", "").strip()
    if opt_host:
        return opt_host
    env_host = os.environ.get("LAN_HOST", "").strip()
    if env_host:
        return env_host
    if supervisor_token:
        sup_ip = _query_supervisor_ip(supervisor_token, client=client)
        if sup_ip:
            return sup_ip
    return _probe_local_udp_ip()


def _is_valid_stream_url(candidate: str) -> bool:
    """Return True if candidate is an http:// or https:// URL with host."""
    parsed = urlparse(candidate)
    return parsed.scheme in ("http", "https") and bool(parsed.netloc)


def resolve_stream_url(options: dict[str, str]) -> str | None:
    """Resolve optional full HTTP(S) stream URL from options or env."""
    candidate = (
        options.get("stream_url", "").strip()
        or os.environ.get("STREAM_URL", "").strip()
    )
    if not candidate:
        return None
    if _is_valid_stream_url(candidate):
        return candidate
    LOGGER.warning("Invalid stream_url '%s', using lan_host", candidate)
    return None


def resolve_proxy_secret(options: dict[str, str]) -> str | None:
    """Resolve optional reverse-proxy shared secret from options or env."""
    candidate = (
        options.get("proxy_secret", "").strip()
        or os.environ.get("PROXY_SECRET", "").strip()
    )
    return candidate or None


def load_config(client: httpx.Client | None = None) -> AppConfig:
    """Load complete runtime configuration from environment and options."""
    data_dir = Path(os.environ.get("DATA_DIR", "/data"))
    roots = MediaRoots.from_env(os.environ.get("MEDIA_DIR", "/media"))
    options_file = Path(os.environ.get("OPTIONS_FILE", "/data/options.json"))
    options = _read_options(options_file)
    token = os.environ.get("SUPERVISOR_TOKEN") or None
    return AppConfig(
        data_dir=data_dir,
        media_dir=roots if roots.is_multi else roots.primary,
        options_file=options_file,
        timezone=resolve_timezone(options),
        lan_host=resolve_lan_host(options, token, client=client),
        supervisor_token=token,
        ports=PortConfig(
            stream_url=resolve_stream_url(options),
            proxy_secret=resolve_proxy_secret(options),
        ),
    )
