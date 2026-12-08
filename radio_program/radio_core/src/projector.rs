use std::collections::{HashMap, HashSet};
use std::path::Path;
use std::sync::Arc;

use chrono::{DateTime, Duration, FixedOffset};

use crate::models::{
    ActiveSnapshot, EpisodeInfo, ProgramDetail, ProjectionData, ProjectionResult,
    SlotCandidate, SlotInstanceKey, SlotMatch, Source, SourceType, UpcomingEntry,
};
use crate::projector_time::{
    count_future_skipped_set, next_any_slot_start, next_interrupt_time,
    next_preempt_start,
};
use crate::scheduler::{
    active_slot_matches_at, filter_episodes_at, format_dt, parse_dt,
};
use crate::selector::TrackQueueManager;

const DEFAULT_TRACK_DURATION_SEC: f64 = 210.0;
const DEFAULT_PODCAST_DURATION_SEC: f64 = 900.0;
const MIN_REMAINING_SEC: f64 = 1.0;
const MAX_SIM_STEPS_FACTOR: usize = 4;

fn add_secs(dt: DateTime<FixedOffset>, secs: f64) -> DateTime<FixedOffset> {
    let micros = (secs * 1_000_000.0).round() as i64;
    dt + Duration::microseconds(micros)
}

fn file_stem(file_path: &str) -> String {
    Path::new(file_path)
        .file_stem()
        .and_then(|s| s.to_str())
        .unwrap_or(file_path)
        .to_string()
}

fn file_duration(data: &ProjectionData, file_path: &str) -> (f64, bool) {
    match data.durations.get(file_path).copied() {
        Some(d) if d > 0.0 => (d, false),
        _ => (DEFAULT_TRACK_DURATION_SEC, true),
    }
}

fn episode_duration(ep: &EpisodeInfo) -> (f64, bool) {
    match ep.duration_sec {
        Some(d) if d > 0.0 => (d, false),
        _ => (DEFAULT_PODCAST_DURATION_SEC, true),
    }
}

fn clamp_end(
    natural_end: DateTime<FixedOffset>,
    boundary: Option<DateTime<FixedOffset>>,
) -> (DateTime<FixedOffset>, bool) {
    if let Some(b) = boundary {
        if b < natural_end {
            return (b, true);
        }
    }
    (natural_end, false)
}

struct SimState {
    cursor: DateTime<FixedOffset>,
    skipped: HashSet<(String, String)>,
    played_guids: HashMap<String, HashSet<String>>,
    deck_offsets: HashMap<String, usize>,
    items: Vec<UpcomingEntry>,
}

#[allow(clippy::too_many_arguments)]
fn build_entry(
    starts_at: DateTime<FixedOffset>,
    ends_at: Option<DateTime<FixedOffset>>,
    source: &Source,
    slot_match: Option<&SlotMatch>,
    on_fallback: bool,
    title: String,
    estimated: bool,
    truncated: bool,
) -> UpcomingEntry {
    let dur = ends_at.map(|e| {
        ((e - starts_at).num_microseconds().unwrap_or(0) as f64 / 1_000_000.0)
            .max(0.0)
    });
    UpcomingEntry {
        index: 0,
        is_current: false,
        starts_at: format_dt(starts_at),
        ends_at: ends_at.map(format_dt),
        duration_sec: dur,
        duration_estimated: estimated,
        truncated,
        title,
        source_id: source.id.clone(),
        source_name: source.name.clone(),
        source_type: source.source_type.clone(),
        file_path: None,
        episode_guid: None,
        slot_id: slot_match.map(|m| m.slot.id.clone()),
        slot_name: slot_match.map(|m| m.slot.name.clone()),
        slot_window_start: slot_match.map(|m| m.window_start.clone()),
        slot_selection_mode: slot_match.map(|m| m.slot.selection_mode.clone()),
        on_fallback,
        deck_index: None,
        can_reorder: false,
        can_remove: false,
        can_skip_slot: slot_match.is_some(),
    }
}

