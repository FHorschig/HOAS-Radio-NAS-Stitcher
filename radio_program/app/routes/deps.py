from collections.abc import Callable
from dataclasses import dataclass
from datetime import datetime
from typing import Annotated
from zoneinfo import ZoneInfo

from fastapi import Depends, Request

from app.cast import CastManager
from app.config import AppConfig
from app.db import Database
from app.engine import StreamEngine
from app.sources import SourceResolver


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

    def current_time(self) -> datetime:
        """Return timezone-aware current local datetime."""
        if self.now_fn is not None:
            return self.now_fn()
        return datetime.now(self.local_tz)


def get_services(request: Request) -> AppServices:
    """FastAPI dependency returning shared AppServices from app.state."""
    return request.app.state.services  # type: ignore[no-any-return]


ServicesDep = Annotated[AppServices, Depends(get_services)]
