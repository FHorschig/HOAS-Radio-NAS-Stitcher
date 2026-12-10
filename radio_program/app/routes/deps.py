from collections.abc import Callable
from dataclasses import dataclass
from datetime import datetime
from typing import TYPE_CHECKING, Annotated
from zoneinfo import ZoneInfo

from fastapi import Depends, Request

from app.cast import CastManager
from app.config import AppConfig
from app.db import Database
from app.engine import StreamEngine
from app.sources import SourceResolver

if TYPE_CHECKING:
    from app.podcast_cache import PodcastCacheManager


@dataclass(frozen=True)
class AppServices:
    """Shared in-process services bound to both FastAPI applications."""

    config: AppConfig
    local_tz: ZoneInfo
    db: Database
    resolver: SourceResolver
    engine: StreamEngine
    cast_manager: CastManager
    now_fn: Callable[[], datetime] | None = None

    @property
    def podcast_cache(self) -> "PodcastCacheManager | None":
        """Return attached PodcastCacheManager from resolver, if any."""
        return self.resolver.podcast_cache  # type: ignore[return-value]

    def current_time(self) -> datetime:
        """Return timezone-aware current local datetime."""
        if self.now_fn is not None:
            return self.now_fn()
        return datetime.now(self.local_tz)


def get_services(request: Request) -> AppServices:
    """FastAPI dependency returning shared AppServices from app.state."""
    return request.app.state.services  # type: ignore[no-any-return]


ServicesDep = Annotated[AppServices, Depends(get_services)]
