use std::collections::{HashMap, HashSet};
use std::sync::Arc;

use chrono::{DateTime, FixedOffset};

use crate::content_rules::{
    earliest_dt, is_radio_content_playable_at, next_higher_radio_window_start,
    next_radio_window_start_at, radio_window_of,
};
use crate::models::{
    ActiveSnapshot, ProgramDetail, ProjectionData, ProjectionResult, SelectionMode, SlotCandidate,
    SlotInstanceKey, SlotMatch, SourceType, UpcomingEntry,
};
use crate::projector_emit::{
    build_active_entry, emit_file, emit_manual_entry, emit_podcast, emit_radio, eval_sim_source,
    SimState,
};
use crate::projector_time::{count_future_skipped_set, next_any_slot_start, next_interrupt_time};
use crate::scheduler::{active_slot_matches_at, parse_dt};
use crate::selector::TrackQueueManager;

const MAX_SIM_STEPS_FACTOR: usize = 4;

fn next_slot_radio_window_before_end(
    data: &ProjectionData,
    slot_match: &SlotMatch,
    after: DateTime<FixedOffset>,
) -> Option<DateTime<FixedOffset>> {
    let win_end = parse_dt(&slot_match.window_end)?;
    slot_match
        .slot
        .source_ids
        .iter()
        .filter_map(|sid| data.sources.get(sid))
        .filter_map(radio_window_of)
        .filter_map(|w| next_radio_window_start_at(w, after))
        .filter(|dt| *dt < win_end)
        .min()
}

fn step_slot(
    program: &ProgramDetail,
    picker: &TrackQueueManager,
    data: &ProjectionData,
    overrun_cap_sec: f64,
    state: &mut SimState,
    slot_match: &SlotMatch,
) -> bool {
    let slot_key = (slot_match.slot.id.clone(), slot_match.window_start.clone());
    let consumed = state.consumed_slot_sources.get(&slot_key);
    let cands: Vec<SlotCandidate> = slot_match
        .slot
        .source_ids
        .iter()
        .filter(|sid| !consumed.is_some_and(|set| set.contains(*sid)))
        .filter_map(|sid| data.sources.get(sid))
        .map(|src| eval_sim_source(data, state, src))
        .collect();
    let Some(chosen) = picker.choose_slot_candidate(program.id.clone(), slot_match.clone(), cands)
    else {
        if let Some(next_open) = next_slot_radio_window_before_end(data, slot_match, state.cursor) {
            let lim = earliest_dt(
                next_interrupt_time(&program.slots, state.cursor, slot_match, &state.skipped),
                Some(next_open),
            );
            return step_default_bounded(program, data, overrun_cap_sec, state, lim);
        }
        state.skipped.insert(slot_key);
        return true;
    };
    let mut boundary =
        next_interrupt_time(&program.slots, state.cursor, slot_match, &state.skipped);
    let higher = if slot_match.slot.selection_mode == SelectionMode::Queue {
        next_higher_radio_window_start(
            &data.sources,
            &slot_match.slot.source_ids,
            Some(&chosen.source.id),
            state.cursor,
        )
    } else {
        None
    };
    boundary = earliest_dt(boundary, higher);
    match chosen.source.source_type {
        SourceType::File => emit_file(
            program,
            overrun_cap_sec,
            state,
            data,
            &chosen.source,
            Some(slot_match),
            false,
            boundary,
            higher,
        ),
        SourceType::Podcast => match chosen.episode.as_ref() {
            Some(ep) => emit_podcast(
                program,
                overrun_cap_sec,
                state,
                &chosen.source,
                Some(slot_match),
                false,
                ep,
                boundary,
                higher,
            ),
            None => false,
        },
        SourceType::Radio => emit_radio(state, &chosen.source, Some(slot_match), false, boundary),
    }
}

fn try_emit_bg(
    program: &ProgramDetail,
    data: &ProjectionData,
    overrun_cap_sec: f64,
    state: &mut SimState,
    src_id: &str,
    on_fb: bool,
    boundary: Option<DateTime<FixedOffset>>,
) -> bool {
    let Some(src) = data.sources.get(src_id) else {
        return false;
    };
    match src.source_type {
        SourceType::File => emit_file(
            program,
            overrun_cap_sec,
            state,
            data,
            src,
            None,
            on_fb,
            boundary,
            None,
        ),
        SourceType::Podcast => {
            let cand = eval_sim_source(data, state, src);
            match cand.episode.as_ref() {
                Some(ep) => emit_podcast(
                    program,
                    overrun_cap_sec,
                    state,
                    src,
                    None,
                    on_fb,
                    ep,
                    boundary,
                    None,
                ),
                None => false,
            }
        }
        SourceType::Radio => {
            if !is_radio_content_playable_at(src, state.cursor) {
                return false;
            }
            emit_radio(state, src, None, on_fb, boundary)
        }
    }
}

