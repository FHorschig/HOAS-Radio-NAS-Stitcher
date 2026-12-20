use std::collections::{BinaryHeap, HashMap, HashSet};

use chrono::{DateTime, Utc};
use rand::rngs::StdRng;
use rand::seq::SliceRandom;
use rand::Rng;

use crate::models::TrackVoteState;

pub const HOTNESS_HALF_LIFE_SECS: f64 = 7.0 * 86_400.0;
pub const LIKE_FLOOR_BONUS: f64 = 0.25;
pub const HOTNESS_ALPHA: f64 = 0.75;
pub const HOTNESS_MAX: f64 = 4.0;
pub const LIVE_HEAD_PROTECT: usize = 3;

const JITTER_FRACTION: f64 = 0.15;

pub fn parse_utc_opt(raw: Option<&str>) -> Option<DateTime<Utc>> {
    raw.and_then(|s| {
        let trimmed = s.trim();
        if trimmed.is_empty() {
            None
        } else {
            DateTime::parse_from_rfc3339(trimmed)
                .ok()
                .map(|dt| dt.with_timezone(&Utc))
        }
    })
}

pub fn parse_utc(raw: Option<&str>) -> DateTime<Utc> {
    parse_utc_opt(raw).unwrap_or_else(Utc::now)
}

pub fn compute_effective_hotness(
    vote: i32,
    hotness: f64,
    hotness_updated_at: Option<&str>,
    now: DateTime<Utc>,
) -> f64 {
    if vote == -1 || hotness <= 0.0 {
        return 0.0;
    }
    let clamped = hotness.clamp(0.0, HOTNESS_MAX);
    let Some(updated) = parse_utc_opt(hotness_updated_at) else {
        return clamped;
    };
    let elapsed_secs = (now - updated).num_milliseconds().max(0) as f64 / 1000.0;
    (clamped * 0.5_f64.powf(elapsed_secs / HOTNESS_HALF_LIFE_SECS)).clamp(0.0, HOTNESS_MAX)
}

pub fn compute_effective_weight(vote: i32, like_count: i32, effective_hotness: f64) -> f64 {
    if vote == -1 {
        return 0.0;
    }
    let floor = if like_count > 0 {
        LIKE_FLOOR_BONUS
    } else {
        0.0
    };
    1.0 + floor + HOTNESS_ALPHA * effective_hotness.clamp(0.0, HOTNESS_MAX)
}

pub fn hydrate_vote_state(
    file_path: &str,
    vote: i32,
    like_count: i32,
    hotness: f64,
    hotness_updated_at: Option<String>,
    now: DateTime<Utc>,
) -> TrackVoteState {
    let norm_vote = vote.signum();
    if norm_vote == -1 {
        return TrackVoteState {
            file_path: file_path.to_string(),
            vote: -1,
            like_count: 0,
            hotness: 0.0,
            hotness_updated_at: None,
            effective_hotness: 0.0,
            effective_weight: 0.0,
        };
    }
    let clean_likes = like_count.max(0);
    if norm_vote == 0 && clean_likes == 0 {
        return TrackVoteState {
            file_path: file_path.to_string(),
            vote: 0,
            like_count: 0,
            hotness: 0.0,
            hotness_updated_at: None,
            effective_hotness: 0.0,
            effective_weight: 1.0,
        };
    }
    let eff_hot = compute_effective_hotness(norm_vote, hotness, hotness_updated_at.as_deref(), now);
    let eff_weight = compute_effective_weight(norm_vote, clean_likes, eff_hot);
    TrackVoteState {
        file_path: file_path.to_string(),
        vote: norm_vote,
        like_count: clean_likes,
        hotness: hotness.clamp(0.0, HOTNESS_MAX),
        hotness_updated_at,
        effective_hotness: eff_hot,
        effective_weight: eff_weight,
    }
}

pub fn apply_vote_transition(
    prev: Option<&TrackVoteState>,
    file_path: &str,
    action_vote: i32,
    now: DateTime<Utc>,
) -> TrackVoteState {
    if action_vote > 0 {
        let prev_eff = match prev {
            Some(p) if p.vote != -1 => {
                compute_effective_hotness(p.vote, p.hotness, p.hotness_updated_at.as_deref(), now)
            }
            _ => 0.0,
        };
        let new_hotness = (prev_eff + 1.0).min(HOTNESS_MAX);
        let new_likes = match prev {
            Some(p) if p.vote != -1 => p.like_count.max(0).saturating_add(1),
            _ => 1,
        };
        return hydrate_vote_state(
            file_path,
            1,
            new_likes,
            new_hotness,
            Some(now.to_rfc3339()),
            now,
        );
    }
    if action_vote < 0 {
        return hydrate_vote_state(file_path, -1, 0, 0.0, None, now);
    }
    hydrate_vote_state(file_path, 0, 0, 0.0, None, now)
}

