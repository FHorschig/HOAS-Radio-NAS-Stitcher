use std::collections::{HashMap, HashSet, VecDeque};
use std::sync::Mutex;

use rand::rngs::StdRng;
use rand::seq::SliceRandom;
use rand::{Rng, SeedableRng};

use crate::models::{SelectionMode, SlotCandidate, SlotMatch};

const MAX_SLOT_CHOICES: usize = 256;

type DeckKey = (String, String);
type SlotChoiceKey = (String, String, String);

struct QueueState {
    rng: StdRng,
    queues: HashMap<DeckKey, Vec<String>>,
    known_files: HashMap<DeckKey, HashSet<String>>,
    last_track: HashMap<DeckKey, String>,
    slot_choices: HashMap<SlotChoiceKey, Vec<String>>,
    slot_choice_order: VecDeque<SlotChoiceKey>,
}

impl QueueState {
    fn new(seed: Option<u64>) -> Self {
        let rng = match seed {
            Some(s) => StdRng::seed_from_u64(s),
            None => StdRng::from_entropy(),
        };
        Self {
            rng,
            queues: HashMap::new(),
            known_files: HashMap::new(),
            last_track: HashMap::new(),
            slot_choices: HashMap::new(),
            slot_choice_order: VecDeque::new(),
        }
    }

    fn order_bag(&mut self, files: &[String], last: Option<&str>) -> Vec<String> {
        let mut shuffled = files.to_vec();
        shuffled.shuffle(&mut self.rng);
        if shuffled.len() > 1 {
            if let Some(prev) = last {
                if shuffled[0] == prev {
                    let first = shuffled.remove(0);
                    shuffled.push(first);
                }
            }
        }
        shuffled
    }

    fn ensure_length(&mut self, key: &DeckKey, files: &[String], count: usize) -> Vec<String> {
        let valid: HashSet<&str> = files.iter().map(|s| s.as_str()).collect();
        let mut queue: Vec<String> = self
            .queues
            .remove(key)
            .unwrap_or_default()
            .into_iter()
            .filter(|f| valid.contains(f.as_str()))
            .collect();

        if let Some(prev_known) = self.known_files.get(key) {
            if !queue.is_empty() {
                let mut added: Vec<String> = files
                    .iter()
                    .filter(|f| !prev_known.contains(f.as_str()))
                    .cloned()
                    .collect();
                if !added.is_empty() {
                    added.shuffle(&mut self.rng);
                    for path in added {
                        let pos = self.rng.gen_range(0..=queue.len());
                        queue.insert(pos, path);
                    }
                }
            }
        }
        self.known_files
            .insert(key.clone(), files.iter().cloned().collect());

        while queue.len() < count {
            let last_owned = queue
                .last()
                .cloned()
                .or_else(|| self.last_track.get(key).cloned());
            let bag = self.order_bag(files, last_owned.as_deref());
            queue.extend(bag);
        }
        self.queues.insert(key.clone(), queue.clone());
        queue
    }

    fn find_matching_index(queue: &[String], file_path: &str, preferred: usize) -> Option<usize> {
        if preferred < queue.len() && queue[preferred] == file_path {
            return Some(preferred);
        }
        queue
            .iter()
            .enumerate()
            .filter(|(_, val)| val.as_str() == file_path)
            .min_by_key(|(idx, _)| idx.abs_diff(preferred))
            .map(|(idx, _)| idx)
    }

    fn slot_order(&mut self, program_id: &str, m: &SlotMatch) -> Vec<String> {
        let key = (
            program_id.to_string(),
            m.slot.id.clone(),
            m.window_start.clone(),
        );
        let src_set: HashSet<&str> = m.slot.source_ids.iter().map(|s| s.as_str()).collect();
        if let Some(cached) = self.slot_choices.get(&key) {
            let cached_set: HashSet<&str> = cached.iter().map(|s| s.as_str()).collect();
            if cached_set == src_set {
                return cached.clone();
            }
        }
        let mut order = m.slot.source_ids.clone();
        order.shuffle(&mut self.rng);
        if self.slot_choices.len() >= MAX_SLOT_CHOICES {
            if let Some(oldest) = self.slot_choice_order.pop_front() {
                self.slot_choices.remove(&oldest);
            }
        }
        self.slot_choice_order.push_back(key.clone());
        self.slot_choices.insert(key, order.clone());
        order
    }
}

