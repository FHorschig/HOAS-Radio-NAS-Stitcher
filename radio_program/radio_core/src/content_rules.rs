use std::collections::{HashMap, HashSet};

use chrono::{DateTime, Datelike, Duration, FixedOffset, TimeZone, Timelike};

use crate::error::CoreError;
use crate::models::{
    ContentConfig, EpisodeInfo, PodcastContentMode, PodcastOrder, RadioTimeWindow, Source,
    SourceType,
};
use crate::scheduler::{day_start, filter_episodes_at, format_dt, make_local_dt, parse_dt};

const WINDOW_HORIZON_DAYS: i64 = 7;

pub fn history_source_id(source: &Source) -> &str {
    source.parent_source_id.as_deref().unwrap_or(&source.id)
}

pub fn normalize_rel_path(raw: &str) -> String {
    raw.trim().replace('\\', "/").trim_matches('/').to_string()
}

pub fn radio_window_of(source: &Source) -> Option<&RadioTimeWindow> {
    if source.source_type != SourceType::Radio {
        return None;
    }
    source
        .content_config
        .as_ref()
        .and_then(|c| c.radio_window.as_ref())
}

pub fn radio_window_active_end_at(
    window: &RadioTimeWindow,
    now: DateTime<FixedOffset>,
) -> Option<DateTime<FixedOffset>> {
    if window.weekdays.is_empty() {
        return None;
    }
    let duration = window.end_minute - window.start_minute;
    if duration <= 0 {
        return None;
    }
    if window.repeat_hourly {
        let start_in_hour = window.start_minute % 60;
        let repeat_until = window.repeat_until_minute.unwrap_or(1439);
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
            if !window.weekdays.contains(&wd) {
                continue;
            }
            let start_mod = (cand_start.hour() * 60 + cand_start.minute()) as i32;
            if start_mod >= window.start_minute && start_mod <= repeat_until {
                return Some(cand_end);
            }
        }
        None
    } else {
        let wd = now.weekday().num_days_from_monday() as i32;
        if !window.weekdays.contains(&wd) {
            return None;
        }
        let minute_of_day = (now.hour() * 60 + now.minute()) as i32;
        if !(window.start_minute <= minute_of_day && minute_of_day < window.end_minute) {
            return None;
        }
        let midnight = day_start(now);
        Some(midnight + Duration::minutes(window.end_minute as i64))
    }
}

pub fn next_radio_window_start_at(
    window: &RadioTimeWindow,
    after: DateTime<FixedOffset>,
) -> Option<DateTime<FixedOffset>> {
    if window.weekdays.is_empty() {
        return None;
    }
    let offset = *after.offset();
    if window.repeat_hourly {
        let first_min = window.start_minute;
        let last_min = window.repeat_until_minute.unwrap_or(1439).min(1439);
        if first_min > last_min {
            return None;
        }
        for day_off in 0..=WINDOW_HORIZON_DAYS {
            let day = after.date_naive() + Duration::days(day_off);
            let wd = day.weekday().num_days_from_monday() as i32;
            if !window.weekdays.contains(&wd) {
                continue;
            }
            let mut m = first_min;
            while m <= last_min {
                if let Some(cand) = make_local_dt(offset, day, (m / 60) as u32, (m % 60) as u32) {
                    if cand > after {
                        return Some(cand);
                    }
                }
                m += 60;
            }
        }
        None
    } else {
        let hh = (window.start_minute / 60) as u32;
        let mm = (window.start_minute % 60) as u32;
        for day_off in 0..=WINDOW_HORIZON_DAYS {
            let day = after.date_naive() + Duration::days(day_off);
            let wd = day.weekday().num_days_from_monday() as i32;
            if !window.weekdays.contains(&wd) {
                continue;
            }
            if let Some(cand) = make_local_dt(offset, day, hh, mm) {
                if cand > after {
                    return Some(cand);
                }
            }
        }
        None
    }
}

pub fn is_radio_content_playable_at(source: &Source, now: DateTime<FixedOffset>) -> bool {
    match radio_window_of(source) {
        Some(win) => radio_window_active_end_at(win, now).is_some(),
        None => true,
    }
}