fn step_default_bounded(
    program: &ProgramDetail,
    data: &ProjectionData,
    overrun_cap_sec: f64,
    state: &mut SimState,
    base_boundary: Option<DateTime<FixedOffset>>,
) -> bool {
    let source_ids = program.effective_source_ids();
    for (idx, src_id) in source_ids.iter().enumerate() {
        let on_fb = idx > 0;
        let higher =
            next_higher_radio_window_start(&data.sources, &source_ids, Some(src_id), state.cursor);
        let eff_boundary = earliest_dt(base_boundary, higher);
        if try_emit_bg(
            program,
            data,
            overrun_cap_sec,
            state,
            src_id,
            on_fb,
            eff_boundary,
        ) {
            return state
                .items
                .last()
                .map(|i| i.ends_at.is_some())
                .unwrap_or(false);
        }
    }
    false
}

fn step_default(
    program: &ProgramDetail,
    data: &ProjectionData,
    overrun_cap_sec: f64,
    state: &mut SimState,
) -> bool {
    let boundary = next_any_slot_start(&program.slots, state.cursor, &state.skipped);
    step_default_bounded(program, data, overrun_cap_sec, state, boundary)
}

pub fn project_upcoming_inner(
    program: &ProgramDetail,
    picker: &TrackQueueManager,
    data: &ProjectionData,
    now: DateTime<FixedOffset>,
    limit: usize,
    skipped_keys: &HashSet<(String, String)>,
    active: Option<&ActiveSnapshot>,
    overrun_cap_sec: f64,
) -> ProjectionResult {
    let mut consumed_map: HashMap<(String, String), HashSet<String>> = HashMap::new();
    for entry in &data.consumed_slot_sources {
        consumed_map
            .entry((entry.slot_id.clone(), entry.window_start.clone()))
            .or_default()
            .insert(entry.source_id.clone());
    }
    let mut state = SimState {
        cursor: now,
        skipped: skipped_keys.clone(),
        consumed_slot_sources: consumed_map,
        played_guids: data
            .played_guids
            .iter()
            .map(|(k, v)| (k.clone(), v.iter().cloned().collect()))
            .collect(),
        deck_offsets: HashMap::new(),
        items: Vec::new(),
    };
    let future_skipped = count_future_skipped_set(skipped_keys, now);
    let manual_count = data.manual_queue.len() as i32;
    let current = active
        .map(|snap| build_active_entry(program, data, now, overrun_cap_sec, &mut state, snap));
    if let Some(ref cur) = current {
        if cur.source_type == SourceType::Radio && !data.manual_queue.is_empty() {
            state.cursor = now;
        } else {
            match cur.ends_at.as_deref().and_then(parse_dt) {
                Some(end_dt) => state.cursor = end_dt,
                None if data.manual_queue.is_empty() => {
                    return ProjectionResult {
                        current,
                        items: Vec::new(),
                        skipped_slot_count: future_skipped,
                        manual_queue_count: 0,
                    };
                }
                None => state.cursor = now,
            }
        }
    }
    for manual in &data.manual_queue {
        if state.items.len() >= limit {
            break;
        }
        emit_manual_entry(&mut state, data, manual);
    }
    let max_steps = limit.max(1) * MAX_SIM_STEPS_FACTOR;
    for _ in 0..max_steps {
        if state.items.len() >= limit {
            break;
        }
        let matches = active_slot_matches_at(&program.slots, state.cursor, &state.skipped);
        let ok = if let Some(first) = matches.first() {
            step_slot(program, picker, data, overrun_cap_sec, &mut state, first)
        } else {
            step_default(program, data, overrun_cap_sec, &mut state)
        };
        if !ok {
            break;
        }
    }
    let items: Vec<UpcomingEntry> = state
        .items
        .into_iter()
        .take(limit)
        .enumerate()
        .map(|(i, mut item)| {
            item.index = (i + 1) as i32;
            item
        })
        .collect();
    ProjectionResult {
        current,
        items,
        skipped_slot_count: future_skipped,
        manual_queue_count: manual_count,
    }
}

#[uniffi::export]
pub fn project_upcoming(
    program: ProgramDetail,
    picker: Arc<TrackQueueManager>,
    data: ProjectionData,
    now_iso: String,
    limit: u32,
    skipped_keys: Vec<SlotInstanceKey>,
    active: Option<ActiveSnapshot>,
    overrun_cap_sec: f64,
) -> ProjectionResult {
    let Some(now) = parse_dt(&now_iso) else {
        return ProjectionResult {
            current: None,
            items: Vec::new(),
            skipped_slot_count: 0,
            manual_queue_count: 0,
        };
    };
    let skipped: HashSet<(String, String)> = skipped_keys
        .into_iter()
        .map(|k| (k.slot_id, k.window_start))
        .collect();
    project_upcoming_inner(
        &program,
        &picker,
        &data,
        now,
        limit as usize,
        &skipped,
        active.as_ref(),
        overrun_cap_sec,
    )
}

#[cfg(test)]
mod tests {
    use super::*;
    use crate::models::{
        EpisodeInfo, PodcastAgeFilter, PodcastOrder, ProgramSlot, SelectionMode, Source,
    };

