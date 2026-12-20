use std::collections::HashSet;

use chrono::{DateTime, Datelike, Duration, FixedOffset};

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
        let first_min = slot.start_minute;
        let last_min = slot.repeat_until_minute.unwrap_or(1439).min(1439);
        if first_min > last_min {
            return None;
        }
        for day_off in 0..=SLOT_HORIZON_DAYS {
            let day = after.date_naive() + Duration::days(day_off);
            let wd = day.weekday().num_days_from_monday() as i32;
            if !slot.weekdays.contains(&wd) {
                continue;
            }
            let mut m = first_min;
            while m <= last_min {
                if let Some(cand) = make_local_dt(offset, day, (m / 60) as u32, (m % 60) as u32) {
                    if cand > after && !skipped.contains(&(slot.id.clone(), format_dt(cand))) {
                        return Some(cand);
                    }
                }
                m += 60;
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
                if cand > after && !skipped.contains(&(slot.id.clone(), format_dt(cand))) {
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
pub fn count_future_skipped(skipped_keys: Vec<SlotInstanceKey>, now_iso: String) -> i32 {
    let Some(now) = parse_dt(&now_iso) else {
        return 0;
    };
    let set: HashSet<(String, String)> = skipped_keys
        .into_iter()
        .map(|k| (k.slot_id, k.window_start))
        .collect();
    count_future_skipped_set(&set, now)
}

#[cfg(test)]
mod tests {
    use super::*;
    use crate::models::SelectionMode;

    fn mk_slot(id: &str, start: i32, end: i32, hourly: bool, until: Option<i32>) -> ProgramSlot {
        ProgramSlot {
            id: id.into(),
            name: id.into(),
            enabled: true,
            selection_mode: SelectionMode::Queue,
            start_minute: start,
            end_minute: end,
            repeat_hourly: hourly,
            repeat_until_minute: until,
            weekdays: vec![0, 1, 2, 3, 4, 5, 6],
            soft_end: true,
            source_fill_modes: std::collections::HashMap::new(),
            sort_order: 0,
            source_ids: vec!["s1".into()],
        }
    }

    #[test]
    fn finds_next_daily_and_hourly_starts_respecting_skips() {
        let now = parse_dt("2026-03-02T07:50:00+01:00").unwrap();
        let hourly = mk_slot("hr", 0, 5, true, None);
        let daily = mk_slot("day", 8 * 60 + 15, 8 * 60 + 30, false, None);
        let empty = HashSet::new();

        let next_hr = next_slot_start(&hourly, now, &empty).unwrap();
        assert!(format_dt(next_hr).starts_with("2026-03-02T08:00:00"));

        let next_any = next_any_slot_start(&[hourly.clone(), daily.clone()], now, &empty).unwrap();
        assert_eq!(next_any, next_hr);

        let mut skipped = HashSet::from([
            ("hr".to_string(), format_dt(next_hr)),
            ("past".to_string(), "2026-03-02T06:00:00+01:00".to_string()),
        ]);
        assert_eq!(count_future_skipped_set(&skipped, now), 1);
        let after_skip = next_any_slot_start(&[hourly, daily], now, &skipped).unwrap();
        assert!(format_dt(after_skip).starts_with("2026-03-02T08:15:00"));

        remove_future_skipped_set(&mut skipped, now);
        assert_eq!(count_future_skipped_set(&skipped, now), 0);
        assert_eq!(skipped.len(), 1);
    }

    #[test]
    fn next_hourly_slot_respects_start_and_until() {
        let empty = HashSet::new();
        let mut s = mk_slot("news", 8 * 60, 8 * 60 + 10, true, Some(18 * 60));
        s.weekdays = vec![0]; // Mondays only

        let early = parse_dt("2026-03-02T06:50:00+01:00").unwrap();
        let next_early = next_slot_start(&s, early, &empty).unwrap();
        assert_eq!(format_dt(next_early), "2026-03-02T08:00:00+01:00");

        let late = parse_dt("2026-03-02T18:05:00+01:00").unwrap();
        let next_late = next_slot_start(&s, late, &empty).unwrap();
        assert_eq!(format_dt(next_late), "2026-03-09T08:00:00+01:00");
    }
}