#[uniffi::export]
pub fn compute_vote_transition(
    prev: Option<TrackVoteState>,
    file_path: String,
    action_vote: i32,
    now_iso: String,
) -> TrackVoteState {
    let now = parse_utc(Some(&now_iso));
    apply_vote_transition(prev.as_ref(), &file_path, action_vote, now)
}

#[uniffi::export]
pub fn evaluate_vote_state(state: TrackVoteState, now_iso: String) -> TrackVoteState {
    let now = parse_utc(Some(&now_iso));
    hydrate_vote_state(
        &state.file_path,
        state.vote,
        state.like_count,
        state.hotness,
        state.hotness_updated_at,
        now,
    )
}

pub fn is_vote_unrated(state: Option<&TrackVoteState>) -> bool {
    match state {
        None => true,
        Some(s) => s.vote == 0 && s.like_count == 0,
    }
}

pub fn apply_vote_level(file_path: &str, level: i32, now: DateTime<Utc>) -> TrackVoteState {
    if level < 0 {
        return hydrate_vote_state(file_path, -1, 0, 0.0, None, now);
    }
    if level == 0 {
        return hydrate_vote_state(file_path, 0, 0, 0.0, None, now);
    }
    let clamped = level.clamp(1, HOTNESS_MAX as i32);
    hydrate_vote_state(
        file_path,
        1,
        clamped,
        clamped as f64,
        Some(now.to_rfc3339()),
        now,
    )
}

#[uniffi::export]
pub fn compute_vote_level(file_path: String, level: i32, now_iso: String) -> TrackVoteState {
    let now = parse_utc(Some(&now_iso));
    apply_vote_level(&file_path, level, now)
}

fn pop_disliked(
    disliked: &[String],
    disliked_deck: &mut Vec<String>,
    rng: &mut StdRng,
) -> Option<String> {
    if disliked.is_empty() {
        disliked_deck.clear();
        return None;
    }
    let valid: HashSet<&str> = disliked.iter().map(String::as_str).collect();
    disliked_deck.retain(|f| valid.contains(f.as_str()));
    if disliked_deck.is_empty() {
        *disliked_deck = disliked.to_vec();
        disliked_deck.shuffle(rng);
    }
    Some(disliked_deck.remove(0))
}

fn dedup_and_partition(
    files: &[String],
    votes: &HashMap<String, TrackVoteState>,
    now: DateTime<Utc>,
) -> (Vec<(String, f64)>, Vec<String>) {
    let mut seen: HashSet<&str> = HashSet::new();
    let mut primary = Vec::new();
    let mut disliked = Vec::new();
    for path in files {
        if !seen.insert(path.as_str()) {
            continue;
        }
        match votes.get(path) {
            Some(st) if st.vote == -1 => disliked.push(path.clone()),
            Some(st) => {
                let eff_hot = compute_effective_hotness(
                    st.vote,
                    st.hotness,
                    st.hotness_updated_at.as_deref(),
                    now,
                );
                let weight = compute_effective_weight(st.vote, st.like_count, eff_hot);
                primary.push((path.clone(), weight));
            }
            None => primary.push((path.clone(), 1.0)),
        }
    }
    (primary, disliked)
}

fn compute_copy_counts(primary: &[(String, f64)], rng: &mut StdRng) -> Vec<usize> {
    let mut counts: Vec<usize> = primary
        .iter()
        .map(|(_, w)| {
            let clamped = w.max(1.0);
            let floor_val = clamped.floor();
            let frac = (clamped - floor_val).clamp(0.0, 1.0);
            let extra = usize::from(frac > 0.0 && rng.gen::<f64>() < frac);
            (floor_val as usize + extra).max(1)
        })
        .collect();
    if counts.len() >= 2 {
        let total: usize = counts.iter().sum();
        if let Some((max_idx, &max_val)) = counts.iter().enumerate().max_by_key(|(_, v)| *v) {
            let other_sum = total - max_val;
            if max_val > other_sum {
                counts[max_idx] = other_sum.max(1);
            }
        }
    }
    counts
}

fn jittered_sequence(primary: &[(String, f64)], counts: &[usize], rng: &mut StdRng) -> Vec<String> {
    let mut keyed: Vec<(f64, String)> = Vec::new();
    for ((path, _), &copies) in primary.iter().zip(counts.iter()) {
        let phi: f64 = rng.gen();
        let delta = 1.0 / (copies as f64);
        let jitter_lim = JITTER_FRACTION * delta;
        for j in 0..copies {
            let eps = if jitter_lim > 0.0 {
                rng.gen_range(-jitter_lim..=jitter_lim)
            } else {
                0.0
            };
            let key = (phi + (j as f64) * delta + eps).rem_euclid(1.0);
            keyed.push((key, path.clone()));
        }
    }
    keyed.sort_by(|a, b| a.0.total_cmp(&b.0));
    keyed.into_iter().map(|(_, path)| path).collect()
}

