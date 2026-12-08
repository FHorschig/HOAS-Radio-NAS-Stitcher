use std::collections::HashSet;

use chrono::{DateTime, Datelike, Duration, FixedOffset, Timelike};

use crate::models::{ProgramSlot, SlotInstanceKey, SlotMatch};
use crate::scheduler::{format_dt, make_local_dt, parse_dt, slot_precedence_key};

const SLOT_HORIZON_DAYS: i64 = 7;

pub fn next_slot_start(
    slot: &ProgramSlot,
    after: DateTime<FixedOffset>,
    skipped: &HashSet<(String, String)>,
) -> Option<DateTime<FixedOffset>> {
    if !slot.enabled || slot.weekdays.is_empty() {
        return None;
    }
    let offset = *after.offset();
    if slot.repeat_hourly {
        let minute = (slot.start_minute % 60) as u32;
        for day_off in 0..=SLOT_HORIZON_DAYS {
            let day = after.date_naive() + Duration::days(day_off);
            let wd = day.weekday().num_days_from_monday() as i32;
            if !slot.weekdays.contains(&wd) {
                continue;
            }
            let start_h = if day_off == 0 { after.hour() } else { 0 };
            for hour in start_h..24 {
                if let Some(cand) = make_local_dt(offset, day, hour, minute) {
                    if cand > after
                        && !skipped.contains(&(slot.id.clone(), format_dt(cand)))
                    {
                        return Some(cand);
                    }
                }
            }
        }
        None
    } else {
        let hh = (slot.start_minute / 60) as u32;
        let mm = (slot.start_minute % 60) as u32;
        for day_off in 0..=SLOT_HORIZON_DAYS {
            let day = after.date_naive() + Duration::days(day_off);
            let wd = day.weekday().num_days_from_monday() as i32;
            if !slot.weekdays.contains(&wd) {
                continue;
            }
            if let Some(cand) = make_local_dt(offset, day, hh, mm) {
                if cand > after
                    && !skipped.contains(&(slot.id.clone(), format_dt(cand)))
                {
                    return Some(cand);
                }
            }
        }
        None
    }
}

pub fn next_any_slot_start(
    slots: &[ProgramSlot],
    after: DateTime<FixedOffset>,
    skipped: &HashSet<(String, String)>,
) -> Option<DateTime<FixedOffset>> {
    slots
        .iter()
        .filter_map(|s| next_slot_start(s, after, skipped))
        .min()
}

pub fn next_preempt_start(
    slots: &[ProgramSlot],
    after: DateTime<FixedOffset>,
    current: &SlotMatch,
    skipped: &HashSet<(String, String)>,
) -> Option<DateTime<FixedOffset>> {
    let cur_key = slot_precedence_key(&current.slot);
    let win_end = parse_dt(&current.window_end)?;
    slots
        .iter()
        .filter(|s| slot_precedence_key(s) < cur_key)
        .filter_map(|s| next_slot_start(s, after, skipped))
        .filter(|dt| *dt < win_end)
        .min()
}

pub fn next_interrupt_time(
    slots: &[ProgramSlot],
    after: DateTime<FixedOffset>,
    current: &SlotMatch,
    skipped: &HashSet<(String, String)>,
) -> Option<DateTime<FixedOffset>> {
    let win_end = parse_dt(&current.window_end)?;
    match next_preempt_start(slots, after, current, skipped) {
        Some(pre) => Some(pre.min(win_end)),
        None => Some(win_end),
    }
}

pub fn count_future_skipped_set(
    skipped: &HashSet<(String, String)>,
    now: DateTime<FixedOffset>,
) -> i32 {
    skipped
        .iter()
        .filter(|(_, ws)| parse_dt(ws).map(|dt| dt > now).unwrap_or(false))
        .count() as i32
}

pub fn remove_future_skipped_set(
    skipped: &mut HashSet<(String, String)>,
    now: DateTime<FixedOffset>,
) {
    skipped.retain(|(_, ws)| !parse_dt(ws).map(|dt| dt > now).unwrap_or(false));
}

#[uniffi::export]
pub fn count_future_skipped(
    skipped_keys: Vec<SlotInstanceKey>,
    now_iso: String,
) -> i32 {
    let Some(now) = parse_dt(&now_iso) else {
        return 0;
    };
    let set: HashSet<(String, String)> = skipped_keys
        .into_iter()
        .map(|k| (k.slot_id, k.window_start))
        .collect();
    count_future_skipped_set(&set, now)
}