pub fn next_higher_radio_window_start(
    sources: &HashMap<String, Source>,
    ordered_ids: &[String],
    current_source_id: Option<&str>,
    after: DateTime<FixedOffset>,
) -> Option<DateTime<FixedOffset>> {
    let mut earliest: Option<DateTime<FixedOffset>> = None;
    for sid in ordered_ids {
        if current_source_id == Some(sid.as_str()) {
            break;
        }
        let Some(src) = sources.get(sid) else {
            continue;
        };
        let Some(win) = radio_window_of(src) else {
            continue;
        };
        if radio_window_active_end_at(win, after).is_some() {
            continue;
        }
        if let Some(start) = next_radio_window_start_at(win, after) {
            earliest = Some(match earliest {
                Some(cur) => cur.min(start),
                None => start,
            });
        }
    }
    earliest
}

pub fn earliest_dt(
    a: Option<DateTime<FixedOffset>>,
    b: Option<DateTime<FixedOffset>>,
) -> Option<DateTime<FixedOffset>> {
    match (a, b) {
        (Some(x), Some(y)) => Some(x.min(y)),
        (Some(x), None) => Some(x),
        (None, Some(y)) => Some(y),
        (None, None) => None,
    }
}

pub fn filter_music_files_slice(all_files: &[String], config: &ContentConfig) -> Vec<String> {
    let excluded: HashSet<String> = config
        .excluded_files
        .iter()
        .map(|s| normalize_rel_path(s))
        .filter(|s| !s.is_empty())
        .collect();
    let selected_files: HashSet<String> = config
        .selected_files
        .iter()
        .map(|s| normalize_rel_path(s))
        .filter(|s| !s.is_empty())
        .collect();
    let mut include_all_root = false;
    let mut dir_prefixes: Vec<String> = Vec::new();
    for raw_dir in &config.selected_dirs {
        let d = normalize_rel_path(raw_dir);
        if d.is_empty() {
            include_all_root = true;
        } else {
            dir_prefixes.push(format!("{d}/"));
        }
    }
    all_files
        .iter()
        .filter(|raw| {
            let norm = normalize_rel_path(raw);
            if norm.is_empty() || excluded.contains(&norm) {
                return false;
            }
            if selected_files.contains(&norm) || include_all_root {
                return true;
            }
            dir_prefixes.iter().any(|pref| norm.starts_with(pref))
        })
        .cloned()
        .collect()
}

pub fn effective_files_for_source(
    source: &Source,
    files_by_source: &HashMap<String, Vec<String>>,
) -> Vec<String> {
    let raw = files_by_source
        .get(&source.id)
        .or_else(|| {
            source
                .parent_source_id
                .as_ref()
                .and_then(|pid| files_by_source.get(pid))
        })
        .map(Vec::as_slice)
        .unwrap_or(&[]);
    match source.content_config.as_ref() {
        Some(cfg) if source.parent_source_id.is_some() => filter_music_files_slice(raw, cfg),
        _ => raw.to_vec(),
    }
}

pub fn effective_episodes_for_source<'a>(
    source: &Source,
    episodes_by_source: &'a HashMap<String, Vec<EpisodeInfo>>,
) -> &'a [EpisodeInfo] {
    episodes_by_source
        .get(&source.id)
        .or_else(|| {
            source
                .parent_source_id
                .as_ref()
                .and_then(|pid| episodes_by_source.get(pid))
        })
        .map(Vec::as_slice)
        .unwrap_or(&[])
}

pub fn effective_source_error<'a>(
    source: &Source,
    source_errors: &'a HashMap<String, String>,
) -> Option<&'a String> {
    source_errors.get(&source.id).or_else(|| {
        source
            .parent_source_id
            .as_ref()
            .and_then(|pid| source_errors.get(pid))
    })
}

