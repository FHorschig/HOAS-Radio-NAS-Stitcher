use std::collections::{HashMap, HashSet};
use std::path::Path;

use chrono::{DateTime, Duration, FixedOffset};

use crate::content_rules::{
    earliest_dt, effective_episodes_for_source, filter_content_episodes_at, history_source_id,
    is_radio_content_playable_at, next_higher_radio_window_start, radio_window_active_end_at,
    radio_window_of,
};
use crate::models::{
    ActiveSnapshot, EpisodeInfo, ManualQueueEntry, PodcastFillMode, ProgramDetail, ProjectionData,
    SelectionMode, SlotCandidate, SlotMatch, Source, SourceType, UpcomingEntry,
};
use crate::projector_time::{next_any_slot_start, next_interrupt_time, next_preempt_start};
use crate::scheduler::{format_dt, parse_dt};

pub const DEFAULT_TRACK_DURATION_SEC: f64 = 210.0;
pub const DEFAULT_PODCAST_DURATION_SEC: f64 = 900.0;
pub const MIN_REMAINING_SEC: f64 = 1.0;

pub struct SimState {
    pub cursor: DateTime<FixedOffset>,
    pub skipped: HashSet<(String, String)>,
    pub consumed_slot_sources: HashMap<(String, String), HashSet<String>>,
    pub played_guids: HashMap<String, HashSet<String>>,
    pub deck_offsets: HashMap<String, usize>,
    pub items: Vec<UpcomingEntry>,
}

pub struct EntrySpec<'a> {
    pub starts_at: DateTime<FixedOffset>,
    pub ends_at: Option<DateTime<FixedOffset>>,
    pub source: &'a Source,
    pub slot_match: Option<&'a SlotMatch>,
    pub on_fallback: bool,
    pub title: String,
    pub estimated: bool,
    pub truncated: bool,
}