fn active_duration(
    data: &ProjectionData,
    snap: &ActiveSnapshot,
) -> (Option<f64>, bool) {
    if let Some(d) = snap.duration_sec {
        if d > 0.0 {
            return (Some(d), false);
        }
    }
    if snap.source.source_type == SourceType::File {
        if let Some(fp) = snap.file_path.as_deref() {
            let (d, est) = file_duration(data, fp);
            return (Some(d), est);
        }
    }
    if snap.source.source_type == SourceType::Podcast {
        return (Some(DEFAULT_PODCAST_DURATION_SEC), true);
    }
    (None, false)
}

fn build_active_entry(
    program: &ProgramDetail,
    data: &ProjectionData,
    now: DateTime<FixedOffset>,
    overrun_cap_sec: f64,
    state: &mut SimState,
    snap: &ActiveSnapshot,
) -> UpcomingEntry {
    let (total_dur, estimated) = active_duration(data, snap);
    let (ends_at, truncated) = if snap.source.source_type == SourceType::Podcast
    {
        if let Some(ref m) = snap.slot_match {
            if let Some(ref ep) = snap.episode {
                state
                    .played_guids
                    .entry(snap.source.id.clone())
                    .or_default()
                    .insert(ep.guid.clone());
            }
            let rem = (total_dur.unwrap_or(DEFAULT_PODCAST_DURATION_SEC)
                - snap.elapsed_sec)
                .max(MIN_REMAINING_SEC);
            let nat = add_secs(now, rem);
            if !m.slot.end_on_episode_conclude {
                let lim =
                    next_interrupt_time(&program.slots, now, m, &state.skipped);
                let (e, t) = clamp_end(nat, lim);
                (Some(e), t)
            } else if let Some(win_end) = parse_dt(&m.window_end) {
                if now < win_end {
                    if let Some(pre) =
                        next_preempt_start(&program.slots, now, m, &state.skipped)
                    {
                        if pre < nat {
                            (Some(pre), true)
                        } else {
                            state
                                .skipped
                                .insert((m.slot.id.clone(), m.window_start.clone()));
                            let (e, t) = clamp_end(
                                nat,
                                Some(add_secs(win_end, overrun_cap_sec)),
                            );
                            (Some(e), t)
                        }
                    } else {
                        state
                            .skipped
                            .insert((m.slot.id.clone(), m.window_start.clone()));
                        let (e, t) = clamp_end(
                            nat,
                            Some(add_secs(win_end, overrun_cap_sec)),
                        );
                        (Some(e), t)
                    }
                } else {
                    let rem_cap = (overrun_cap_sec - snap.overrun_elapsed_sec).max(0.0);
                    state
                        .skipped
                        .insert((m.slot.id.clone(), m.window_start.clone()));
                    let (e, t) = clamp_end(nat, Some(add_secs(now, rem_cap)));
                    (Some(e), t)
                }
            } else {
                (Some(nat), false)
            }
        } else {
            let boundary = next_any_slot_start(&program.slots, now, &state.skipped);
            let rem = (total_dur.unwrap_or(DEFAULT_PODCAST_DURATION_SEC)
                - snap.elapsed_sec)
                .max(MIN_REMAINING_SEC);
            let (e, t) = clamp_end(add_secs(now, rem), boundary);
            (Some(e), t)
        }
    } else {
        let boundary = match snap.slot_match.as_ref() {
            Some(m) => {
                if parse_dt(&m.window_end).map(|we| now >= we).unwrap_or(false) {
                    Some(add_secs(now, MIN_REMAINING_SEC))
                } else {
                    next_interrupt_time(&program.slots, now, m, &state.skipped)
                }
            }
            None => next_any_slot_start(&program.slots, now, &state.skipped),
        };
        match total_dur {
            None => (boundary, false),
            Some(d) => {
                let rem = (d - snap.elapsed_sec).max(MIN_REMAINING_SEC);
                let (e, t) = clamp_end(add_secs(now, rem), boundary);
                (Some(e), t)
            }
        }
    };

    let starts_at = add_secs(now, -snap.elapsed_sec.max(0.0));
    let mut entry = build_entry(
        starts_at,
        ends_at,
        &snap.source,
        snap.slot_match.as_ref(),
        snap.on_fallback,
        snap.title.clone(),
        estimated,
        truncated,
    );
    entry.is_current = true;
    entry.file_path = snap.file_path.clone();
    entry.episode_guid = snap.episode.as_ref().map(|e| e.guid.clone());
    entry
}