pub fn filter_content_episodes_at(
    episodes: &[EpisodeInfo],
    source: &Source,
    played_guids: &HashSet<String>,
    now: DateTime<FixedOffset>,
) -> Vec<EpisodeInfo> {
    let is_manual = source
        .content_config
        .as_ref()
        .and_then(|c| c.podcast_mode.as_ref())
        == Some(&PodcastContentMode::Episodes);
    if !is_manual {
        return filter_episodes_at(
            episodes,
            &source.podcast_age_filter,
            &source.podcast_order,
            played_guids,
            now,
        );
    }
    let allowed: HashSet<&str> = source
        .content_config
        .as_ref()
        .map(|c| c.episode_guids.iter().map(String::as_str).collect())
        .unwrap_or_default();
    let mut eligible: Vec<EpisodeInfo> = episodes
        .iter()
        .filter(|ep| allowed.contains(ep.guid.as_str()) && !played_guids.contains(&ep.guid))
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
        match source.podcast_order {
            PodcastOrder::NewestFirst => tb.cmp(&ta),
            PodcastOrder::OldestFirst => ta.cmp(&tb),
        }
    });
    eligible
}

fn dedup_trimmed(items: Vec<String>) -> Vec<String> {
    let mut seen = HashSet::new();
    let mut out = Vec::new();
    for raw in items {
        let t = raw.trim().to_string();
        if !t.is_empty() && seen.insert(t.clone()) {
            out.push(t);
        }
    }
    out
}

fn dedup_paths(items: Vec<String>, allow_empty_root: bool) -> Vec<String> {
    let mut seen = HashSet::new();
    let mut out = Vec::new();
    for raw in items {
        let norm = normalize_rel_path(&raw);
        if (!norm.is_empty() || allow_empty_root) && seen.insert(norm.clone()) {
            out.push(norm);
        }
    }
    out
}

fn validate_radio_window(mut w: RadioTimeWindow) -> Result<RadioTimeWindow, CoreError> {
    if !(0..1440).contains(&w.start_minute) {
        return Err(CoreError::validation(
            "invalid_time_range",
            "start_minute must be in [0, 1439]",
        ));
    }
    if w.end_minute <= w.start_minute || w.end_minute > 1440 {
        return Err(CoreError::validation(
            "invalid_time_range",
            "end_minute must be in (start_minute, 1440]",
        ));
    }
    if w.repeat_hourly {
        if w.end_minute - w.start_minute > 60 {
            return Err(CoreError::validation(
                "invalid_hourly_duration",
                "Hourly radio window duration cannot exceed 60 minutes",
            ));
        }
        if let Some(until) = w.repeat_until_minute {
            if until < w.start_minute || until > 1440 {
                return Err(CoreError::validation(
                    "invalid_repeat_until",
                    "repeat_until_minute must be in [start_minute, 1440]",
                ));
            }
        }
    } else {
        w.repeat_until_minute = None;
    }
    if w.weekdays.is_empty() || w.weekdays.iter().any(|&d| !(0..=6).contains(&d)) {
        return Err(CoreError::validation(
            "invalid_weekdays",
            "Weekdays must be non-empty and in 0..=6",
        ));
    }
    w.weekdays.sort_unstable();
    w.weekdays.dedup();
    Ok(w)
}

pub fn validate_and_normalize_content_config(
    source_type: &SourceType,
    config: Option<ContentConfig>,
) -> Result<ContentConfig, CoreError> {
    let raw = config.unwrap_or_default();
    match source_type {
        SourceType::Radio => {
            let radio_window = match raw.radio_window {
                Some(w) => Some(validate_radio_window(w)?),
                None => None,
            };
            Ok(ContentConfig {
                radio_window,
                ..ContentConfig::default()
            })
        }
        SourceType::Podcast => {
            let mode = raw.podcast_mode.unwrap_or(PodcastContentMode::Filter);
            let episode_guids = match mode {
                PodcastContentMode::Episodes => dedup_trimmed(raw.episode_guids),
                PodcastContentMode::Filter => Vec::new(),
            };
            Ok(ContentConfig {
                podcast_mode: Some(mode),
                episode_guids,
                precache_episodes: raw.precache_episodes,
                ..ContentConfig::default()
            })
        }
        SourceType::File => Ok(ContentConfig {
            selected_dirs: dedup_paths(raw.selected_dirs, true),
            selected_files: dedup_paths(raw.selected_files, false),
            excluded_files: dedup_paths(raw.excluded_files, false),
            ..ContentConfig::default()
        }),
    }
}