fn best_rotate(seq: &mut [String], last: Option<&str>) {
    let n = seq.len();
    if n <= 1 {
        return;
    }
    let total_circ_adj: usize = (0..n).filter(|&i| seq[i] == seq[(i + 1) % n]).count();
    let best = (0..n)
        .min_by_key(|&rot| {
            let prev = (rot + n - 1) % n;
            let adj = total_circ_adj - usize::from(seq[prev] == seq[rot]);
            let boundary = usize::from(last == Some(seq[rot].as_str()));
            (boundary, adj)
        })
        .unwrap_or(0);
    if best > 0 {
        seq.rotate_left(best);
    }
}

fn find_conflict_index(seq: &[String], last: Option<&str>) -> Option<usize> {
    if seq.is_empty() {
        return None;
    }
    if last == Some(seq[0].as_str()) {
        return Some(0);
    }
    for i in 0..seq.len().saturating_sub(1) {
        if seq[i] == seq[i + 1] {
            return Some(i + 1);
        }
    }
    None
}

fn is_valid_insert_pos(seq: &[String], pos: usize, item: &str, last: Option<&str>) -> bool {
    if pos == 0 {
        return last != Some(item) && seq.first().map(|f| f != item).unwrap_or(true);
    }
    if pos >= seq.len() {
        return seq.last().map(|f| f != item).unwrap_or(true);
    }
    seq[pos - 1] != item && seq[pos] != item
}

fn pick_spaced_valid_pos(
    seq: &[String],
    range_start: usize,
    item: &str,
    last: Option<&str>,
    rng: &mut StdRng,
) -> Option<usize> {
    let start = range_start.min(seq.len());
    let occs: Vec<usize> = seq
        .iter()
        .enumerate()
        .filter_map(|(i, v)| (v.as_str() == item).then_some(i))
        .collect();
    let mut occ_idx = 0usize;
    let mut best_dist = 0usize;
    let mut candidates: Vec<usize> = Vec::new();
    for pos in start..=seq.len() {
        while occ_idx < occs.len() && occs[occ_idx] < pos {
            occ_idx += 1;
        }
        let eff_last = if pos == 0 { last } else { None };
        if !is_valid_insert_pos(seq, pos, item, eff_last) {
            continue;
        }
        let left_dist = if occ_idx > 0 {
            pos - occs[occ_idx - 1]
        } else {
            seq.len() + 1
        };
        let right_dist = if occ_idx < occs.len() {
            occs[occ_idx] + 1 - pos
        } else {
            seq.len() + 1
        };
        let dist = left_dist.min(right_dist);
        if dist > best_dist {
            best_dist = dist;
            candidates.clear();
            candidates.push(pos);
        } else if dist == best_dist {
            candidates.push(pos);
        }
    }
    if candidates.is_empty() {
        None
    } else {
        Some(candidates[rng.gen_range(0..candidates.len())])
    }
}

type HeapItem = (usize, u64, String);

fn pop_interleave_item(
    heap: &mut BinaryHeap<HeapItem>,
    held: &mut Option<HeapItem>,
    avoid: Option<&str>,
) -> HeapItem {
    let Some(top) = heap.pop() else {
        return held.take().unwrap();
    };
    if avoid == Some(top.2.as_str()) {
        if let Some(alt) = heap.pop() {
            heap.push(top);
            return alt;
        }
    }
    top
}

fn interleave_non_adjacent(seq: &mut Vec<String>, last: Option<&str>, rng: &mut StdRng) {
    let mut counts: HashMap<String, usize> = HashMap::new();
    for item in seq.drain(..) {
        *counts.entry(item).or_insert(0) += 1;
    }
    let total: usize = counts.values().sum();
    let mut heap: BinaryHeap<HeapItem> = counts
        .into_iter()
        .filter(|(_, c)| *c > 0)
        .map(|(k, c)| (c, rng.gen::<u64>(), k))
        .collect();
    let mut held: Option<HeapItem> = None;
    for step in 0..total {
        let avoid = if step == 0 { last } else { None };
        let (c, _, item) = pop_interleave_item(&mut heap, &mut held, avoid);
        if let Some(prev_entry) = held.take() {
            heap.push(prev_entry);
        }
        seq.push(item.clone());
        if c > 1 {
            held = Some((c - 1, rng.gen::<u64>(), item));
        }
    }
}

const MAX_LOCAL_REPAIR_STEPS: usize = 64;