pub fn add_secs(dt: DateTime<FixedOffset>, secs: f64) -> DateTime<FixedOffset> {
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

pub fn build_entry(spec: EntrySpec<'_>) -> UpcomingEntry {
    let dur = spec.ends_at.map(|e| {
        ((e - spec.starts_at).num_microseconds().unwrap_or(0) as f64 / 1_000_000.0).max(0.0)
    });
    UpcomingEntry {
        index: 0,
        is_current: false,
        is_manual: false,
        manual_id: None,
        starts_at: format_dt(spec.starts_at),
        ends_at: spec.ends_at.map(format_dt),
        duration_sec: dur,
        duration_estimated: spec.estimated,
        truncated: spec.truncated,
        title: spec.title,
        source_id: spec.source.id.clone(),
        source_name: spec.source.name.clone(),
        source_type: spec.source.source_type.clone(),
        file_path: None,
        episode_guid: None,
        slot_id: spec.slot_match.map(|m| m.slot.id.clone()),
        slot_name: spec.slot_match.map(|m| m.slot.name.clone()),
        slot_window_start: spec.slot_match.map(|m| m.window_start.clone()),
        slot_selection_mode: spec.slot_match.map(|m| m.slot.selection_mode.clone()),
        on_fallback: spec.on_fallback,
        deck_index: None,
        can_reorder: false,
        can_remove: false,
        can_skip_slot: spec.slot_match.is_some(),
    }
}

fn active_duration(data: &ProjectionData, snap: &ActiveSnapshot) -> (Option<f64>, bool) {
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

fn apply_post_item_slot_state(
    state: &mut SimState,
    slot_match: &SlotMatch,
    source: &Source,
    ends_at: DateTime<FixedOffset>,
    truncated: bool,
) {
    let slot_key = (slot_match.slot.id.clone(), slot_match.window_start.clone());
    if let Some(win_end) = parse_dt(&slot_match.window_end) {
        if ends_at >= win_end {
            state.skipped.insert(slot_key.clone());
            state.consumed_slot_sources.remove(&slot_key);
            return;
        }
    }
    if source.source_type != SourceType::Podcast || truncated {
        return;
    }
    match slot_match.slot.fill_mode_for(&source.id) {
        PodcastFillMode::EndEarly => {
            state.skipped.insert(slot_key.clone());
            state.consumed_slot_sources.remove(&slot_key);
        }
        PodcastFillMode::NextSource => {
            state
                .consumed_slot_sources
                .entry(slot_key)
                .or_default()
                .insert(source.id.clone());
        }
        PodcastFillMode::PlayAnother => {}
    }
}

#[allow(clippy::too_many_arguments)]
fn compute_slot_item_end(
    program: &ProgramDetail,
    start_dt: DateTime<FixedOffset>,
    nat_end: DateTime<FixedOffset>,
    overrun_cap_sec: f64,
    overrun_elapsed_sec: f64,
    state: &mut SimState,
    slot_match: &SlotMatch,
    source: &Source,
    boundary: Option<DateTime<FixedOffset>>,
    higher_radio: Option<DateTime<FixedOffset>>,
) -> (DateTime<FixedOffset>, bool) {
    let (ends_at, truncated) = if !slot_match.slot.soft_end {
        let lim = earliest_dt(
            next_interrupt_time(&program.slots, start_dt, slot_match, &state.skipped),
            boundary,
        );
        clamp_end(nat_end, lim)
    } else if let Some(win_end) = parse_dt(&slot_match.window_end) {
        if start_dt >= win_end {
            let rem_cap = (overrun_cap_sec - overrun_elapsed_sec).max(0.0);
            clamp_end(nat_end, Some(add_secs(start_dt, rem_cap)))
        } else {
            let higher_in_win = higher_radio.filter(|dt| *dt < win_end);
            let pre = earliest_dt(
                next_preempt_start(&program.slots, start_dt, slot_match, &state.skipped),
                higher_in_win,
            );
            if let Some(p) = pre.filter(|dt| *dt < nat_end) {
                (p, true)
            } else {
                clamp_end(nat_end, Some(add_secs(win_end, overrun_cap_sec)))
            }
        }
    } else {
        (nat_end, false)
    };
    apply_post_item_slot_state(state, slot_match, source, ends_at, truncated);
    (ends_at, truncated)
}

pub fn build_active_entry(
    program: &ProgramDetail,
    data: &ProjectionData,
    now: DateTime<FixedOffset>,
    overrun_cap_sec: f64,
    state: &mut SimState,
    snap: &ActiveSnapshot,
) -> UpcomingEntry {
    let (total_dur, estimated) = active_duration(data, snap);
    let (ends_at, truncated) = if snap.is_manual {
        if let Some(ref ep) = snap.episode {
            state
                .played_guids
                .entry(history_source_id(&snap.source).to_string())
                .or_default()
                .insert(ep.guid.clone());
        }
        let fallback = if snap.source.source_type == SourceType::Podcast {
            DEFAULT_PODCAST_DURATION_SEC
        } else {
            DEFAULT_TRACK_DURATION_SEC
        };
        let rem = (total_dur.unwrap_or(fallback) - snap.elapsed_sec).max(MIN_REMAINING_SEC);
        (Some(add_secs(now, rem)), false)
    } else if !snap.on_fallback
        && snap.slot_match.is_some()
        && matches!(
            snap.source.source_type,
            SourceType::Podcast | SourceType::File
        )
    {
        let slot_match = snap.slot_match.as_ref().unwrap();
        if let Some(ref ep) = snap.episode {
            state
                .played_guids
                .entry(history_source_id(&snap.source).to_string())
                .or_default()
                .insert(ep.guid.clone());
        }
        let fallback = if snap.source.source_type == SourceType::Podcast {
            DEFAULT_PODCAST_DURATION_SEC
        } else {
            DEFAULT_TRACK_DURATION_SEC
        };
        let rem = (total_dur.unwrap_or(fallback) - snap.elapsed_sec).max(MIN_REMAINING_SEC);
        let nat = add_secs(now, rem);
        let higher = if slot_match.slot.selection_mode == SelectionMode::Queue {
            next_higher_radio_window_start(
                &data.sources,
                &slot_match.slot.source_ids,
                Some(&snap.source.id),
                now,
            )
        } else {
            None
        };
        let base_boundary = earliest_dt(
            next_interrupt_time(&program.slots, now, slot_match, &state.skipped),
            higher,
        );
        let (end, trunc) = compute_slot_item_end(
            program,
            now,
            nat,
            overrun_cap_sec,
            snap.overrun_elapsed_sec,
            state,
            slot_match,
            &snap.source,
            base_boundary,
            higher,
        );
        (Some(end), trunc)
    } else if snap.source.source_type == SourceType::Podcast {
        let eff_ids = program.effective_source_ids();
        let boundary = earliest_dt(
            next_any_slot_start(&program.slots, now, &state.skipped),
            next_higher_radio_window_start(&data.sources, &eff_ids, Some(&snap.source.id), now),
        );
        let rem = (total_dur.unwrap_or(DEFAULT_PODCAST_DURATION_SEC) - snap.elapsed_sec)
            .max(MIN_REMAINING_SEC);
        let (end, trunc) = clamp_end(add_secs(now, rem), boundary);
        (Some(end), trunc)
    } else {
        let base_boundary = match snap.slot_match.as_ref() {
            Some(m) => {
                if parse_dt(&m.window_end).map(|we| now >= we).unwrap_or(false) {
                    Some(add_secs(now, MIN_REMAINING_SEC))
                } else {
                    let b = next_interrupt_time(&program.slots, now, m, &state.skipped);
                    if m.slot.selection_mode == SelectionMode::Queue {
                        earliest_dt(
                            b,
                            next_higher_radio_window_start(
                                &data.sources,
                                &m.slot.source_ids,
                                Some(&snap.source.id),
                                now,
                            ),
                        )
                    } else {
                        b
                    }
                }
            }
            None => {
                let eff_ids = program.effective_source_ids();
                earliest_dt(
                    next_any_slot_start(&program.slots, now, &state.skipped),
                    next_higher_radio_window_start(
                        &data.sources,
                        &eff_ids,
                        Some(&snap.source.id),
                        now,
                    ),
                )
            }
        };
        let radio_end =
            radio_window_of(&snap.source).and_then(|w| radio_window_active_end_at(w, now));
        let boundary = earliest_dt(base_boundary, radio_end);
        match total_dur {
            None => (boundary, false),
            Some(d) => {
                let rem = (d - snap.elapsed_sec).max(MIN_REMAINING_SEC);
                let (end, trunc) = clamp_end(add_secs(now, rem), boundary);
                (Some(end), trunc)
            }
        }
    };

    let mut entry = build_entry(EntrySpec {
        starts_at: add_secs(now, -snap.elapsed_sec.max(0.0)),
        ends_at,
        source: &snap.source,
        slot_match: snap.slot_match.as_ref(),
        on_fallback: snap.on_fallback,
        title: snap.title.clone(),
        estimated,
        truncated,
    });
    entry.is_current = true;
    entry.is_manual = snap.is_manual;
    if snap.is_manual {
        entry.can_skip_slot = false;
    }
    entry.file_path = snap.file_path.clone();
    entry.episode_guid = snap.episode.as_ref().map(|e| e.guid.clone());
    entry
}

pub fn emit_manual_entry(
    state: &mut SimState,
    data: &ProjectionData,
    manual: &ManualQueueEntry,
) -> bool {
    let (dur, estimated) = match manual.source_type {
        SourceType::File => {
            if let Some(fp) = manual.file_path.as_deref() {
                let (d, est) = file_duration(data, fp);
                if !est {
                    (d, false)
                } else if let Some(md) = manual.duration_sec.filter(|v| *v > 0.0) {
                    (md, false)
                } else {
                    (d, true)
                }
            } else {
                (DEFAULT_TRACK_DURATION_SEC, true)
            }
        }
        SourceType::Podcast => {
            if let Some(ref ep) = manual.episode {
                let hist_sid = data
                    .sources
                    .get(&manual.source_id)
                    .map(history_source_id)
                    .unwrap_or(manual.source_id.as_str())
                    .to_string();
                state
                    .played_guids
                    .entry(hist_sid)
                    .or_default()
                    .insert(ep.guid.clone());
                let (d, est) = episode_duration(ep);
                if !est {
                    (d, false)
                } else if let Some(md) = manual.duration_sec.filter(|v| *v > 0.0) {
                    (md, false)
                } else {
                    (d, true)
                }
            } else {
                (DEFAULT_PODCAST_DURATION_SEC, true)
            }
        }
        SourceType::Radio => return false,
    };
    let ends_at = add_secs(state.cursor, dur);
    let title = if !manual.title.is_empty() {
        manual.title.clone()
    } else if let Some(fp) = manual.file_path.as_deref() {
        file_stem(fp)
    } else if let Some(ref ep) = manual.episode {
        ep.title.clone()
    } else {
        manual.source_name.clone()
    };
    let entry = UpcomingEntry {
        index: 0,
        is_current: false,
        is_manual: true,
        manual_id: Some(manual.id.clone()),
        starts_at: format_dt(state.cursor),
        ends_at: Some(format_dt(ends_at)),
        duration_sec: Some(dur),
        duration_estimated: estimated,
        truncated: false,
        title,
        source_id: manual.source_id.clone(),
        source_name: manual.source_name.clone(),
        source_type: manual.source_type.clone(),
        file_path: manual.file_path.clone(),
        episode_guid: manual.episode.as_ref().map(|e| e.guid.clone()),
        slot_id: None,
        slot_name: None,
        slot_window_start: None,
        slot_selection_mode: None,
        on_fallback: false,
        deck_index: None,
        can_reorder: false,
        can_remove: true,
        can_skip_slot: false,
    };
    state.items.push(entry);
    state.cursor = ends_at;
    true
}

pub fn eval_sim_source(data: &ProjectionData, state: &SimState, src: &Source) -> SlotCandidate {
    match src.source_type {
        SourceType::File => {
            let playable = data
                .peeked_decks
                .get(&src.id)
                .map(|d| !d.is_empty())
                .unwrap_or(false);
            SlotCandidate {
                source: src.clone(),
                playable,
                episode: None,
            }
        }
        SourceType::Podcast => {
            let eps = effective_episodes_for_source(src, &data.episodes_by_source);
            let empty_set = HashSet::new();
            let played = state
                .played_guids
                .get(history_source_id(src))
                .unwrap_or(&empty_set);
            let first = filter_content_episodes_at(eps, src, played, state.cursor)
                .into_iter()
                .next();
            SlotCandidate {
                source: src.clone(),
                playable: first.is_some(),
                episode: first,
            }
        }
        SourceType::Radio => SlotCandidate {
            source: src.clone(),
            playable: is_radio_content_playable_at(src, state.cursor),
            episode: None,
        },
    }
}

#[allow(clippy::too_many_arguments)]
pub fn emit_file(
    program: &ProgramDetail,
    overrun_cap_sec: f64,
    state: &mut SimState,
    data: &ProjectionData,
    source: &Source,
    slot_match: Option<&SlotMatch>,
    on_fallback: bool,
    boundary: Option<DateTime<FixedOffset>>,
    higher_radio: Option<DateTime<FixedOffset>>,
) -> bool {
    let Some(deck) = data.peeked_decks.get(&source.id) else {
        return false;
    };
    let idx = *state.deck_offsets.get(&source.id).unwrap_or(&0);
    if idx >= deck.len() {
        return false;
    }
    state.deck_offsets.insert(source.id.clone(), idx + 1);
    let file_path = deck[idx].clone();
    let (dur, estimated) = file_duration(data, &file_path);
    let nat_end = add_secs(state.cursor, dur);
    let (ends_at, truncated) = if let Some(m) = slot_match.filter(|_| !on_fallback) {
        compute_slot_item_end(
            program,
            state.cursor,
            nat_end,
            overrun_cap_sec,
            0.0,
            state,
            m,
            source,
            boundary,
            higher_radio,
        )
    } else {
        clamp_end(nat_end, boundary)
    };
    if ends_at <= state.cursor {
        return false;
    }
    let mut entry = build_entry(EntrySpec {
        starts_at: state.cursor,
        ends_at: Some(ends_at),
        source,
        slot_match,
        on_fallback,
        title: file_stem(&file_path),
        estimated,
        truncated,
    });
    entry.file_path = Some(file_path);
    entry.deck_index = Some(idx as i32);
    entry.can_reorder = true;
    entry.can_remove = true;
    state.items.push(entry);
    state.cursor = ends_at;
    true
}

#[allow(clippy::too_many_arguments)]
pub fn emit_podcast(
    program: &ProgramDetail,
    overrun_cap_sec: f64,
    state: &mut SimState,
    source: &Source,
    slot_match: Option<&SlotMatch>,
    on_fallback: bool,
    ep: &EpisodeInfo,
    boundary: Option<DateTime<FixedOffset>>,
    higher_radio: Option<DateTime<FixedOffset>>,
) -> bool {
    state
        .played_guids
        .entry(history_source_id(source).to_string())
        .or_default()
        .insert(ep.guid.clone());
    let (dur, estimated) = episode_duration(ep);
    let nat_end = add_secs(state.cursor, dur);
    let (ends_at, truncated) = if let Some(m) = slot_match.filter(|_| !on_fallback) {
        compute_slot_item_end(
            program,
            state.cursor,
            nat_end,
            overrun_cap_sec,
            0.0,
            state,
            m,
            source,
            boundary,
            higher_radio,
        )
    } else {
        clamp_end(nat_end, boundary)
    };
    if ends_at <= state.cursor {
        return false;
    }
    let mut entry = build_entry(EntrySpec {
        starts_at: state.cursor,
        ends_at: Some(ends_at),
        source,
        slot_match,
        on_fallback,
        title: ep.title.clone(),
        estimated,
        truncated,
    });
    entry.episode_guid = Some(ep.guid.clone());
    state.items.push(entry);
    state.cursor = ends_at;
    true
}

pub fn emit_radio(
    state: &mut SimState,
    source: &Source,
    slot_match: Option<&SlotMatch>,
    on_fallback: bool,
    ends_at: Option<DateTime<FixedOffset>>,
) -> bool {
    let win_end = radio_window_of(source).and_then(|w| radio_window_active_end_at(w, state.cursor));
    let eff_end = earliest_dt(ends_at, win_end);
    if let Some(e) = eff_end {
        if e <= state.cursor {
            return false;
        }
    }
    let entry = build_entry(EntrySpec {
        starts_at: state.cursor,
        ends_at: eff_end,
        source,
        slot_match,
        on_fallback,
        title: source.name.clone(),
        estimated: false,
        truncated: false,
    });
    state.items.push(entry);
    if let Some(e) = eff_end {
        state.cursor = e;
    }
    true
}