#[uniffi::export]
pub fn radio_window_active_end(window: RadioTimeWindow, now_iso: String) -> Option<String> {
    let now = parse_dt(&now_iso)?;
    radio_window_active_end_at(&window, now).map(format_dt)
}

#[uniffi::export]
pub fn next_radio_window_start(window: RadioTimeWindow, after_iso: String) -> Option<String> {
    let after = parse_dt(&after_iso)?;
    next_radio_window_start_at(&window, after).map(format_dt)
}

#[uniffi::export]
pub fn filter_music_files(all_files: Vec<String>, config: ContentConfig) -> Vec<String> {
    filter_music_files_slice(&all_files, &config)
}

#[uniffi::export]
pub fn filter_content_episodes(
    episodes: Vec<EpisodeInfo>,
    source: Source,
    played_guids: Vec<String>,
    now_iso: String,
) -> Vec<EpisodeInfo> {
    let Some(now) = parse_dt(&now_iso) else {
        return Vec::new();
    };
    let played: HashSet<String> = played_guids.into_iter().collect();
    filter_content_episodes_at(&episodes, &source, &played, now)
}

#[cfg(test)]
mod tests {
    use super::*;
    use crate::models::PodcastAgeFilter;

    fn nachrichten_window() -> RadioTimeWindow {
        RadioTimeWindow {
            start_minute: 7 * 60,
            end_minute: 7 * 60 + 10,
            repeat_hourly: true,
            repeat_until_minute: Some(19 * 60),
            weekdays: vec![0, 1, 2, 3, 4],
        }
    }

    #[test]
    fn radio_window_hourly_with_until_matches_exact_boundaries() {
        let w = nachrichten_window();
        // Monday 2026-04-06
        assert!(radio_window_active_end(w.clone(), "2026-04-06T06:05:00+02:00".into()).is_none());
        assert_eq!(
            radio_window_active_end(w.clone(), "2026-04-06T07:00:00+02:00".into()).as_deref(),
            Some("2026-04-06T07:10:00+02:00")
        );
        assert!(radio_window_active_end(w.clone(), "2026-04-06T07:10:00+02:00".into()).is_none());
        assert_eq!(
            radio_window_active_end(w.clone(), "2026-04-06T12:04:00+02:00".into()).as_deref(),
            Some("2026-04-06T12:10:00+02:00")
        );
        assert_eq!(
            radio_window_active_end(w.clone(), "2026-04-06T19:09:00+02:00".into()).as_deref(),
            Some("2026-04-06T19:10:00+02:00")
        );
        assert!(radio_window_active_end(w.clone(), "2026-04-06T20:05:00+02:00".into()).is_none());
        // Sunday 2026-04-12 excluded
        assert!(radio_window_active_end(w.clone(), "2026-04-12T08:05:00+02:00".into()).is_none());

        // Next window lookups
        assert_eq!(
            next_radio_window_start(w.clone(), "2026-04-06T06:50:00+02:00".into()).as_deref(),
            Some("2026-04-06T07:00:00+02:00")
        );
        assert_eq!(
            next_radio_window_start(w.clone(), "2026-04-06T07:10:00+02:00".into()).as_deref(),
            Some("2026-04-06T08:00:00+02:00")
        );
        // Friday after 19:00 skips weekend -> Monday 07:00
        assert_eq!(
            next_radio_window_start(w, "2026-04-10T19:15:00+02:00".into()).as_deref(),
            Some("2026-04-13T07:00:00+02:00")
        );
    }

    #[test]
    fn radio_window_crossing_hour_boundary_works() {
        let w = RadioTimeWindow {
            start_minute: 7 * 60 + 55,
            end_minute: 8 * 60 + 5,
            repeat_hourly: true,
            repeat_until_minute: Some(10 * 60 + 55),
            weekdays: vec![0, 1, 2, 3, 4, 5, 6],
        };
        assert_eq!(
            radio_window_active_end(w.clone(), "2026-04-06T07:58:00+02:00".into()).as_deref(),
            Some("2026-04-06T08:05:00+02:00")
        );
        assert_eq!(
            radio_window_active_end(w.clone(), "2026-04-06T08:02:00+02:00".into()).as_deref(),
            Some("2026-04-06T08:05:00+02:00")
        );
        assert!(radio_window_active_end(w, "2026-04-06T08:05:00+02:00".into()).is_none());
    }