pub fn repair_no_adjacent(seq: &mut Vec<String>, last: Option<&str>, rng: &mut StdRng) {
    if seq.len() <= 1 {
        return;
    }
    best_rotate(seq, last);
    let max_steps = seq.len().min(MAX_LOCAL_REPAIR_STEPS);
    for _ in 0..max_steps {
        let Some(conflict) = find_conflict_index(seq, last) else {
            return;
        };
        let item = seq.remove(conflict);
        if let Some(pos) = pick_spaced_valid_pos(seq, 0, &item, last, rng) {
            seq.insert(pos, item);
        } else {
            seq.insert(conflict, item);
            break;
        }
    }
    if find_conflict_index(seq, last).is_some() {
        interleave_non_adjacent(seq, last, rng);
    }
}

pub fn build_weighted_cycle(
    files: &[String],
    votes: &HashMap<String, TrackVoteState>,
    now: DateTime<Utc>,
    last: Option<&str>,
    disliked_deck: &mut Vec<String>,
    rng: &mut StdRng,
) -> Vec<String> {
    let (primary, disliked) = dedup_and_partition(files, votes, now);
    if primary.is_empty() {
        let mut out = disliked;
        out.shuffle(rng);
        if out.len() > 1 && last == Some(out[0].as_str()) {
            let first = out.remove(0);
            out.push(first);
        }
        return out;
    }
    if primary.len() == 1 {
        let only = primary[0].0.clone();
        let Some(d) = pop_disliked(&disliked, disliked_deck, rng) else {
            return vec![only];
        };
        return if last == Some(only.as_str()) {
            vec![d, only]
        } else {
            vec![only, d]
        };
    }

    let counts = compute_copy_counts(&primary, rng);
    let mut seq = jittered_sequence(&primary, &counts, rng);
    repair_no_adjacent(&mut seq, last, rng);
    if let Some(d) = pop_disliked(&disliked, disliked_deck, rng) {
        seq.push(d);
    }
    seq
}

fn insert_boosted_copies(
    queue: &mut Vec<String>,
    known_files: &HashSet<String>,
    state: &TrackVoteState,
    last: Option<&str>,
    now: DateTime<Utc>,
    rng: &mut StdRng,
) {
    let protect = LIVE_HEAD_PROTECT.min(queue.len());
    if queue.len() <= protect {
        return;
    }
    let eff_hot = compute_effective_hotness(
        state.vote,
        state.hotness,
        state.hotness_updated_at.as_deref(),
        now,
    );
    let weight = compute_effective_weight(state.vote, state.like_count, eff_hot);
    let tail_len = queue.len() - protect;
    let pool_size = known_files.len().max(1);
    let max_copies = tail_len.div_ceil(2);
    let target = ((weight * tail_len as f64) / pool_size as f64)
        .round()
        .max(1.0) as usize;
    let capped = target.min(max_copies);
    let existing = queue[protect..]
        .iter()
        .filter(|f| *f == &state.file_path)
        .count();
    let to_add = capped.saturating_sub(existing);
    for _ in 0..to_add {
        let eff_last = if protect == 0 { last } else { None };
        let Some(pos) = pick_spaced_valid_pos(queue, protect, &state.file_path, eff_last, rng)
        else {
            break;
        };
        queue.insert(pos, state.file_path.clone());
    }
}

fn rebalance_neutral_copies(
    queue: &mut Vec<String>,
    known_files: &HashSet<String>,
    file_path: &str,
    last: Option<&str>,
    rng: &mut StdRng,
) {
    let protect = LIVE_HEAD_PROTECT.min(queue.len());
    if queue.len() <= protect {
        return;
    }
    let tail_len = queue.len() - protect;
    let pool_size = known_files.len().max(1);
    let in_head = queue[..protect].iter().any(|f| f == file_path);
    let mut target_tail = ((tail_len as f64) / (pool_size as f64)).round() as usize;
    if !in_head {
        target_tail = target_tail.max(1);
    }
    let pos_in_tail: Vec<usize> = queue[protect..]
        .iter()
        .enumerate()
        .filter_map(|(i, f)| (f == file_path).then_some(i))
        .collect();
    if pos_in_tail.is_empty() && target_tail >= 1 {
        let eff_last = if protect == 0 { last } else { None };
        if let Some(pos) = pick_spaced_valid_pos(queue, protect, file_path, eff_last, rng) {
            queue.insert(pos, file_path.to_string());
        }
        return;
    }
    if pos_in_tail.len() <= target_tail {
        return;
    }
    let keep_set: HashSet<usize> = (0..target_tail)
        .map(|k| pos_in_tail[(k * pos_in_tail.len()) / target_tail])
        .collect();
    let mut tail = queue.split_off(protect);
    let mut idx = 0usize;
    tail.retain(|val| {
        let keep = val != file_path || keep_set.contains(&idx);
        idx += 1;
        keep
    });
    let boundary = queue.last().map(String::as_str).or(last);
    if tail.len() == 1 && boundary == Some(tail[0].as_str()) {
        if boundary != Some(file_path) {
            tail.insert(0, file_path.to_string());
        } else if in_head {
            tail.clear();
        }
    } else if tail.len() > 1 {
        repair_no_adjacent(&mut tail, boundary, rng);
    }
    queue.extend(tail);
}