    fn mk_source(id: &str, st: SourceType) -> Source {
        Source {
            id: id.into(),
            name: id.into(),
            source_type: st,
            url: Some("https://example.com/stream".into()),
            path: Some(String::new()),
            podcast_order: PodcastOrder::NewestFirst,
            podcast_age_filter: PodcastAgeFilter::All,
            parent_source_id: None,
            content_config: None,
            created_at: "2026-01-01T00:00:00+00:00".into(),
            updated_at: "2026-01-01T00:00:00+00:00".into(),
        }
    }

    fn mk_slot(id: &str, start: i32, end: i32, sids: &[&str], hourly: bool) -> ProgramSlot {
        ProgramSlot {
            id: id.into(),
            name: id.into(),
            enabled: true,
            selection_mode: SelectionMode::Queue,
            start_minute: start,
            end_minute: end,
            repeat_hourly: hourly,
            repeat_until_minute: None,
            weekdays: vec![0, 1, 2, 3, 4, 5, 6],
            soft_end: true,
            source_fill_modes: HashMap::new(),
            sort_order: 0,
            source_ids: sids.iter().map(|s| (*s).to_string()).collect(),
        }
    }

    #[test]
    fn projects_mixed_schedule_with_podcast_overrun_and_truncation() {
        let nas = mk_source("nas", SourceType::File);
        let hr_rad = mk_source("hr_radio", SourceType::Radio);
        let pod = mk_source("pod", SourceType::Podcast);
        let day_rad = mk_source("day_radio", SourceType::Radio);
        let prog = ProgramDetail {
            id: "p1".into(),
            name: "Mixed".into(),
            default_source_id: "nas".into(),
            fallback_source_id: "hr_radio".into(),
            source_ids: vec!["nas".into(), "hr_radio".into()],
            crossfade_ms: 500,
            created_at: "2026-01-01T00:00:00+00:00".into(),
            updated_at: "2026-01-01T00:00:00+00:00".into(),
            slots: vec![
                mk_slot("s_hr", 0, 5, &["hr_radio"], true),
                mk_slot("s_pod", 8 * 60 + 10, 8 * 60 + 20, &["pod"], false),
                mk_slot("s_day", 9 * 60, 9 * 60 + 10, &["day_radio"], false),
            ],
        };
        let picker = Arc::new(TrackQueueManager::new(Some(9)));
        let files = vec!["s1.mp3".into(), "s2.mp3".into(), "s3.mp3".into()];
        let peeked = picker.peek("p1".into(), "nas".into(), files.clone(), 30);
        let data = ProjectionData {
            sources: HashMap::from([
                ("nas".into(), nas),
                ("hr_radio".into(), hr_rad),
                ("pod".into(), pod),
                ("day_radio".into(), day_rad),
            ]),
            peeked_decks: HashMap::from([("nas".into(), peeked)]),
            durations: files.into_iter().map(|f| (f, 360.0)).collect(),
            episodes_by_source: HashMap::from([(
                "pod".into(),
                vec![EpisodeInfo {
                    guid: "g1".into(),
                    title: "News Ep".into(),
                    url: "https://example.com/1.mp3".into(),
                    published_at: Some("2026-03-02T07:50:00+01:00".into()),
                    duration_sec: Some(900.0),
                }],
            )]),
            played_guids: HashMap::new(),
            manual_queue: vec![],
            consumed_slot_sources: vec![],
        };

        let res = project_upcoming(
            prog,
            picker,
            data,
            "2026-03-02T07:50:00+01:00".into(),
            30,
            vec![],
            None,
            1800.0,
        );
        assert!(res.current.is_none());
        assert_eq!(res.items.len(), 30);
        assert!(res.items[1].truncated);
        assert_eq!(res.items[2].slot_id.as_deref(), Some("s_hr"));
        let pod_item = res
            .items
            .iter()
            .find(|i| i.slot_id.as_deref() == Some("s_pod"))
            .unwrap();
        assert!(pod_item.starts_at.starts_with("2026-03-02T08:10:00"));
        assert!(pod_item
            .ends_at
            .as_deref()
            .unwrap()
            .starts_with("2026-03-02T08:25:00"));
    }

