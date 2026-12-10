from datetime import date, datetime, timedelta

from app.models import ProgramSlot
from app.scheduler import SlotMatch

SLOT_HORIZON_DAYS = 7
MINUTES_PER_HOUR = 60


def slot_precedence_key(slot: ProgramSlot) -> tuple[int, int, str]:
    """Return scheduling priority key matching active_slot_matches."""
    return (1 if slot.repeat_hourly else 0, slot.sort_order, slot.id)


def _find_hour_on_day(
    slot: ProgramSlot,
    day: date,
    after: datetime,
    skipped: set[tuple[str, str]],
) -> datetime | None:
    """Find earliest non-skipped hourly occurrence on day strictly > after."""
    until = slot.repeat_until_minute
    last_min = min(1439, until if until is not None else 1439)
    for minute_val in range(slot.start_minute, last_min + 1, MINUTES_PER_HOUR):
        hour, minute = divmod(minute_val, MINUTES_PER_HOUR)
        cand = datetime(
            day.year, day.month, day.day, hour, minute, tzinfo=after.tzinfo
        )
        if cand > after and (slot.id, cand.isoformat()) not in skipped:
            return cand
    return None


def _next_hourly_start(
    slot: ProgramSlot,
    after: datetime,
    skipped: set[tuple[str, str]],
) -> datetime | None:
    """Find next non-skipped start datetime for a repeat_hourly slot."""
    for offset in range(SLOT_HORIZON_DAYS + 1):
        day = after.date() + timedelta(days=offset)
        if day.weekday() not in slot.weekdays:
            continue
        found = _find_hour_on_day(slot, day, after, skipped)
        if found is not None:
            return found
    return None


def _next_daily_start(
    slot: ProgramSlot,
    after: datetime,
    skipped: set[tuple[str, str]],
) -> datetime | None:
    """Find next non-skipped start datetime for a daily slot."""
    hh, mm = divmod(slot.start_minute, MINUTES_PER_HOUR)
    for offset in range(SLOT_HORIZON_DAYS + 1):
        day = after.date() + timedelta(days=offset)
        if day.weekday() not in slot.weekdays:
            continue
        cand = datetime(
            day.year, day.month, day.day, hh, mm, tzinfo=after.tzinfo
        )
        if cand > after and (slot.id, cand.isoformat()) not in skipped:
            return cand
    return None


def next_slot_start(
    slot: ProgramSlot,
    after: datetime,
    skipped: set[tuple[str, str]],
) -> datetime | None:
    """Return earliest future start of slot after given time, or None."""
    if not slot.enabled or not slot.weekdays:
        return None
    if slot.repeat_hourly:
        return _next_hourly_start(slot, after, skipped)
    return _next_daily_start(slot, after, skipped)


def next_any_slot_start(
    slots: list[ProgramSlot],
    after: datetime,
    skipped: set[tuple[str, str]],
) -> datetime | None:
    """Return earliest future start among all enabled non-skipped slots."""
    starts = [next_slot_start(s, after, skipped) for s in slots]
    valid = [dt for dt in starts if dt is not None]
    return min(valid) if valid else None


def next_preempt_start(
    slots: list[ProgramSlot],
    after: datetime,
    current: SlotMatch,
    skipped: set[tuple[str, str]],
) -> datetime | None:
    """Return earliest strictly higher-priority start before window_end."""
    cur_key = slot_precedence_key(current.slot)
    higher = [s for s in slots if slot_precedence_key(s) < cur_key]
    starts = [next_slot_start(s, after, skipped) for s in higher]
    before_end = [
        dt for dt in starts if dt is not None and dt < current.window_end
    ]
    return min(before_end) if before_end else None


def next_interrupt_time(
    slots: list[ProgramSlot],
    after: datetime,
    current: SlotMatch,
    skipped: set[tuple[str, str]],
) -> datetime:
    """Return earliest time current slot loses control to end or preemption."""
    preempt = next_preempt_start(slots, after, current, skipped)
    if preempt is not None:
        return min(preempt, current.window_end)
    return current.window_end


def _is_future_key(key: tuple[str, str], now: datetime) -> bool:
    """Return True when skipped slot occurrence window_start is > now."""
    try:
        dt = datetime.fromisoformat(key[1])
    except ValueError:
        return False
    return dt > now


def count_future_skipped(skipped: set[tuple[str, str]], now: datetime) -> int:
    """Count skipped slot occurrences whose window_start is in the future."""
    return sum(1 for key in skipped if _is_future_key(key, now))


def remove_future_skipped(skipped: set[tuple[str, str]], now: datetime) -> None:
    """Remove skipped slot occurrences whose window_start is in the future."""
    future = {key for key in skipped if _is_future_key(key, now)}
    skipped.difference_update(future)
