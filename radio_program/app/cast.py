from typing import Protocol

import httpx

from app.cast_ha import HaCastBackend
from app.cast_lan import LanCastBackend
from app.models_api import CastBackendKind, CastDevice, CastDevicesResponse


class CastBackend(Protocol):
    """Protocol implemented by HA Core API and LAN pychromecast backends."""

    kind: str

    async def list_devices(self, stream_url: str) -> list[CastDevice]:
        """List available Cast devices."""

    async def discover(self, stream_url: str) -> list[CastDevice]:
        """Trigger fresh Cast device discovery."""

    async def play(
        self,
        device_id: str,
        stream_url: str,
        title: str,
    ) -> None:
        """Start Cast playback on device_id."""

    async def stop(self, device_id: str) -> None:
        """Stop Cast playback on device_id."""

    async def shutdown(self) -> None:
        """Release any background Cast discovery resources."""


def create_cast_backend(
    supervisor_token: str | None,
    http_client: httpx.AsyncClient,
) -> CastBackend:
    """Select HA Core API backend in HAOS, or LAN pychromecast locally."""
    if supervisor_token:
        return HaCastBackend(supervisor_token, http_client)
    return LanCastBackend()


def _normalize_kind(kind: str) -> CastBackendKind:
    """Map backend kind string to typed CastBackendKind literal."""
    if kind == "ha":
        return "ha"
    if kind == "pychromecast":
        return "pychromecast"
    return "unavailable"


class CastManager:
    """High-level Cast service wrapping the active CastBackend."""

    def __init__(self, stream_url: str, backend: CastBackend) -> None:
        """Initialize CastManager with stream URL and chosen backend."""
        self.stream_url = stream_url
        self._backend = backend

    async def list_devices(self) -> CastDevicesResponse:
        """Return available Cast devices and backend metadata."""
        devices = await self._backend.list_devices(self.stream_url)
        return CastDevicesResponse(
            backend=_normalize_kind(self._backend.kind),
            stream_url=self.stream_url,
            devices=devices,
        )

    async def discover(self) -> CastDevicesResponse:
        """Trigger fresh Cast discovery and return updated device list."""
        devices = await self._backend.discover(self.stream_url)
        return CastDevicesResponse(
            backend=_normalize_kind(self._backend.kind),
            stream_url=self.stream_url,
            devices=devices,
        )

    async def play(self, device_id: str, title: str) -> None:
        """Cast the continuous MP3 stream to device_id."""
        await self._backend.play(device_id, self.stream_url, title)

    async def stop(self, device_id: str) -> None:
        """Stop Cast playback on device_id."""
        await self._backend.stop(device_id)

    async def shutdown(self) -> None:
        """Shut down the underlying Cast backend."""
        await self._backend.shutdown()
