use std::collections::HashSet;

use chrono::{DateTime, Datelike, Duration, FixedOffset, NaiveDate, TimeZone, Timelike};

use crate::models::{
    EpisodeInfo, PodcastAgeFilter, PodcastOrder, ProgramSlot, SlotInstanceKey, SlotMatch,
};

pub const FALLBACK_PLAY_THRESHOLD_SEC: f64 = 30.0;

pub fn parse_dt(raw: &str) -> Option<DateTime<FixedOffset>> {
    DateTime::parse_from_rfc3339(raw).ok()
}

pub fn format_dt(dt: DateTime<FixedOffset>) -> String {
    dt.to_rfc3339()
}

pub fn day_start(now: DateTime<FixedOffset>) -> DateTime<FixedOffset> {
    now.offset()
        .with_ymd_and_hms(now.year(), now.month(), now.day(), 0, 0, 0)
        .single()
        .unwrap_or(now)
}

pub fn make_local_dt(
    offset: FixedOffset,
    day: NaiveDate,
    hour: u32,
    minute: u32,
) -> Option<DateTime<FixedOffset>> {
    offset
        .with_ymd_and_hms(day.year(), day.month(), day.day(), hour, minute, 0)
        .single()
}

pub fn age_cutoff_dt(
    now: DateTime<FixedOffset>,
    age_filter: &PodcastAgeFilter,
) -> Option<DateTime<FixedOffset>> {
    let start = day_start(now);
    match age_filter {
        PodcastAgeFilter::All => None,
        PodcastAgeFilter::Today => Some(start),
        PodcastAgeFilter::ThisWeek => {
            let days_from_mon = now.weekday().num_days_from_monday() as i64;
            Some(start - Duration::days(days_from_mon))
        }
        PodcastAgeFilter::ThisMonth => now
            .offset()
            .with_ymd_and_hms(now.year(), now.month(), 1, 0, 0, 0)
            .single(),
        PodcastAgeFilter::ThisYear => now
            .offset()
            .with_ymd_and_hms(now.year(), 1, 1, 0, 0, 0)
            .single(),
    }
}

#[uniffi::export]
pub fn age_cutoff_iso(now_iso: String, age_filter: PodcastAgeFilter) -> Option<String> {
    let now = parse_dt(&now_iso)?;
    age_cutoff_dt(now, &age_filter).map(format_dt)
}

pub fn filter_episodes_at(
    episodes: &[EpisodeInfo],
    age_filter: &PodcastAgeFilter,
    order: &PodcastOrder,
    played_guids: &HashSet<String>,
    now: DateTime<FixedOffset>,
) -> Vec<EpisodeInfo> {
    let cutoff = age_cutoff_dt(now, age_filter);
    let mut eligible: Vec<EpisodeInfo> = episodes
        .iter()
        .filter(|ep| !played_guids.contains(&ep.guid))
        .filter(|ep| match cutoff {
            None => true,
            Some(cut) => ep
                .published_at
                .as_deref()
                .and_then(parse_dt)
                .map(|pub_dt| pub_dt >= cut)
                .unwrap_or(false),
        })
        .cloned()
        .collect();

    eligible.sort_by(|a, b| {
        let ta = a
            .published_at
            .as_deref()
            .and_then(parse_dt)
            .map(|d| d.timestamp_nanos_opt().unwrap_or(0))
            .unwrap_or(0);
        let tb = b
            .published_at
            .as_deref()
            .and_then(parse_dt)
            .map(|d| d.timestamp_nanos_opt().unwrap_or(0))
            .unwrap_or(0);
        match order {
            PodcastOrder::NewestFirst => tb.cmp(&ta),
            PodcastOrder::OldestFirst => ta.cmp(&tb),
        }
    });
    eligible
}

#[uniffi::export]
pub fn filter_podcast_episodes(
    episodes: Vec<EpisodeInfo>,
    age_filter: PodcastAgeFilter,
    order: PodcastOrder,
    played_guids: Vec<String>,
    now_iso: String,
) -> Vec<EpisodeInfo> {
    let Some(now) = parse_dt(&now_iso) else {
        return Vec::new();
    };
    let played: HashSet<String> = played_guids.into_iter().collect();
    filter_episodes_at(&episodes, &age_filter, &order, &played, now)
}