#[derive(uniffi::Object)]
pub struct TrackQueueManager {
    state: Mutex<QueueState>,
}

#[uniffi::export]
impl TrackQueueManager {
    #[uniffi::constructor]
    pub fn new(seed: Option<u64>) -> Self {
        Self {
            state: Mutex::new(QueueState::new(seed)),
        }
    }

    pub fn peek(
        &self,
        program_id: String,
        source_id: String,
        files: Vec<String>,
        count: u32,
    ) -> Vec<String> {
        if files.is_empty() || count == 0 {
            return Vec::new();
        }
        let mut guard = self.state.lock().unwrap();
        let key = (program_id, source_id);
        let queue = guard.ensure_length(&key, &files, count as usize);
        queue.into_iter().take(count as usize).collect()
    }

    pub fn pick_next(
        &self,
        program_id: String,
        source_id: String,
        files: Vec<String>,
    ) -> Option<String> {
        if files.is_empty() {
            return None;
        }
        let mut guard = self.state.lock().unwrap();
        let key = (program_id, source_id);
        let mut queue = guard.ensure_length(&key, &files, 1);
        let chosen = queue.remove(0);
        guard.queues.insert(key.clone(), queue);
        guard.last_track.insert(key, chosen.clone());
        Some(chosen)
    }

    pub fn move_item(
        &self,
        program_id: String,
        source_id: String,
        files: Vec<String>,
        file_path: String,
        from_index: u32,
        to_index: u32,
    ) -> bool {
        if files.is_empty() {
            return false;
        }
        let mut guard = self.state.lock().unwrap();
        let key = (program_id, source_id);
        let need = from_index.max(to_index) as usize + 2;
        let mut queue = guard.ensure_length(&key, &files, need);
        let Some(actual) = QueueState::find_matching_index(&queue, &file_path, from_index as usize)
        else {
            return false;
        };
        let item = queue.remove(actual);
        let target = (to_index as usize).min(queue.len());
        queue.insert(target, item);
        guard.queues.insert(key, queue);
        true
    }

    pub fn remove_item(
        &self,
        program_id: String,
        source_id: String,
        files: Vec<String>,
        file_path: String,
        deck_index: u32,
    ) -> bool {
        if files.is_empty() {
            return false;
        }
        let mut guard = self.state.lock().unwrap();
        let key = (program_id, source_id);
        let mut queue = guard.ensure_length(&key, &files, deck_index as usize + 1);
        let Some(actual) = QueueState::find_matching_index(&queue, &file_path, deck_index as usize)
        else {
            return false;
        };
        queue.remove(actual);
        guard.queues.insert(key, queue);
        true
    }

    pub fn reshuffle(
        &self,
        program_id: String,
        source_id: Option<String>,
        keep_slot_id: Option<String>,
        keep_slot_start: Option<String>,
    ) {
        let mut guard = self.state.lock().unwrap();
        let state = &mut *guard;
        state.queues.retain(|k, _| {
            !(k.0 == program_id && (source_id.is_none() || source_id.as_deref() == Some(&k.1)))
        });
        state.known_files.retain(|k, _| {
            !(k.0 == program_id && (source_id.is_none() || source_id.as_deref() == Some(&k.1)))
        });
        if source_id.is_none() {
            let keep_key = keep_slot_id
                .zip(keep_slot_start)
                .map(|(sid, ws)| (program_id.clone(), sid, ws));
            state
                .slot_choices
                .retain(|k, _| !(k.0 == program_id && keep_key.as_ref() != Some(k)));
            let choices = &state.slot_choices;
            state.slot_choice_order.retain(|k| choices.contains_key(k));
        }
    }

