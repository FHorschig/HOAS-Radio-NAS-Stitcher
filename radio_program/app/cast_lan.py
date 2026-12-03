import asyncio
import logging
from typing import Any

from app.errors import ApiError
from app.models_api import CastDevice

LOGGER = logging.getLogger(__name__)


def _import_pychromecast() -> Any | None:
    """Safely import optional pychromecast library on dev PCs."""
    try:
        import pychromecast  # pylint: disable=import-outside-toplevel

        return pychromecast
    except ImportError:
        return None


def _cast_to_device(cast: Any, stream_url: str) -> CastDevice:
    """Convert a pychromecast.Chromecast handle into a CastDevice."""
    mc = cast.media_controller
    state = str(getattr(mc.status, "player_state", "IDLE") or "IDLE").lower()
    content_id = str(getattr(mc.status, "content_id", "") or "")
    casting = state in ("playing", "buffering") and (
        stream_url in content_id or "/stream.mp3" in content_id
    )
    return CastDevice(
        device_id=str(cast.uuid),
        name=str(cast.cast_info.friendly_name),
        state=state,
        is_casting_us=casting,
    )


def _discover_sync(pyc: Any, timeout: float = 3.0) -> dict[str, Any]:
    """Run blocking pychromecast discovery and stop zeroconf cleanly."""
    casts, browser = pyc.get_chromecasts(timeout=timeout)
    try:
        return {str(c.uuid): c for c in casts}
    finally:
        pyc.discovery.stop_discovery(browser)


def _play_sync(cast: Any, stream_url: str, title: str) -> None:
    """Blocking pychromecast play_media invocation."""
    cast.wait(timeout=5.0)
    mc = cast.media_controller
    mc.play_media(
        stream_url,
        "audio/mpeg",
        title=title,
        stream_type="LIVE",
    )
    mc.block_until_active(timeout=5.0)


def _stop_sync(cast: Any) -> None:
    """Blocking pychromecast media stop invocation."""
    cast.wait(timeout=5.0)
    cast.media_controller.stop()


class LanCastBackend:
    """Non-blocking pychromecast wrapper executing all I/O in threads."""

    def __init__(self, pyc_module: Any | None = None) -> None:
        """Initialize LAN backend with optional injected pychromecast."""
        self._pyc = (
            pyc_module if pyc_module is not None else _import_pychromecast()
        )
        self.kind = "pychromecast" if self._pyc is not None else "unavailable"
        self._devices: dict[str, Any] = {}

    async def list_devices(self, stream_url: str) -> list[CastDevice]:
        """Return known LAN Cast receivers without blocking the event loop."""
        if self._pyc is None:
            return []
        if not self._devices:
            await self.discover(stream_url)
        return [
            _cast_to_device(cast, stream_url) for cast in self._devices.values()
        ]

    async def discover(self, stream_url: str) -> list[CastDevice]:
        """Run fresh mDNS discovery via asyncio.to_thread."""
        if self._pyc is None:
            return []
        try:
            self._devices = await asyncio.to_thread(_discover_sync, self._pyc)
        except Exception as exc:  # pylint: disable=broad-exception-caught
            LOGGER.warning("pychromecast discovery failed: %s", exc)
            return []
        return [
            _cast_to_device(cast, stream_url) for cast in self._devices.values()
        ]

    async def play(
        self,
        device_id: str,
        stream_url: str,
        title: str,
    ) -> None:
        """Start playback on a discovered Chromecast in a worker thread."""
        cast = self._require_cast(device_id)
        try:
            await asyncio.to_thread(_play_sync, cast, stream_url, title)
        except Exception as exc:  # pylint: disable=broad-exception-caught
            raise ApiError(502, "cast_action_failed", str(exc)) from exc

    async def stop(self, device_id: str) -> None:
        """Stop playback on a discovered Chromecast in a worker thread."""
        cast = self._require_cast(device_id)
        try:
            await asyncio.to_thread(_stop_sync, cast)
        except Exception as exc:  # pylint: disable=broad-exception-caught
            raise ApiError(502, "cast_action_failed", str(exc)) from exc

    def _require_cast(self, device_id: str) -> Any:
        """Return cached Chromecast instance or raise 404 ApiError."""
        cast = self._devices.get(device_id)
        if cast is None:
            raise ApiError(404, "cast_device_not_found")
        return cast

    async def shutdown(self) -> None:
        """Disconnect any cached Chromecast handles off the event loop."""
        for cast in list(self._devices.values()):
            await asyncio.to_thread(_disconnect_safe, cast)
        self._devices.clear()


def _disconnect_safe(cast: Any) -> None:
    """Safely disconnect one Chromecast handle."""
    try:
        cast.disconnect(timeout=1.0)
    except Exception as exc:  # pylint: disable=broad-exception-caught
        LOGGER.debug("Chromecast disconnect ignored: %s", exc)