pub fn match_slot_at(slot: &ProgramSlot, now: DateTime<FixedOffset>) -> Option<SlotMatch> {
    if !slot.enabled || slot.weekdays.is_empty() {
        return None;
    }
    if slot.repeat_hourly {
        let start_in_hour = slot.start_minute % 60;
        let duration = slot.end_minute - slot.start_minute;
        if duration <= 0 {
            return None;
        }
        let repeat_until = slot.repeat_until_minute.unwrap_or(1439);
        for hour_back in [0i64, 1i64] {
            let ref_dt = now - Duration::hours(hour_back);
            let Some(hour_start) = ref_dt
                .offset()
                .with_ymd_and_hms(
                    ref_dt.year(),
                    ref_dt.month(),
                    ref_dt.day(),
                    ref_dt.hour(),
                    0,
                    0,
                )
                .single()
            else {
                continue;
            };
            let cand_start = hour_start + Duration::minutes(start_in_hour as i64);
            let cand_end = cand_start + Duration::minutes(duration as i64);
            if !(cand_start <= now && now < cand_end) {
                continue;
            }
            let wd = cand_start.weekday().num_days_from_monday() as i32;
            if !slot.weekdays.contains(&wd) {
                continue;
            }
            let start_mod = (cand_start.hour() * 60 + cand_start.minute()) as i32;
            if start_mod >= slot.start_minute && start_mod <= repeat_until {
                return Some(SlotMatch {
                    slot: slot.clone(),
                    window_start: format_dt(cand_start),
                    window_end: format_dt(cand_end),
                    is_hourly: true,
                });
            }
        }
        None
    } else {
        let wd = now.weekday().num_days_from_monday() as i32;
        if !slot.weekdays.contains(&wd) {
            return None;
        }
        let minute_of_day = (now.hour() * 60 + now.minute()) as i32;
        if !(slot.start_minute <= minute_of_day && minute_of_day < slot.end_minute) {
            return None;
        }
        let midnight = day_start(now);
        let win_start = midnight + Duration::minutes(slot.start_minute as i64);
        let win_end = midnight + Duration::minutes(slot.end_minute as i64);
        Some(SlotMatch {
            slot: slot.clone(),
            window_start: format_dt(win_start),
            window_end: format_dt(win_end),
            is_hourly: false,
        })
    }
}

pub fn slot_precedence_key(slot: &ProgramSlot) -> (i32, i32, String) {
    (
        if slot.repeat_hourly { 1 } else { 0 },
        slot.sort_order,
        slot.id.clone(),
    )
}

pub fn matching_slots_at(slots: &[ProgramSlot], now: DateTime<FixedOffset>) -> Vec<SlotMatch> {
    let mut matches: Vec<SlotMatch> = slots.iter().filter_map(|s| match_slot_at(s, now)).collect();
    matches.sort_by_key(|m| {
        (
            if m.is_hourly { 1 } else { 0 },
            m.slot.sort_order,
            m.slot.id.clone(),
        )
    });
    matches
}

pub fn active_slot_matches_at(
    slots: &[ProgramSlot],
    now: DateTime<FixedOffset>,
    skipped: &HashSet<(String, String)>,
) -> Vec<SlotMatch> {
    matching_slots_at(slots, now)
        .into_iter()
        .filter(|m| !skipped.contains(&(m.slot.id.clone(), m.window_start.clone())))
        .collect()
}

#[uniffi::export]
pub fn matching_slots(slots: Vec<ProgramSlot>, now_iso: String) -> Vec<SlotMatch> {
    let Some(now) = parse_dt(&now_iso) else {
        return Vec::new();
    };
    matching_slots_at(&slots, now)
}

#[uniffi::export]
pub fn active_slot_matches(
    slots: Vec<ProgramSlot>,
    now_iso: String,
    skipped_keys: Vec<SlotInstanceKey>,
) -> Vec<SlotMatch> {
    let Some(now) = parse_dt(&now_iso) else {
        return Vec::new();
    };
    let skipped: HashSet<(String, String)> = skipped_keys
        .into_iter()
        .map(|k| (k.slot_id, k.window_start))
        .collect();
    active_slot_matches_at(&slots, now, &skipped)
}