pub fn mutate_queue_for_vote(
    queue: &mut Vec<String>,
    disliked_deck: &mut Vec<String>,
    known_files: &HashSet<String>,
    state: &TrackVoteState,
    last: Option<&str>,
    now: DateTime<Utc>,
    rng: &mut StdRng,
) {
    if !known_files.contains(&state.file_path) || queue.is_empty() {
        return;
    }
    if state.vote == -1 {
        let before = queue.len();
        queue.retain(|f| f != &state.file_path);
        if queue.len() != before && queue.len() > 1 {
            repair_no_adjacent(queue, last, rng);
        }
        return;
    }
    disliked_deck.retain(|f| f != &state.file_path);
    if state.vote == 1 {
        insert_boosted_copies(queue, known_files, state, last, now, rng);
        return;
    }
    rebalance_neutral_copies(queue, known_files, &state.file_path, last, rng);
}

pub fn repair_queue_after_bulk_strip(
    queue: &mut Vec<String>,
    last_track: Option<&str>,
    rng: &mut StdRng,
) {
    if queue.len() > 1 {
        repair_no_adjacent(queue, last_track, rng);
    }
}

#[cfg(test)]
mod tests {
    use super::*;
    use chrono::{Duration, TimeZone};
    use rand::SeedableRng;

    fn base_time() -> DateTime<Utc> {
        Utc.with_ymd_and_hms(2026, 12, 1, 12, 0, 0).unwrap()
    }

    #[test]
    fn hotness_decays_weekly_towards_permanent_floor_and_caps_at_four() {
        let t0 = base_time();
        let s1 = apply_vote_transition(None, "a.mp3", 1, t0);
        assert_eq!(s1.vote, 1);
        assert_eq!(s1.like_count, 1);
        assert!((s1.hotness - 1.0).abs() < 1e-9);
        assert!((s1.effective_weight - 2.0).abs() < 1e-9);

        let h7 = compute_effective_hotness(
            s1.vote,
            s1.hotness,
            s1.hotness_updated_at.as_deref(),
            t0 + Duration::days(7),
        );
        assert!((h7 - 0.5).abs() < 1e-9);
        let w7 = compute_effective_weight(1, s1.like_count, h7);
        assert!((w7 - 1.625).abs() < 1e-9);

        let h14 = compute_effective_hotness(
            s1.vote,
            s1.hotness,
            s1.hotness_updated_at.as_deref(),
            t0 + Duration::days(14),
        );
        assert!((h14 - 0.25).abs() < 1e-9);

        let h_old = compute_effective_hotness(
            s1.vote,
            s1.hotness,
            s1.hotness_updated_at.as_deref(),
            t0 + Duration::days(70),
        );
        let w_old = compute_effective_weight(1, s1.like_count, h_old);
        assert!((1.25..1.26).contains(&w_old));

        let mut stacked = s1.clone();
        for _ in 0..10 {
            stacked = apply_vote_transition(Some(&stacked), "a.mp3", 1, t0);
        }
        assert_eq!(stacked.like_count, 11);
        assert!((stacked.hotness - 4.0).abs() < 1e-9);
        assert!((stacked.effective_weight - 4.25).abs() < 1e-9);

        let disliked = apply_vote_transition(Some(&stacked), "a.mp3", -1, t0 + Duration::days(1));
        assert_eq!(disliked.vote, -1);
        assert_eq!(disliked.like_count, 0);
        assert_eq!(disliked.hotness, 0.0);
        assert_eq!(disliked.effective_weight, 0.0);
        assert_eq!(
            compute_effective_hotness(-1, 4.0, Some(&t0.to_rfc3339()), t0),
            0.0
        );

        let re_liked = apply_vote_transition(Some(&disliked), "a.mp3", 1, t0 + Duration::days(2));
        assert_eq!(re_liked.vote, 1);
        assert_eq!(re_liked.like_count, 1);
        assert!((re_liked.hotness - 1.0).abs() < 1e-9);
    }