    #[test]
    fn open_ended_radio_and_active_snapshot_work() {
        let rad = mk_source("rad", SourceType::Radio);
        let nas = mk_source("nas", SourceType::File);
        let prog = ProgramDetail {
            id: "p1".into(),
            name: "RadioOnly".into(),
            default_source_id: "rad".into(),
            fallback_source_id: "rad".into(),
            source_ids: vec!["rad".into()],
            crossfade_ms: 500,
            created_at: "2026-01-01T00:00:00+00:00".into(),
            updated_at: "2026-01-01T00:00:00+00:00".into(),
            slots: vec![],
        };
        let picker = Arc::new(TrackQueueManager::new(Some(1)));
        let data = ProjectionData {
            sources: HashMap::from([("rad".into(), rad.clone()), ("nas".into(), nas.clone())]),
            peeked_decks: HashMap::from([("nas".into(), vec!["a.mp3".into(), "b.mp3".into()])]),
            durations: HashMap::from([("a.mp3".into(), 200.0), ("b.mp3".into(), 200.0)]),
            episodes_by_source: HashMap::new(),
            played_guids: HashMap::new(),
            manual_queue: vec![],
            consumed_slot_sources: vec![],
        };
        let radio_res = project_upcoming(
            prog.clone(),
            Arc::clone(&picker),
            data.clone(),
            "2026-03-02T10:00:00+01:00".into(),
            30,
            vec![],
            None,
            1800.0,
        );
        assert_eq!(radio_res.items.len(), 1);
        assert!(radio_res.items[0].ends_at.is_none());

        let file_prog = ProgramDetail {
            default_source_id: "nas".into(),
            ..prog
        };
        let snap = ActiveSnapshot {
            source: nas,
            title: "a".into(),
            file_path: Some("a.mp3".into()),
            episode: None,
            slot_match: None,
            on_fallback: false,
            is_manual: false,
            elapsed_sec: 50.0,
            duration_sec: Some(200.0),
            overrun_elapsed_sec: 0.0,
        };
        let active_res = project_upcoming(
            file_prog,
            picker,
            data,
            "2026-03-02T10:00:00+01:00".into(),
            2,
            vec![],
            Some(snap),
            1800.0,
        );
        let cur = active_res.current.unwrap();
        assert!(cur.is_current);
        assert_eq!(Some(active_res.items[0].starts_at.clone()), cur.ends_at);
    }

    #[test]
    fn projects_third_fallback_when_first_two_are_empty() {
        let empty_nas = mk_source("nas", SourceType::File);
        let empty_pod = mk_source("pod", SourceType::Podcast);
        let rad = mk_source("rad", SourceType::Radio);
        let prog = ProgramDetail {
            id: "p1".into(),
            name: "Cascade".into(),
            default_source_id: "nas".into(),
            fallback_source_id: "pod".into(),
            source_ids: vec!["nas".into(), "pod".into(), "rad".into()],
            crossfade_ms: 500,
            created_at: "2026-01-01T00:00:00+00:00".into(),
            updated_at: "2026-01-01T00:00:00+00:00".into(),
            slots: vec![],
        };
        let picker = Arc::new(TrackQueueManager::new(Some(1)));
        let data = ProjectionData {
            sources: HashMap::from([
                ("nas".into(), empty_nas),
                ("pod".into(), empty_pod),
                ("rad".into(), rad),
            ]),
            peeked_decks: HashMap::new(),
            durations: HashMap::new(),
            episodes_by_source: HashMap::new(),
            played_guids: HashMap::new(),
            manual_queue: vec![],
            consumed_slot_sources: vec![],
        };
        let res = project_upcoming(
            prog,
            picker,
            data,
            "2026-03-02T10:00:00+01:00".into(),
            10,
            vec![],
            None,
            1800.0,
        );
        assert_eq!(res.items.len(), 1);
        assert_eq!(res.items[0].source_id, "rad");
        assert!(res.items[0].on_fallback);
    }

    #[test]
    fn projects_timed_radio_content_window_clamping_and_return() {
        use crate::models::{ContentConfig, RadioTimeWindow};
        let mut news = mk_source("br3_news", SourceType::Radio);
        news.parent_source_id = Some("br3_live".into());
        news.content_config = Some(ContentConfig {
            radio_window: Some(RadioTimeWindow {
                start_minute: 7 * 60,
                end_minute: 7 * 60 + 10,
                repeat_hourly: true,
                repeat_until_minute: Some(19 * 60),
                weekdays: vec![0, 1, 2, 3, 4],
            }),
            ..ContentConfig::default()
        });
        let bg = mk_source("bg_radio", SourceType::Radio);
        let prog = ProgramDetail {
            id: "p1".into(),
            name: "Timed News".into(),
            default_source_id: "br3_news".into(),
            fallback_source_id: "bg_radio".into(),
            source_ids: vec!["br3_news".into(), "bg_radio".into()],
            crossfade_ms: 500,
            created_at: "2026-01-01T00:00:00+00:00".into(),
            updated_at: "2026-01-01T00:00:00+00:00".into(),
            slots: vec![],
        };
        let picker = Arc::new(TrackQueueManager::new(Some(1)));
        let data = ProjectionData {
            sources: HashMap::from([("br3_news".into(), news), ("bg_radio".into(), bg)]),
            peeked_decks: HashMap::new(),
            durations: HashMap::new(),
            episodes_by_source: HashMap::new(),
            played_guids: HashMap::new(),
            manual_queue: vec![],
            consumed_slot_sources: vec![],
        };
        let res = project_upcoming(
            prog,
            picker,
            data,
            "2026-04-06T06:55:00+02:00".into(),
            4,
            vec![],
            None,
            1800.0,
        );
        assert_eq!(res.items.len(), 4);
        // 06:55-07:00 bg_radio -> 07:00-07:10 br3_news -> 07:10-08:00 bg_radio -> 08:00-08:10 br3_news
        assert_eq!(res.items[0].source_id, "bg_radio");
        assert!(res.items[0]
            .ends_at
            .as_deref()
            .unwrap()
            .starts_with("2026-04-06T07:00:00"));
        assert_eq!(res.items[1].source_id, "br3_news");
        assert!(res.items[1]
            .ends_at
            .as_deref()
            .unwrap()
            .starts_with("2026-04-06T07:10:00"));
        assert_eq!(res.items[2].source_id, "bg_radio");
        assert!(res.items[2]
            .ends_at
            .as_deref()
            .unwrap()
            .starts_with("2026-04-06T08:00:00"));
        assert_eq!(res.items[3].source_id, "br3_news");
    }

