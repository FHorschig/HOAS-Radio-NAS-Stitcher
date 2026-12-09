import threading
from collections.abc import Callable, Iterator
from contextlib import contextmanager
from typing import Generic, TypeVar

from pydantic import BaseModel

from app.models import Language, ProgramDetail, Source
from app.models_api import FadeSettingsPayload

T = TypeVar("T")
M = TypeVar("M", bound=BaseModel)
Loader = Callable[[], T]


class _UnsetType:
    """Sentinel distinguishing an unpopulated cache slot from None."""


_UNSET = _UnsetType()


def _copy_model(model: M) -> M:
    """Return a deep copy of a Pydantic model."""
    return model.model_copy(deep=True)


def _copy_sources(sources: list[Source]) -> list[Source]:
    """Return a deep-copied list of Source models."""
    return [src.model_copy(deep=True) for src in sources]


def _copy_language(language: Language) -> Language:
    """Return immutable UI language string as-is."""
    return language


def _find_source(items: list[Source], source_id: str) -> Source | None:
    """Return the first matching Source by ID or None."""
    for item in items:
        if item.id == source_id:
            return item
    return None


class DbIoGate:
    """Writer-preferring RW gate serializing Python SQLite vs Rust FFI."""

    def __init__(self) -> None:
        """Initialize reader/writer counters and condition variable."""
        self._cond = threading.Condition()
        self._readers = 0
        self._writers_waiting = 0
        self._writer_active = False

    def _enter_shared(self) -> None:
        """Wait until no exclusive holder or waiter is active."""
        with self._cond:
            self._cond.wait_for(
                lambda: not self._writer_active and self._writers_waiting == 0
            )
            self._readers += 1

    def _leave_shared(self) -> None:
        """Release shared access and wake waiters when readers drain."""
        with self._cond:
            self._readers -= 1
            if self._readers == 0:
                self._cond.notify_all()

    def _finish_exclusive_wait(self) -> None:
        """Decrement waiting writer count and wake readers if wait aborted."""
        self._writers_waiting -= 1
        if not self._writer_active and self._writers_waiting == 0:
            self._cond.notify_all()

    def _wait_exclusive(self) -> None:
        """Block under condition lock until exclusive access is granted."""
        try:
            self._cond.wait_for(
                lambda: not self._writer_active and self._readers == 0
            )
            self._writer_active = True
        finally:
            self._finish_exclusive_wait()

    def _enter_exclusive(self) -> None:
        """Wait for active readers/writers to drain, preferring writers."""
        with self._cond:
            self._writers_waiting += 1
            self._wait_exclusive()

    def _leave_exclusive(self) -> None:
        """Release exclusive access and wake all waiting threads."""
        with self._cond:
            self._writer_active = False
            self._cond.notify_all()

    @contextmanager
    def shared(self) -> Iterator[None]:
        """Acquire shared access for concurrent Python SQLite connections."""
        self._enter_shared()
        try:
            yield
        finally:
            self._leave_shared()

    @contextmanager
    def exclusive(self) -> Iterator[None]:
        """Acquire exclusive access for Rust FFI SQLite operations."""
        self._enter_exclusive()
        try:
            yield
        finally:
            self._leave_exclusive()


class _CacheSlot(Generic[T]):
    """Single typed cache entry with defensive copy and generation counter."""

    def __init__(self, copier: Callable[[T], T]) -> None:
        """Initialize an unset cache slot with its snapshot copier."""
        self._copy = copier
        self._value: T | _UnsetType = _UNSET
        self.gen = 0

    def is_empty(self) -> bool:
        """Return True when no value is currently stored in this slot."""
        return isinstance(self._value, _UnsetType)

    def get(self) -> T | _UnsetType:
        """Return a defensive copy if populated, else _UNSET."""
        if isinstance(self._value, _UnsetType):
            return _UNSET
        return self._copy(self._value)

    def raw(self) -> T | _UnsetType:
        """Return the raw stored entry or _UNSET for lock-held lookup."""
        return self._value

    def copy(self, value: T) -> T:
        """Return a defensive copy of value using this slot's copier."""
        return self._copy(value)

    def set(self, value: T) -> None:
        """Store a newly loaded value in the slot."""
        self._value = value

    def clear(self) -> None:
        """Reset the slot to _UNSET and bump its generation counter."""
        self._value = _UNSET
        self.gen += 1


class DbCache:
    """Thread-safe, generation-guarded in-memory cache for hot DB reads."""

    def __init__(self) -> None:
        """Initialize empty cache slots and internal guard lock."""
        self._lock = threading.Lock()
        self._active_program: _CacheSlot[ProgramDetail] = _CacheSlot(
            _copy_model
        )
        self._sources: _CacheSlot[list[Source]] = _CacheSlot(_copy_sources)
        self._fade: _CacheSlot[FadeSettingsPayload] = _CacheSlot(_copy_model)
        self._language: _CacheSlot[Language] = _CacheSlot(_copy_language)

    def _store_if_fresh(self, slot: _CacheSlot[T], gen: int, loaded: T) -> T:
        """Store loaded value if slot is empty at the same generation."""
        with self._lock:
            if slot.gen == gen and slot.is_empty():
                slot.set(slot.copy(loaded))
        return slot.copy(loaded)

    def _get_or_load(self, slot: _CacheSlot[T], loader: Loader[T]) -> T:
        """Return cached snapshot or load outside lock and store if fresh."""
        with self._lock:
            cached = slot.get()
            if not isinstance(cached, _UnsetType):
                return cached
            gen = slot.gen
        loaded = loader()
        return self._store_if_fresh(slot, gen, loaded)

    def get_active_program(
        self, loader: Loader[ProgramDetail]
    ) -> ProgramDetail:
        """Return cached active ProgramDetail snapshot or load via loader."""
        return self._get_or_load(self._active_program, loader)

    def get_sources(self, loader: Loader[list[Source]]) -> list[Source]:
        """Return cached sources list snapshot or load via loader."""
        return self._get_or_load(self._sources, loader)

    def get_source(
        self, source_id: str, loader: Loader[list[Source]]
    ) -> Source | None:
        """Return one cached source snapshot by ID or None."""
        with self._lock:
            cached = self._sources.raw()
            if not isinstance(cached, _UnsetType):
                found = _find_source(cached, source_id)
                return _copy_model(found) if found is not None else None
        items = self._get_or_load(self._sources, loader)
        return _find_source(items, source_id)

    def get_fade_settings(
        self, loader: Loader[FadeSettingsPayload]
    ) -> FadeSettingsPayload:
        """Return cached FadeSettingsPayload snapshot or load via loader."""
        return self._get_or_load(self._fade, loader)

    def get_language(self, loader: Loader[Language]) -> Language:
        """Return cached UI language or load via loader."""
        return self._get_or_load(self._language, loader)

    def invalidate(self) -> None:
        """Clear all cached entries and advance their generation counters."""
        with self._lock:
            self._active_program.clear()
            self._sources.clear()
            self._fade.clear()
            self._language.clear()

    def invalidate_active_program(self) -> None:
        """Invalidate the cached active program snapshot."""
        with self._lock:
            self._active_program.clear()

    def invalidate_sources(self) -> None:
        """Invalidate the cached sources list snapshot."""
        with self._lock:
            self._sources.clear()

    def invalidate_fade_settings(self) -> None:
        """Invalidate the cached fade settings snapshot."""
        with self._lock:
            self._fade.clear()

    def invalidate_language(self) -> None:
        """Invalidate the cached UI language value."""
        with self._lock:
            self._language.clear()