    #[test]
    fn weighted_cycle_respects_ratios_spacing_and_disliked_exhaustion() {
        let now = base_time();
        let files: Vec<String> = (0..10).map(|i| format!("t{i}.mp3")).collect();
        let like1 = apply_vote_transition(None, "t0.mp3", 1, now);
        let mut like3 = apply_vote_transition(None, "t1.mp3", 1, now);
        like3 = apply_vote_transition(Some(&like3), "t1.mp3", 1, now);
        like3 = apply_vote_transition(Some(&like3), "t1.mp3", 1, now);
        let disliked = apply_vote_transition(None, "t9.mp3", -1, now);
        let votes = HashMap::from([
            ("t0.mp3".into(), like1),
            ("t1.mp3".into(), like3),
            ("t9.mp3".into(), disliked),
        ]);

        let mut rng = StdRng::seed_from_u64(42);
        let mut disliked_deck = Vec::new();
        let mut counts: HashMap<String, usize> = HashMap::new();
        let mut prev: Option<String> = None;
        for _ in 0..500 {
            let cyc = build_weighted_cycle(
                &files,
                &votes,
                now,
                prev.as_deref(),
                &mut disliked_deck,
                &mut rng,
            );
            // Disliked appears strictly once at the end of primary cycle
            assert_eq!(cyc.last().map(String::as_str), Some("t9.mp3"));
            assert_eq!(cyc.iter().filter(|f| *f == "t9.mp3").count(), 1);
            for track in &cyc {
                assert_ne!(prev.as_deref(), Some(track.as_str()));
                *counts.entry(track.clone()).or_insert(0) += 1;
                prev = Some(track.clone());
            }
        }

        let neutral_avg = (2..=8)
            .map(|i| *counts.get(&format!("t{i}.mp3")).unwrap_or(&0) as f64)
            .sum::<f64>()
            / 7.0;
        let ratio_1 = counts["t0.mp3"] as f64 / neutral_avg;
        let ratio_3 = counts["t1.mp3"] as f64 / neutral_avg;
        assert!(ratio_1 > 1.75 && ratio_1 < 2.25, "ratio_1={ratio_1}");
        assert!(ratio_3 > 3.15 && ratio_3 < 3.85, "ratio_3={ratio_3}");
        assert_eq!(counts["t9.mp3"], 500);
    }

    #[test]
    fn small_pools_extreme_hotness_and_all_disliked_never_repeat_consecutively() {
        let now = base_time();
        let mut max_hot = apply_vote_transition(None, "a.mp3", 1, now);
        for _ in 0..8 {
            max_hot = apply_vote_transition(Some(&max_hot), "a.mp3", 1, now);
        }
        let votes = HashMap::from([("a.mp3".into(), max_hot)]);
        let mut rng = StdRng::seed_from_u64(1337);
        for size in [2usize, 3, 4] {
            let files: Vec<String> = (0..size)
                .map(|i| {
                    if i == 0 {
                        "a.mp3".into()
                    } else {
                        format!("f{i}.mp3")
                    }
                })
                .collect();
            let mut disliked_deck = Vec::new();
            let mut prev: Option<String> = None;
            for _ in 0..50 {
                let cyc = build_weighted_cycle(
                    &files,
                    &votes,
                    now,
                    prev.as_deref(),
                    &mut disliked_deck,
                    &mut rng,
                );
                for track in cyc {
                    assert_ne!(prev.as_deref(), Some(track.as_str()));
                    prev = Some(track);
                }
            }
        }

        // All disliked fallback
        let dis_votes = HashMap::from([
            (
                "d1.mp3".into(),
                apply_vote_transition(None, "d1.mp3", -1, now),
            ),
            (
                "d2.mp3".into(),
                apply_vote_transition(None, "d2.mp3", -1, now),
            ),
            (
                "d3.mp3".into(),
                apply_vote_transition(None, "d3.mp3", -1, now),
            ),
        ]);
        let dis_files = vec!["d1.mp3".into(), "d2.mp3".into(), "d3.mp3".into()];
        let mut d_deck = Vec::new();
        let mut prev: Option<String> = None;
        for _ in 0..20 {
            let cyc = build_weighted_cycle(
                &dis_files,
                &dis_votes,
                now,
                prev.as_deref(),
                &mut d_deck,
                &mut rng,
            );
            assert_eq!(cyc.len(), 3);
            for track in cyc {
                assert_ne!(prev.as_deref(), Some(track.as_str()));
                prev = Some(track);
            }
        }

        // 1 primary + 2 disliked alternates cleanly
        let mix_votes = HashMap::from([
            (
                "d1.mp3".into(),
                apply_vote_transition(None, "d1.mp3", -1, now),
            ),
            (
                "d2.mp3".into(),
                apply_vote_transition(None, "d2.mp3", -1, now),
            ),
        ]);
        let mix_files = vec!["p.mp3".into(), "d1.mp3".into(), "d2.mp3".into()];
        let mut mix_deck = Vec::new();
        let mut prev_m: Option<String> = None;
        for _ in 0..10 {
            let cyc = build_weighted_cycle(
                &mix_files,
                &mix_votes,
                now,
                prev_m.as_deref(),
                &mut mix_deck,
                &mut rng,
            );
            assert_eq!(cyc.len(), 2);
            for track in cyc {
                assert_ne!(prev_m.as_deref(), Some(track.as_str()));
                prev_m = Some(track);
            }
        }
    }