    #[test]
    fn projects_manual_entries_and_adjusts_program_behind_them() {
        use crate::models::ManualQueueEntry;
        let nas = mk_source("nas", SourceType::File);
        let rad = mk_source("rad", SourceType::Radio);
        let prog = ProgramDetail {
            id: "p1".into(),
            name: "ManualShift".into(),
            default_source_id: "nas".into(),
            fallback_source_id: "rad".into(),
            source_ids: vec!["nas".into(), "rad".into()],
            crossfade_ms: 500,
            created_at: "2026-01-01T00:00:00+00:00".into(),
            updated_at: "2026-01-01T00:00:00+00:00".into(),
            slots: vec![mk_slot("s_news", 8 * 60 + 10, 8 * 60 + 15, &["rad"], false)],
        };
        let picker = Arc::new(TrackQueueManager::new(Some(3)));
        let data = ProjectionData {
            sources: HashMap::from([("nas".into(), nas.clone()), ("rad".into(), rad)]),
            peeked_decks: HashMap::from([("nas".into(), vec!["bg1.mp3".into(), "bg2.mp3".into()])]),
            durations: HashMap::from([
                ("cur.mp3".into(), 180.0),
                ("man1.mp3".into(), 240.0),
                ("bg1.mp3".into(), 300.0),
                ("bg2.mp3".into(), 300.0),
            ]),
            episodes_by_source: HashMap::new(),
            played_guids: HashMap::new(),
            manual_queue: vec![ManualQueueEntry {
                id: "m1".into(),
                source_id: "nas".into(),
                source_name: "nas".into(),
                source_type: SourceType::File,
                title: "man1".into(),
                file_path: Some("man1.mp3".into()),
                episode: None,
                duration_sec: Some(240.0),
            }],
            consumed_slot_sources: vec![],
        };
        let snap = ActiveSnapshot {
            source: nas,
            title: "cur".into(),
            file_path: Some("cur.mp3".into()),
            episode: None,
            slot_match: None,
            on_fallback: false,
            is_manual: false,
            elapsed_sec: 60.0,
            duration_sec: Some(180.0),
            overrun_elapsed_sec: 0.0,
        };
        let res = project_upcoming(
            prog,
            picker,
            data,
            "2026-04-06T08:00:00+02:00".into(),
            5,
            vec![],
            Some(snap),
            1800.0,
        );
        // cur ends 08:02 -> man1 plays 08:02-08:06 -> bg1 plays 08:06-08:10 (truncated to fit 08:10 slot) -> s_news 08:10-08:15
        assert_eq!(res.manual_queue_count, 1);
        assert!(res.items[0].is_manual);
        assert_eq!(res.items[0].manual_id.as_deref(), Some("m1"));
        assert!(res.items[0].starts_at.starts_with("2026-04-06T08:02:00"));
        assert!(res.items[0]
            .ends_at
            .as_deref()
            .unwrap()
            .starts_with("2026-04-06T08:06:00"));
        assert!(!res.items[1].is_manual);
        assert!(res.items[1].truncated);
        assert!(res.items[1].starts_at.starts_with("2026-04-06T08:06:00"));
        assert!(res.items[1]
            .ends_at
            .as_deref()
            .unwrap()
            .starts_with("2026-04-06T08:10:00"));
        assert_eq!(res.items[2].slot_id.as_deref(), Some("s_news"));
    }

    #[test]
    fn projects_manual_immediately_when_bounded_radio_is_active() {
        use crate::models::ManualQueueEntry;
        let radio = mk_source("rad", SourceType::Radio);
        let nas = mk_source("nas", SourceType::File);
        let slot = mk_slot("s_rad", 8 * 60, 8 * 60 + 30, &["rad"], false);
        let prog = ProgramDetail {
            id: "p1".into(),
            name: "RadShift".into(),
            default_source_id: "rad".into(),
            fallback_source_id: "rad".into(),
            source_ids: vec!["rad".into(), "nas".into()],
            crossfade_ms: 500,
            created_at: "2026-01-01T00:00:00+00:00".into(),
            updated_at: "2026-01-01T00:00:00+00:00".into(),
            slots: vec![slot.clone()],
        };
        let picker = Arc::new(TrackQueueManager::new(Some(1)));
        let data = ProjectionData {
            sources: HashMap::from([("rad".into(), radio.clone()), ("nas".into(), nas)]),
            peeked_decks: HashMap::new(),
            durations: HashMap::from([("m1.mp3".into(), 180.0)]),
            episodes_by_source: HashMap::new(),
            played_guids: HashMap::new(),
            manual_queue: vec![ManualQueueEntry {
                id: "m1".into(),
                source_id: "nas".into(),
                source_name: "nas".into(),
                source_type: SourceType::File,
                title: "m1".into(),
                file_path: Some("m1.mp3".into()),
                episode: None,
                duration_sec: Some(180.0),
            }],
            consumed_slot_sources: vec![],
        };
        let snap = ActiveSnapshot {
            source: radio,
            title: "rad".into(),
            file_path: None,
            episode: None,
            slot_match: Some(SlotMatch {
                slot,
                window_start: "2026-04-06T08:00:00+02:00".into(),
                window_end: "2026-04-06T08:30:00+02:00".into(),
                is_hourly: false,
            }),
            on_fallback: false,
            is_manual: false,
            elapsed_sec: 60.0,
            duration_sec: None,
            overrun_elapsed_sec: 0.0,
        };
        let res = project_upcoming(
            prog,
            picker,
            data,
            "2026-04-06T08:01:00+02:00".into(),
            3,
            vec![],
            Some(snap),
            1800.0,
        );
        assert!(res.items[0].is_manual);
        assert!(res.items[0].starts_at.starts_with("2026-04-06T08:01:00"));
        assert_eq!(res.items[1].source_type, SourceType::Radio);
        assert!(res.items[1].starts_at.starts_with("2026-04-06T08:04:00"));
    }