    #[test]
    fn filter_music_files_handles_dirs_files_and_exclusions() {
        let all = vec![
            "Jazz/Miles/so_what.flac".into(),
            "Jazz/Miles/blue_in_green.opus".into(),
            "Jazz/Coltrane/giant_steps.mp3".into(),
            "Rock/queen.mp3".into(),
            "single.mp3".into(),
        ];
        let cfg = ContentConfig {
            selected_dirs: vec!["Jazz".into()],
            selected_files: vec!["Rock/queen.mp3".into()],
            excluded_files: vec!["Jazz/Miles/blue_in_green.opus".into()],
            ..ContentConfig::default()
        };
        let out = filter_music_files(all.clone(), cfg.clone());
        assert_eq!(
            out,
            vec![
                "Jazz/Miles/so_what.flac",
                "Jazz/Coltrane/giant_steps.mp3",
                "Rock/queen.mp3",
            ]
        );
        // Idempotent
        assert_eq!(filter_music_files(out.clone(), cfg), out);
        // Empty root dir selects everything minus exclusions
        let root_cfg = ContentConfig {
            selected_dirs: vec!["".into()],
            excluded_files: vec!["single.mp3".into()],
            ..ContentConfig::default()
        };
        assert_eq!(filter_music_files(all, root_cfg).len(), 4);
    }

    #[test]
    fn filter_content_episodes_switches_between_filter_and_manual_episodes() {
        let eps = vec![
            EpisodeInfo {
                guid: "old".into(),
                title: "Old Ep".into(),
                url: "https://example.com/old.mp3".into(),
                published_at: Some("2025-01-01T06:00:00+01:00".into()),
                duration_sec: Some(600.0),
            },
            EpisodeInfo {
                guid: "today".into(),
                title: "Today Ep".into(),
                url: "https://example.com/today.mp3".into(),
                published_at: Some("2026-04-06T06:30:00+02:00".into()),
                duration_sec: Some(600.0),
            },
        ];
        let base_src = Source {
            id: "c1".into(),
            name: "Podcast Content".into(),
            source_type: SourceType::Podcast,
            url: Some("https://example.com/feed.xml".into()),
            path: None,
            podcast_order: PodcastOrder::NewestFirst,
            podcast_age_filter: PodcastAgeFilter::Today,
            parent_source_id: Some("ard_0630".into()),
            content_config: Some(ContentConfig {
                podcast_mode: Some(PodcastContentMode::Filter),
                ..ContentConfig::default()
            }),
            created_at: "2026-01-01T00:00:00+00:00".into(),
            updated_at: "2026-01-01T00:00:00+00:00".into(),
        };
        let filtered = filter_content_episodes(
            eps.clone(),
            base_src.clone(),
            vec![],
            "2026-04-06T08:00:00+02:00".into(),
        );
        assert_eq!(filtered.len(), 1);
        assert_eq!(filtered[0].guid, "today");

        // Manual episode selection ignores age filter and picks the old episode
        let manual_src = Source {
            content_config: Some(ContentConfig {
                podcast_mode: Some(PodcastContentMode::Episodes),
                episode_guids: vec!["old".into()],
                ..ContentConfig::default()
            }),
            ..base_src
        };
        let manual = filter_content_episodes(
            eps.clone(),
            manual_src.clone(),
            vec![],
            "2026-04-06T08:00:00+02:00".into(),
        );
        assert_eq!(manual.len(), 1);
        assert_eq!(manual[0].guid, "old");

        // Already played episode is excluded
        let played = filter_content_episodes(
            eps,
            manual_src,
            vec!["old".into()],
            "2026-04-06T08:00:00+02:00".into(),
        );
        assert!(played.is_empty());
    }
}