    #[test]
    fn equal_spacing_distributes_hot_copies_across_cycle() {
        let now = base_time();
        let files: Vec<String> = (0..20).map(|i| format!("s{i}.mp3")).collect();
        let mut hot = apply_vote_transition(None, "s0.mp3", 1, now);
        for _ in 0..3 {
            hot = apply_vote_transition(Some(&hot), "s0.mp3", 1, now);
        }
        let votes = HashMap::from([("s0.mp3".into(), hot)]);
        let mut rng = StdRng::seed_from_u64(99);
        let mut deck = Vec::new();
        let mut min_gaps = Vec::new();
        let mut mean_gaps = Vec::new();
        for _ in 0..100 {
            let cyc = build_weighted_cycle(&files, &votes, now, None, &mut deck, &mut rng);
            let positions: Vec<usize> = cyc
                .iter()
                .enumerate()
                .filter(|(_, f)| *f == "s0.mp3")
                .map(|(idx, _)| idx)
                .collect();
            if positions.len() >= 3 {
                let gaps: Vec<usize> = positions.windows(2).map(|w| w[1] - w[0]).collect();
                let min_gap = *gaps.iter().min().unwrap();
                let mean_gap = gaps.iter().sum::<usize>() as f64 / gaps.len() as f64;
                min_gaps.push(min_gap as f64);
                mean_gaps.push(mean_gap);
                assert!(min_gap >= 2, "copies too clustered: {positions:?}");
            }
        }
        let avg_min_gap = min_gaps.iter().sum::<f64>() / min_gaps.len() as f64;
        let avg_mean_gap = mean_gaps.iter().sum::<f64>() / mean_gaps.len() as f64;
        assert!(avg_min_gap > 3.2, "avg_min_gap={avg_min_gap}");
        assert!(avg_mean_gap > 4.5, "avg_mean_gap={avg_mean_gap}");
    }

    #[test]
    fn live_queue_mutation_strips_dislikes_and_injects_likes_after_head_protect() {
        let now = base_time();
        let known: HashSet<String> = (0..10).map(|i| format!("s{i}.mp3")).collect();
        let mut queue: Vec<String> = (0..10).map(|i| format!("s{i}.mp3")).collect();
        queue.extend((0..10).map(|i| format!("s{i}.mp3")));
        let top3_before = queue[..3].to_vec();
        let mut deck = Vec::new();
        let mut rng = StdRng::seed_from_u64(5);

        let liked = apply_vote_transition(None, "s8.mp3", 1, now);
        let mut hot = liked.clone();
        hot = apply_vote_transition(Some(&hot), "s8.mp3", 1, now);
        hot = apply_vote_transition(Some(&hot), "s8.mp3", 1, now);
        mutate_queue_for_vote(&mut queue, &mut deck, &known, &hot, None, now, &mut rng);
        assert_eq!(&queue[..3], &top3_before[..]);
        let count_s8 = queue.iter().filter(|f| *f == "s8.mp3").count();
        assert!(count_s8 >= 4, "count_s8={count_s8}");

        let mut q30: Vec<String> = (0..3)
            .flat_map(|_| (0..10).map(|i| format!("s{i}.mp3")))
            .collect();
        let top3_30 = q30[..3].to_vec();
        mutate_queue_for_vote(&mut q30, &mut deck, &known, &liked, None, now, &mut rng);
        assert_eq!(&q30[..3], &top3_30[..]);
        let count_s8_30 = q30.iter().filter(|f| *f == "s8.mp3").count();
        assert!(count_s8_30 > 3, "count_s8_30={count_s8_30}");
        for pair in q30.windows(2) {
            assert_ne!(pair[0], pair[1]);
        }

        // Dislike removes all remaining occurrences and keeps non-adjacent
        let dis = apply_vote_transition(Some(&hot), "s8.mp3", -1, now);
        let mut dis_q = vec![
            "s1.mp3".into(),
            "s8.mp3".into(),
            "s1.mp3".into(),
            "s2.mp3".into(),
        ];
        mutate_queue_for_vote(
            &mut dis_q,
            &mut deck,
            &known,
            &dis,
            Some("s0.mp3"),
            now,
            &mut rng,
        );
        assert!(!dis_q.contains(&"s8.mp3".to_string()));
        for pair in dis_q.windows(2) {
            assert_ne!(pair[0], pair[1]);
        }
    }