    #[test]
    fn projects_chained_podcasts_music_and_soft_end_overrun() {
        use crate::models::{ConsumedSlotSource, PodcastFillMode};
        let radio = mk_source("radio", SourceType::Radio);
        let news = mk_source("news", SourceType::Podcast);
        let sketch = mk_source("sketch", SourceType::Podcast);
        let music = mk_source("music", SourceType::File);
        let slot = ProgramSlot {
            id: "s_news_block".into(),
            name: "News Block".into(),
            enabled: true,
            selection_mode: SelectionMode::Queue,
            start_minute: 8 * 60,
            end_minute: 8 * 60 + 15,
            repeat_hourly: false,
            repeat_until_minute: None,
            weekdays: vec![0, 1, 2, 3, 4, 5, 6],
            soft_end: true,
            source_fill_modes: HashMap::from([
                ("news".into(), PodcastFillMode::NextSource),
                ("sketch".into(), PodcastFillMode::NextSource),
            ]),
            sort_order: 0,
            source_ids: vec!["news".into(), "sketch".into(), "music".into()],
        };
        let prog = ProgramDetail {
            id: "p1".into(),
            name: "RadioWithNews".into(),
            default_source_id: "radio".into(),
            fallback_source_id: "radio".into(),
            source_ids: vec!["radio".into()],
            crossfade_ms: 500,
            created_at: "2026-01-01T00:00:00+00:00".into(),
            updated_at: "2026-01-01T00:00:00+00:00".into(),
            slots: vec![slot.clone()],
        };
        let picker = Arc::new(TrackQueueManager::new(Some(1)));
        let songs = vec![
            "s1.mp3".into(),
            "s2.mp3".into(),
            "s3.mp3".into(),
            "s4.mp3".into(),
        ];
        let data = ProjectionData {
            sources: HashMap::from([
                ("radio".into(), radio),
                ("news".into(), news),
                ("sketch".into(), sketch.clone()),
                ("music".into(), music.clone()),
            ]),
            peeked_decks: HashMap::from([("music".into(), songs.clone())]),
            durations: songs.into_iter().map(|s| (s, 180.0)).collect(),
            episodes_by_source: HashMap::from([
                (
                    "news".into(),
                    vec![
                        EpisodeInfo {
                            guid: "n1".into(),
                            title: "Short News".into(),
                            url: "https://example.com/n1.mp3".into(),
                            published_at: Some("2026-04-06T07:50:00+02:00".into()),
                            duration_sec: Some(120.0),
                        },
                        EpisodeInfo {
                            guid: "n2".into(),
                            title: "Older News".into(),
                            url: "https://example.com/n2.mp3".into(),
                            published_at: Some("2026-04-06T07:00:00+02:00".into()),
                            duration_sec: Some(120.0),
                        },
                    ],
                ),
                (
                    "sketch".into(),
                    vec![EpisodeInfo {
                        guid: "k1".into(),
                        title: "Morning Sketch".into(),
                        url: "https://example.com/k1.mp3".into(),
                        published_at: Some("2026-04-06T07:55:00+02:00".into()),
                        duration_sec: Some(300.0),
                    }],
                ),
            ]),
            played_guids: HashMap::new(),
            manual_queue: vec![],
            consumed_slot_sources: vec![],
        };

        // Full slot from 08:00: 2' news -> 5' sketch -> 3x3' music (ends 08:16) -> default radio
        let res = project_upcoming(
            prog.clone(),
            Arc::clone(&picker),
            data.clone(),
            "2026-04-06T08:00:00+02:00".into(),
            6,
            vec![],
            None,
            3600.0,
        );
        assert_eq!(res.items.len(), 6);
        assert_eq!(res.items[0].source_id, "news");
        assert!(res.items[0]
            .ends_at
            .as_deref()
            .unwrap()
            .starts_with("2026-04-06T08:02:00"));
        assert_eq!(res.items[1].source_id, "sketch");
        assert!(res.items[1]
            .ends_at
            .as_deref()
            .unwrap()
            .starts_with("2026-04-06T08:07:00"));
        assert_eq!(res.items[2].source_id, "music");
        assert!(res.items[2]
            .ends_at
            .as_deref()
            .unwrap()
            .starts_with("2026-04-06T08:10:00"));
        assert_eq!(res.items[3].source_id, "music");
        assert!(res.items[3]
            .ends_at
            .as_deref()
            .unwrap()
            .starts_with("2026-04-06T08:13:00"));
        assert_eq!(res.items[4].source_id, "music");
        assert!(!res.items[4].truncated);
        assert!(res.items[4]
            .ends_at
            .as_deref()
            .unwrap()
            .starts_with("2026-04-06T08:16:00"));
        assert_eq!(res.items[5].source_id, "radio");
        assert!(res.items[5].starts_at.starts_with("2026-04-06T08:16:00"));

        // Mid-slot during Sketch (news already consumed): remaining 3 songs + radio at 08:16
        let mut mid_data = data.clone();
        mid_data.consumed_slot_sources = vec![ConsumedSlotSource {
            slot_id: slot.id.clone(),
            window_start: "2026-04-06T08:00:00+02:00".into(),
            source_id: "news".into(),
        }];
        let sketch_snap = ActiveSnapshot {
            source: sketch,
            title: "Morning Sketch".into(),
            file_path: None,
            episode: Some(EpisodeInfo {
                guid: "k1".into(),
                title: "Morning Sketch".into(),
                url: "https://example.com/k1.mp3".into(),
                published_at: Some("2026-04-06T07:55:00+02:00".into()),
                duration_sec: Some(300.0),
            }),
            slot_match: Some(SlotMatch {
                slot: slot.clone(),
                window_start: "2026-04-06T08:00:00+02:00".into(),
                window_end: "2026-04-06T08:15:00+02:00".into(),
                is_hourly: false,
            }),
            on_fallback: false,
            is_manual: false,
            elapsed_sec: 120.0,
            duration_sec: Some(300.0),
            overrun_elapsed_sec: 0.0,
        };
        let mid_res = project_upcoming(
            prog.clone(),
            Arc::clone(&picker),
            mid_data,
            "2026-04-06T08:04:00+02:00".into(),
            4,
            vec![],
            Some(sketch_snap),
            3600.0,
        );
        assert_eq!(mid_res.items.len(), 4);
        assert_eq!(mid_res.items[0].source_id, "music");
        assert!(mid_res.items[0]
            .starts_at
            .starts_with("2026-04-06T08:07:00"));
        assert_eq!(mid_res.items[2].source_id, "music");
        assert!(mid_res.items[2]
            .ends_at
            .as_deref()
            .unwrap()
            .starts_with("2026-04-06T08:16:00"));
        assert_eq!(mid_res.items[3].source_id, "radio");

        // Mid-slot during overrunning song 3 at 08:15:30 -> finishes 08:16:00 then radio
        let song_snap = ActiveSnapshot {
            source: music,
            title: "s3".into(),
            file_path: Some("s3.mp3".into()),
            episode: None,
            slot_match: Some(SlotMatch {
                slot: slot.clone(),
                window_start: "2026-04-06T08:00:00+02:00".into(),
                window_end: "2026-04-06T08:15:00+02:00".into(),
                is_hourly: false,
            }),
            on_fallback: false,
            is_manual: false,
            elapsed_sec: 150.0,
            duration_sec: Some(180.0),
            overrun_elapsed_sec: 30.0,
        };
        let ov_res = project_upcoming(
            prog.clone(),
            Arc::clone(&picker),
            data.clone(),
            "2026-04-06T08:15:30+02:00".into(),
            1,
            vec![],
            Some(song_snap),
            3600.0,
        );
        assert!(ov_res
            .current
            .as_ref()
            .unwrap()
            .ends_at
            .as_deref()
            .unwrap()
            .starts_with("2026-04-06T08:16:00"));
        assert_eq!(ov_res.items.len(), 1);
        assert_eq!(ov_res.items[0].source_id, "radio");
        assert!(ov_res.items[0].starts_at.starts_with("2026-04-06T08:16:00"));

        // With soft_end=false, song 3 is hard-cut at 08:15:00
        let mut hard_prog = prog;
        hard_prog.slots[0].soft_end = false;
        let hard_res = project_upcoming(
            hard_prog,
            picker,
            data,
            "2026-04-06T08:00:00+02:00".into(),
            10,
            vec![],
            None,
            3600.0,
        );
        assert_eq!(hard_res.items[4].source_id, "music");
        assert!(hard_res.items[4].truncated);
        assert!(hard_res.items[4]
            .ends_at
            .as_deref()
            .unwrap()
            .starts_with("2026-04-06T08:15:00"));
        assert_eq!(hard_res.items[5].source_id, "radio");
    }