fn eval_sim_source(
    data: &ProjectionData,
    state: &SimState,
    src: &Source,
) -> SlotCandidate {
    match src.source_type {
        SourceType::File => {
            let has_files = data
                .peeked_decks
                .get(&src.id)
                .map(|d| !d.is_empty())
                .unwrap_or(false);
            SlotCandidate {
                source: src.clone(),
                playable: has_files,
                episode: None,
            }
        }
        SourceType::Podcast => {
            let eps = data
                .episodes_by_source
                .get(&src.id)
                .map(|v| v.as_slice())
                .unwrap_or(&[]);
            let empty_set = HashSet::new();
            let played = state.played_guids.get(&src.id).unwrap_or(&empty_set);
            let eligible = filter_episodes_at(
                eps,
                &src.podcast_age_filter,
                &src.podcast_order,
                played,
                state.cursor,
            );
            let first = eligible.into_iter().next();
            SlotCandidate {
                source: src.clone(),
                playable: first.is_some(),
                episode: first,
            }
        }
        SourceType::Radio => SlotCandidate {
            source: src.clone(),
            playable: true,
            episode: None,
        },
    }
}

fn emit_file(
    state: &mut SimState,
    data: &ProjectionData,
    source: &Source,
    slot_match: Option<&SlotMatch>,
    on_fallback: bool,
    boundary: Option<DateTime<FixedOffset>>,
) -> bool {
    let deck = match data.peeked_decks.get(&source.id) {
        Some(d) => d,
        None => return false,
    };
    let idx = *state.deck_offsets.get(&source.id).unwrap_or(&0);
    if idx >= deck.len() {
        return false;
    }
    state.deck_offsets.insert(source.id.clone(), idx + 1);
    let file_path = deck[idx].clone();
    let (dur, estimated) = file_duration(data, &file_path);
    let (ends_at, truncated) = clamp_end(add_secs(state.cursor, dur), boundary);
    if ends_at <= state.cursor {
        return false;
    }
    let mut entry = build_entry(
        state.cursor,
        Some(ends_at),
        source,
        slot_match,
        on_fallback,
        file_stem(&file_path),
        estimated,
        truncated,
    );
    entry.file_path = Some(file_path);
    entry.deck_index = Some(idx as i32);
    entry.can_reorder = true;
    entry.can_remove = true;
    state.items.push(entry);
    state.cursor = ends_at;
    true
}

#[allow(clippy::too_many_arguments)]
fn emit_podcast(
    program: &ProgramDetail,
    overrun_cap_sec: f64,
    state: &mut SimState,
    source: &Source,
    slot_match: Option<&SlotMatch>,
    on_fallback: bool,
    ep: &EpisodeInfo,
    boundary: Option<DateTime<FixedOffset>>,
) -> bool {
    state
        .played_guids
        .entry(source.id.clone())
        .or_default()
        .insert(ep.guid.clone());
    let (dur, estimated) = episode_duration(ep);
    let nat_end = add_secs(state.cursor, dur);
    let (ends_at, truncated) = if let Some(m) = slot_match {
        if !m.slot.end_on_episode_conclude {
            let lim =
                next_interrupt_time(&program.slots, state.cursor, m, &state.skipped);
            clamp_end(nat_end, lim)
        } else if let Some(pre) =
            next_preempt_start(&program.slots, state.cursor, m, &state.skipped)
        {
            if pre < nat_end {
                (pre, true)
            } else {
                state
                    .skipped
                    .insert((m.slot.id.clone(), m.window_start.clone()));
                let cap = parse_dt(&m.window_end)
                    .map(|we| add_secs(we, overrun_cap_sec));
                clamp_end(nat_end, cap)
            }
        } else {
            state
                .skipped
                .insert((m.slot.id.clone(), m.window_start.clone()));
            let cap = parse_dt(&m.window_end)
                .map(|we| add_secs(we, overrun_cap_sec));
            clamp_end(nat_end, cap)
        }
    } else {
        clamp_end(nat_end, boundary)
    };
    if ends_at <= state.cursor {
        return false;
    }
    let mut entry = build_entry(
        state.cursor,
        Some(ends_at),
        source,
        slot_match,
        on_fallback,
        ep.title.clone(),
        estimated,
        truncated,
    );
    entry.episode_guid = Some(ep.guid.clone());
    state.items.push(entry);
    state.cursor = ends_at;
    true
}