    pub fn choose_slot_candidate(
        &self,
        program_id: String,
        slot_match: SlotMatch,
        candidates: Vec<SlotCandidate>,
    ) -> Option<SlotCandidate> {
        let playable: Vec<SlotCandidate> = candidates.into_iter().filter(|c| c.playable).collect();
        if playable.is_empty() {
            return None;
        }
        if slot_match.slot.selection_mode == SelectionMode::Queue {
            return playable.into_iter().next();
        }
        let mut guard = self.state.lock().unwrap();
        let order = guard.slot_order(&program_id, &slot_match);
        for sid in order {
            if let Some(found) = playable.iter().find(|c| c.source.id == sid) {
                return Some(found.clone());
            }
        }
        playable.into_iter().next()
    }

    pub fn clear_slot_choices(
        &self,
        program_id: String,
        keep_slot_id: Option<String>,
        keep_slot_start: Option<String>,
    ) {
        let mut guard = self.state.lock().unwrap();
        let state = &mut *guard;
        let keep_key = keep_slot_id
            .zip(keep_slot_start)
            .map(|(sid, ws)| (program_id.clone(), sid, ws));
        state
            .slot_choices
            .retain(|k, _| !(k.0 == program_id && keep_key.as_ref() != Some(k)));
        let choices = &state.slot_choices;
        state.slot_choice_order.retain(|k| choices.contains_key(k));
    }

    pub fn clear_all_slot_choices(&self) {
        let mut guard = self.state.lock().unwrap();
        guard.slot_choices.clear();
        guard.slot_choice_order.clear();
    }
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn peek_and_pick_are_consistent_without_boundary_repeats() {
        let mgr = TrackQueueManager::new(Some(42));
        let files: Vec<String> = vec!["a.mp3".into(), "b.mp3".into(), "c.mp3".into()];
        let preview = mgr.peek("p1".into(), "s1".into(), files.clone(), 30);
        assert_eq!(preview.len(), 30);
        for pair in preview.windows(2) {
            assert_ne!(pair[0], pair[1]);
        }
        let popped: Vec<String> = (0..30)
            .filter_map(|_| mgr.pick_next("p1".into(), "s1".into(), files.clone()))
            .collect();
        assert_eq!(popped, preview);
    }

    #[test]
    fn move_remove_and_reshuffle_work() {
        let mgr = TrackQueueManager::new(Some(7));
        let files: Vec<String> = vec!["t1.mp3".into(), "t2.mp3".into(), "t3.mp3".into()];
        let init = mgr.peek("p1".into(), "s1".into(), files.clone(), 5);
        assert!(mgr.move_item(
            "p1".into(),
            "s1".into(),
            files.clone(),
            init[2].clone(),
            2,
            0
        ));
        assert_eq!(
            mgr.peek("p1".into(), "s1".into(), files.clone(), 1)[0],
            init[2]
        );
        assert!(mgr.remove_item("p1".into(), "s1".into(), files.clone(), init[2].clone(), 0));
        let last = mgr
            .pick_next("p1".into(), "s1".into(), files.clone())
            .unwrap();
        mgr.reshuffle("p1".into(), Some("s1".into()), None, None);
        assert_ne!(mgr.peek("p1".into(), "s1".into(), files, 1)[0], last);
    }

    #[test]
    fn newly_added_files_enter_active_queue_immediately() {
        let mgr = TrackQueueManager::new(Some(99));
        let initial: Vec<String> = (1..=10).map(|i| format!("old_{i}.mp3")).collect();
        let before = mgr.peek("p1".into(), "s1".into(), initial.clone(), 10);
        assert_eq!(before.len(), 10);
        assert!(!before.contains(&"brand_new.mp3".to_string()));

        let mut expanded = initial;
        expanded.push("brand_new.mp3".into());
        let after = mgr.peek("p1".into(), "s1".into(), expanded, 11);
        assert!(after.contains(&"brand_new.mp3".to_string()));
    }
}