    #[test]
    fn projects_mixed_podcast_fill_modes_and_radio_hard_end() {
        use crate::models::PodcastFillMode;
        let radio = mk_source("radio", SourceType::Radio);
        let pod1 = mk_source("pod1", SourceType::Podcast);
        let pod2 = mk_source("pod2", SourceType::Podcast);
        let music = mk_source("music", SourceType::File);
        let slot = ProgramSlot {
            id: "s_mix".into(),
            name: "Mix".into(),
            enabled: true,
            selection_mode: SelectionMode::Queue,
            start_minute: 8 * 60,
            end_minute: 8 * 60 + 20,
            repeat_hourly: false,
            repeat_until_minute: None,
            weekdays: vec![0, 1, 2, 3, 4, 5, 6],
            soft_end: true,
            source_fill_modes: HashMap::from([
                ("pod1".into(), PodcastFillMode::NextSource),
                ("pod2".into(), PodcastFillMode::PlayAnother),
            ]),
            sort_order: 0,
            source_ids: vec!["pod1".into(), "pod2".into(), "music".into()],
        };
        let prog = ProgramDetail {
            id: "p1".into(),
            name: "Mix".into(),
            default_source_id: "radio".into(),
            fallback_source_id: "radio".into(),
            source_ids: vec!["radio".into()],
            crossfade_ms: 500,
            created_at: "2026-01-01T00:00:00+00:00".into(),
            updated_at: "2026-01-01T00:00:00+00:00".into(),
            slots: vec![slot],
        };
        let picker = Arc::new(TrackQueueManager::new(Some(1)));
        let data = ProjectionData {
            sources: HashMap::from([
                ("radio".into(), radio),
                ("pod1".into(), pod1),
                ("pod2".into(), pod2),
                ("music".into(), music),
            ]),
            peeked_decks: HashMap::from([("music".into(), vec!["m1.mp3".into()])]),
            durations: HashMap::from([("m1.mp3".into(), 900.0)]),
            episodes_by_source: HashMap::from([
                (
                    "pod1".into(),
                    vec![
                        EpisodeInfo {
                            guid: "p1a".into(),
                            title: "P1 A".into(),
                            url: "https://example.com/p1a.mp3".into(),
                            published_at: Some("2026-04-06T07:50:00+02:00".into()),
                            duration_sec: Some(120.0),
                        },
                        EpisodeInfo {
                            guid: "p1b".into(),
                            title: "P1 B".into(),
                            url: "https://example.com/p1b.mp3".into(),
                            published_at: Some("2026-04-06T07:00:00+02:00".into()),
                            duration_sec: Some(120.0),
                        },
                    ],
                ),
                (
                    "pod2".into(),
                    vec![
                        EpisodeInfo {
                            guid: "p2a".into(),
                            title: "P2 A".into(),
                            url: "https://example.com/p2a.mp3".into(),
                            published_at: Some("2026-04-06T07:55:00+02:00".into()),
                            duration_sec: Some(180.0),
                        },
                        EpisodeInfo {
                            guid: "p2b".into(),
                            title: "P2 B".into(),
                            url: "https://example.com/p2b.mp3".into(),
                            published_at: Some("2026-04-06T07:45:00+02:00".into()),
                            duration_sec: Some(180.0),
                        },
                    ],
                ),
            ]),
            played_guids: HashMap::new(),
            manual_queue: vec![],
            consumed_slot_sources: vec![],
        };
        // pod1 plays 1 ep (next_source) -> pod2 plays 2 eps (play_another) -> music fills -> radio
        let res = project_upcoming(
            prog.clone(),
            Arc::clone(&picker),
            data.clone(),
            "2026-04-06T08:00:00+02:00".into(),
            5,
            vec![],
            None,
            3600.0,
        );
        let ids: Vec<&str> = res.items.iter().map(|i| i.source_id.as_str()).collect();
        assert_eq!(ids, vec!["pod1", "pod2", "pod2", "music", "radio"]);

        // Switching pod2 to end_early ends the slot after pod2's first episode
        let mut early_prog = prog.clone();
        early_prog.slots[0]
            .source_fill_modes
            .insert("pod2".into(), PodcastFillMode::EndEarly);
        let early_res = project_upcoming(
            early_prog,
            Arc::clone(&picker),
            data.clone(),
            "2026-04-06T08:00:00+02:00".into(),
            3,
            vec![],
            None,
            3600.0,
        );
        let early_ids: Vec<&str> = early_res
            .items
            .iter()
            .map(|i| i.source_id.as_str())
            .collect();
        assert_eq!(early_ids, vec!["pod1", "pod2", "radio"]);

        // Live radio inside a soft_end=true slot still ends at window_end
        let mut rad_prog = prog;
        let rad2 = mk_source("rad2", SourceType::Radio);
        let mut rad_data = data;
        rad_data.sources.insert("rad2".into(), rad2);
        rad_prog.slots[0].source_ids = vec!["rad2".into()];
        let rad_res = project_upcoming(
            rad_prog,
            picker,
            rad_data,
            "2026-04-06T08:00:00+02:00".into(),
            5,
            vec![],
            None,
            3600.0,
        );
        assert_eq!(rad_res.items[0].source_id, "rad2");
        assert!(rad_res.items[0]
            .ends_at
            .as_deref()
            .unwrap()
            .starts_with("2026-04-06T08:20:00"));
        assert_eq!(rad_res.items[1].source_id, "radio");
    }
}