    #[test]
    fn large_library_weighted_cycle_and_live_vote_are_fast() {
        let now = base_time();
        let files: Vec<String> = (0..10_000).map(|i| format!("track_{i:05}.mp3")).collect();
        let known: HashSet<String> = files.iter().cloned().collect();
        let mut votes = HashMap::new();
        for (i, f) in files.iter().enumerate().take(25) {
            let mut st = apply_vote_transition(None, f, 1, now);
            for _ in 0..(i % 4) {
                st = apply_vote_transition(Some(&st), f, 1, now);
            }
            votes.insert(f.clone(), st);
        }
        for f in files.iter().take(35).skip(25) {
            votes.insert(f.clone(), apply_vote_transition(None, f, -1, now));
        }
        let mut rng = StdRng::seed_from_u64(123);
        let mut deck = Vec::new();
        let started = std::time::Instant::now();
        let mut cyc = build_weighted_cycle(
            &files,
            &votes,
            now,
            Some("track_09999.mp3"),
            &mut deck,
            &mut rng,
        );
        let new_like = apply_vote_transition(None, &files[100], 1, now);
        mutate_queue_for_vote(&mut cyc, &mut deck, &known, &new_like, None, now, &mut rng);
        let clear_like = apply_vote_transition(Some(&votes[&files[0]]), &files[0], 0, now);
        mutate_queue_for_vote(
            &mut cyc,
            &mut deck,
            &known,
            &clear_like,
            None,
            now,
            &mut rng,
        );
        let dis = apply_vote_transition(None, &files[50], -1, now);
        mutate_queue_for_vote(&mut cyc, &mut deck, &known, &dis, None, now, &mut rng);
        let elapsed_ms = started.elapsed().as_millis();
        assert!(elapsed_ms < 1500, "10k shuffle took {elapsed_ms} ms");
        for pair in cyc.windows(2) {
            assert_ne!(pair[0], pair[1]);
        }
    }

    #[test]
    fn clearing_like_removes_surplus_copies_preserving_head_and_spacing() {
        let now = base_time();
        let known: HashSet<String> = (0..10).map(|i| format!("s{i}.mp3")).collect();
        let mut queue: Vec<String> = (0..10).map(|i| format!("s{i}.mp3")).collect();
        queue.extend((0..10).map(|i| format!("s{i}.mp3")));
        let top3_before = queue[..3].to_vec();
        let mut deck = Vec::new();
        let mut rng = StdRng::seed_from_u64(77);

        let mut hot = apply_vote_transition(None, "s8.mp3", 1, now);
        for _ in 0..3 {
            hot = apply_vote_transition(Some(&hot), "s8.mp3", 1, now);
        }
        mutate_queue_for_vote(&mut queue, &mut deck, &known, &hot, None, now, &mut rng);
        assert!(queue.iter().filter(|f| *f == "s8.mp3").count() >= 4);

        let cleared = apply_vote_transition(Some(&hot), "s8.mp3", 0, now);
        mutate_queue_for_vote(&mut queue, &mut deck, &known, &cleared, None, now, &mut rng);
        assert_eq!(&queue[..3], &top3_before[..]);
        let count_after = queue.iter().filter(|f| *f == "s8.mp3").count();
        assert_eq!(
            count_after, 2,
            "expected neutral trim to 2, got {count_after}"
        );
        for pair in queue.windows(2) {
            assert_ne!(pair[0], pair[1]);
        }
    }

    #[test]
    fn clearing_like_on_short_tail_preserves_non_adjacency() {
        let now = base_time();
        let mut known: HashSet<String> = (0..8).map(|i| format!("o{i}.mp3")).collect();
        known.insert("x.mp3".to_string());
        known.insert("fp.mp3".to_string());
        let mut queue = vec![
            "x.mp3".to_string(),
            "fp.mp3".to_string(),
            "x.mp3".to_string(),
            "fp.mp3".to_string(),
            "x.mp3".to_string(),
        ];
        let mut deck = Vec::new();
        let mut rng = StdRng::seed_from_u64(99);
        let cleared = apply_vote_transition(None, "fp.mp3", 0, now);
        mutate_queue_for_vote(&mut queue, &mut deck, &known, &cleared, None, now, &mut rng);
        for pair in queue.windows(2) {
            assert_ne!(pair[0], pair[1], "adjacent repeat in {queue:?}");
        }
    }

    #[test]
    fn apply_vote_level_maps_exact_weights_and_unrated_flag() {
        let now = base_time();
        assert!(is_vote_unrated(None));
        let neutral = apply_vote_level("n.mp3", 0, now);
        assert!(is_vote_unrated(Some(&neutral)));
        assert!((neutral.effective_weight - 1.0).abs() < 1e-9);

        let dis = apply_vote_level("d.mp3", -1, now);
        assert!(!is_vote_unrated(Some(&dis)));
        assert_eq!(dis.vote, -1);
        assert_eq!(dis.effective_weight, 0.0);

        for (lvl, expected_w) in [(1, 2.0), (2, 2.75), (3, 3.5), (4, 4.25)] {
            let st = apply_vote_level("l.mp3", lvl, now);
            assert!(!is_vote_unrated(Some(&st)));
            assert_eq!(st.vote, 1);
            assert_eq!(st.like_count, lvl);
            assert!((st.hotness - f64::from(lvl)).abs() < 1e-9);
            assert!((st.effective_weight - expected_w).abs() < 1e-9);
        }
    }
}