fn emit_radio(
    state: &mut SimState,
    source: &Source,
    slot_match: Option<&SlotMatch>,
    on_fallback: bool,
    ends_at: Option<DateTime<FixedOffset>>,
) -> bool {
    if let Some(e) = ends_at {
        if e <= state.cursor {
            return false;
        }
    }
    let entry = build_entry(
        state.cursor,
        ends_at,
        source,
        slot_match,
        on_fallback,
        source.name.clone(),
        false,
        false,
    );
    state.items.push(entry);
    if let Some(e) = ends_at {
        state.cursor = e;
    }
    true
}

fn step_slot(
    program: &ProgramDetail,
    picker: &TrackQueueManager,
    data: &ProjectionData,
    overrun_cap_sec: f64,
    state: &mut SimState,
    slot_match: &SlotMatch,
) -> bool {
    let cands: Vec<SlotCandidate> = slot_match
        .slot
        .source_ids
        .iter()
        .filter_map(|sid| data.sources.get(sid))
        .map(|src| eval_sim_source(data, state, src))
        .collect();
    let Some(chosen) = picker.choose_slot_candidate(
        program.id.clone(),
        slot_match.clone(),
        cands,
    ) else {
        state
            .skipped
            .insert((slot_match.slot.id.clone(), slot_match.window_start.clone()));
        return true;
    };
    let boundary =
        next_interrupt_time(&program.slots, state.cursor, slot_match, &state.skipped);
    match chosen.source.source_type {
        SourceType::File => {
            emit_file(state, data, &chosen.source, Some(slot_match), false, boundary)
        }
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
            ),
            None => false,
        },
        SourceType::Radio => {
            emit_radio(state, &chosen.source, Some(slot_match), false, boundary)
        }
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
        SourceType::File => emit_file(state, data, src, None, on_fb, boundary),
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
                ),
                None => false,
            }
        }
        SourceType::Radio => emit_radio(state, src, None, on_fb, boundary),
    }
}

fn step_default(
    program: &ProgramDetail,
    data: &ProjectionData,
    overrun_cap_sec: f64,
    state: &mut SimState,
) -> bool {
    let boundary = next_any_slot_start(&program.slots, state.cursor, &state.skipped);
    for (src_id, on_fb) in [
        (program.default_source_id.as_str(), false),
        (program.fallback_source_id.as_str(), true),
    ] {
        if try_emit_bg(
            program,
            data,
            overrun_cap_sec,
            state,
            src_id,
            on_fb,
            boundary,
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

#[allow(clippy::too_many_arguments)]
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
    let mut state = SimState {
        cursor: now,
        skipped: skipped_keys.clone(),
        played_guids: data
            .played_guids
            .iter()
            .map(|(k, v)| (k.clone(), v.iter().cloned().collect()))
            .collect(),
        deck_offsets: HashMap::new(),
        items: Vec::new(),
    };
    let future_skipped = count_future_skipped_set(skipped_keys, now);
    let current = active.map(|snap| {
        build_active_entry(program, data, now, overrun_cap_sec, &mut state, snap)
    });
    if let Some(ref cur) = current {
        match cur.ends_at.as_deref().and_then(parse_dt) {
            Some(end_dt) => state.cursor = end_dt,
            None => {
                return ProjectionResult {
                    current,
                    items: Vec::new(),
                    skipped_slot_count: future_skipped,
                };
            }
        }
    }
    let max_steps = limit.max(1) * MAX_SIM_STEPS_FACTOR;
    for _ in 0..max_steps {
        if state.items.len() >= limit {
            break;
        }
        let matches =
            active_slot_matches_at(&program.slots, state.cursor, &state.skipped);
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
    }
}

#[uniffi::export]
#[allow(clippy::too_many_arguments)]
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