#[uniffi::export]
pub fn should_record_played(elapsed_sec: f64, duration_sec: Option<f64>, clean_eof: bool) -> bool {
    if clean_eof {
        return true;
    }
    let threshold = match duration_sec {
        Some(d) if d > 0.0 => d / 3.0,
        _ => FALLBACK_PLAY_THRESHOLD_SEC,
    };
    elapsed_sec >= threshold
}

#[uniffi::export]
pub fn should_complete_podcast(
    position_sec: f64,
    duration_sec: Option<f64>,
    clean_eof: bool,
) -> bool {
    if clean_eof {
        return true;
    }
    match duration_sec {
        Some(dur) if dur >= 30.0 => position_sec >= (dur - 15.0).max(0.0),
        _ => false,
    }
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
    fn daily_precedence_over_hourly() {
        let hourly = mk_slot("hourly", 0, 10, true, None);
        let daily = mk_slot("daily", 8 * 60, 8 * 60 + 30, false, None);
        let res = matching_slots(vec![hourly, daily], "2026-03-02T08:05:00+01:00".into());
        let ids: Vec<String> = res.into_iter().map(|m| m.slot.id).collect();
        assert_eq!(ids, vec!["daily", "hourly"]);
    }

    #[test]
    fn hourly_slot_respects_start_and_repeat_until_and_hour_crossing() {
        let mut bounded = mk_slot("news", 8 * 60, 8 * 60 + 10, true, Some(18 * 60));
        bounded.weekdays = vec![0]; // Monday
        assert!(
            matching_slots(vec![bounded.clone()], "2026-03-02T07:05:00+01:00".into()).is_empty()
        );
        assert_eq!(
            matching_slots(vec![bounded.clone()], "2026-03-02T08:05:00+01:00".into()).len(),
            1
        );
        assert_eq!(
            matching_slots(vec![bounded.clone()], "2026-03-02T18:05:00+01:00".into()).len(),
            1
        );
        assert!(matching_slots(vec![bounded], "2026-03-02T19:05:00+01:00".into()).is_empty());

        let mut crossing = mk_slot("cross", 7 * 60 + 55, 8 * 60 + 5, true, Some(10 * 60 + 55));
        crossing.weekdays = vec![4]; // Friday only (last occurrence 10:55-11:05)
        assert_eq!(
            matching_slots(vec![crossing.clone()], "2026-03-06T07:58:00+01:00".into()).len(),
            1
        );
        assert_eq!(
            matching_slots(vec![crossing.clone()], "2026-03-06T08:02:00+01:00".into()).len(),
            1
        );
        assert_eq!(
            matching_slots(vec![crossing.clone()], "2026-03-06T11:02:00+01:00".into()).len(),
            1
        );
        assert!(
            matching_slots(vec![crossing.clone()], "2026-03-06T11:05:00+01:00".into()).is_empty()
        );
        assert!(
            matching_slots(vec![crossing.clone()], "2026-03-06T11:58:00+01:00".into()).is_empty()
        );
        assert!(matching_slots(vec![crossing], "2026-03-07T00:02:00+01:00".into()).is_empty());
    }

    #[test]
    fn first_third_rule_matches_spec() {
        assert!(!should_record_played(29.0, Some(90.0), false));
        assert!(should_record_played(30.0, Some(90.0), false));
        assert!(!should_record_played(29.0, None, false));
        assert!(should_record_played(30.0, None, false));
        assert!(should_record_played(1.0, Some(90.0), true));
    }

    #[test]
    fn podcast_completion_only_on_eof_or_outro() {
        assert!(!should_complete_podcast(300.0, Some(600.0), false));
        assert!(!should_complete_podcast(580.0, Some(600.0), false));
        assert!(should_complete_podcast(585.0, Some(600.0), false));
        assert!(!should_complete_podcast(120.0, None, false));
        assert!(should_complete_podcast(5.0, Some(600.0), true));
    }
}
