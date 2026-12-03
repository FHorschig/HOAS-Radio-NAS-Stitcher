import json
import logging
from collections.abc import Mapping

import httpx

from app.errors import ApiError
from app.models_api import CastDevice

LOGGER = logging.getLogger(__name__)
HA_CORE_API = "http://supervisor/core/api"
PLAY_MEDIA_BIT = 512


def _supports_play_media(item: dict[str, object]) -> bool:
    """Return True if entity is an available media_player with PLAY_MEDIA."""
    entity_id = str(item.get("entity_id", ""))
    state = str(item.get("state", ""))
    if not entity_id.startswith("media_player.") or state == "unavailable":
        return False
    attrs = item.get("attributes")
    if not isinstance(attrs, dict):
        return False
    features = attrs.get("supported_features", 0)
    return isinstance(features, int) and (features & PLAY_MEDIA_BIT) != 0


def _is_casting_us(
    item: dict[str, object],
    stream_url: str,
    last_target: str | None,
) -> bool:
    """Return True if this media_player is currently playing our stream."""
    state = str(item.get("state", ""))
    if state not in ("playing", "buffering"):
        return False
    attrs = item.get("attributes")
    raw_id = (
        attrs.get("media_content_id", "") if isinstance(attrs, dict) else ""
    )
    media_id = str(raw_id)
    if stream_url in media_id or "/stream.mp3" in media_id:
        return True
    return str(item.get("entity_id", "")) == last_target and not media_id


def _to_cast_device(
    item: dict[str, object],
    stream_url: str,
    last_target: str | None,
) -> CastDevice:
    """Convert a Home Assistant state dict to a CastDevice model."""
    entity_id = str(item.get("entity_id", ""))
    attrs = item.get("attributes")
    friendly = (
        str(attrs.get("friendly_name", entity_id))
        if isinstance(attrs, dict)
        else entity_id
    )
    return CastDevice(
        device_id=entity_id,
        name=friendly,
        state=str(item.get("state", "unknown")),
        is_casting_us=_is_casting_us(item, stream_url, last_target),
    )


class HaCastBackend:
    """Home Assistant Core API Cast backend for HAOS add-on execution."""

    kind = "ha"

    def __init__(
        self,
        supervisor_token: str,
        http_client: httpx.AsyncClient,
    ) -> None:
        """Initialize HA backend with Supervisor bearer token and client."""
        self._headers = {"Authorization": f"Bearer {supervisor_token}"}
        self._http = http_client
        self._last_target: str | None = None

    async def list_devices(self, stream_url: str) -> list[CastDevice]:
        """List HA media_player entities, prioritizing Google Cast devices."""
        states = await self._fetch_states()
        cast_ids = await self._fetch_cast_entity_ids()
        devices = [
            _to_cast_device(item, stream_url, self._last_target)
            for item in states
            if isinstance(item, dict) and _supports_play_media(item)
        ]
        return sorted(
            devices,
            key=lambda dev: (0 if dev.device_id in cast_ids else 1, dev.name),
        )

    async def _fetch_states(self) -> list[object]:
        """GET /core/api/states from Home Assistant Supervisor proxy."""
        try:
            resp = await self._http.get(
                f"{HA_CORE_API}/states",
                headers=self._headers,
                timeout=10.0,
            )
            resp.raise_for_status()
            data = resp.json()
            return data if isinstance(data, list) else []
        except (httpx.HTTPError, ValueError) as exc:
            LOGGER.warning("HA states query failed: %s", exc)
            raise ApiError(502, "cast_backend_error", str(exc)) from exc

    async def _fetch_cast_entity_ids(self) -> set[str]:
        """Query HA template API for Google Cast entities, ignoring errors."""
        body = {"template": "{{ integration_entities('cast') | tojson }}"}
        try:
            resp = await self._http.post(
                f"{HA_CORE_API}/template",
                headers=self._headers,
                json=body,
                timeout=5.0,
            )
            resp.raise_for_status()
            parsed = json.loads(resp.text)
            return (
                {str(x) for x in parsed} if isinstance(parsed, list) else set()
            )
        except (httpx.HTTPError, ValueError) as exc:
            LOGGER.debug("HA Cast template lookup skipped: %s", exc)
            return set()

    async def discover(self, stream_url: str) -> list[CastDevice]:
        """Refresh HA device list."""
        return await self.list_devices(stream_url)

    async def play(
        self,
        device_id: str,
        stream_url: str,
        title: str,
    ) -> None:
        """Call HA media_player.play_media with flat top-level JSON body."""
        payload: dict[str, object] = {
            "entity_id": device_id,
            "media_content_id": stream_url,
            "media_content_type": "audio/mpeg",
            "extra": {"title": title, "stream_type": "LIVE"},
        }
        await self._call_service("play_media", payload)
        self._last_target = device_id

    async def stop(self, device_id: str) -> None:
        """Call HA media_player.media_stop for the selected entity."""
        await self._call_service("media_stop", {"entity_id": device_id})
        if self._last_target == device_id:
            self._last_target = None

    async def _call_service(
        self,
        service: str,
        payload: Mapping[str, object],
    ) -> None:
        """Invoke a Home Assistant media_player service via Supervisor API."""
        try:
            resp = await self._http.post(
                f"{HA_CORE_API}/services/media_player/{service}",
                headers=self._headers,
                json=dict(payload),
                timeout=10.0,
            )
            resp.raise_for_status()
        except httpx.HTTPError as exc:
            raise ApiError(502, "cast_action_failed", str(exc)) from exc

    async def shutdown(self) -> None:
        """No persistent resources to release for HA Core API backend."""
