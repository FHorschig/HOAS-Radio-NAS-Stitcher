use std::collections::{HashMap, HashSet};
use std::sync::{Arc, Mutex};

use uuid::Uuid;

use crate::content_rules::{
    effective_episodes_for_source, effective_files_for_source, effective_source_error,
    filter_content_episodes_at, history_source_id, is_radio_content_playable_at,
    next_radio_window_start_at, radio_window_of,
};
use crate::db::RadioDb;
use crate::engine_resolve::{
    build_item_for_candidate, build_manual_item, file_stem, resolve_default_or_fallback,
    resolve_slot_fallback, resolve_standalone_source, ResolveEnv,
};
use crate::error::CoreError;
use crate::models::{
    ActiveSnapshot, BulkRatingResult, CachedPodcastEpisode, ConsumedSlotSource, EpisodeInfo,
    FadeSettings, FileMetadataRow, ManualQueueEntry, ManualQueueInput, MusicPlayStats,
    NextPlayDecision, PodcastCacheKey, ProgramCreateInput, ProgramDetail, ProgramHistory,
    ProgramUpdateInput, ProgramsList, ProjectionData, ProjectionResult, SelectionMode,
    SlotCandidate, SlotInstanceKey, SlotMatch, Source, SourceInput, SourceType, TrackVoteState,
    MAX_MANUAL_QUEUE,
};
use crate::projector::project_upcoming_inner;
use crate::projector_time::{count_future_skipped_set, remove_future_skipped_set};
use crate::scheduler::{active_slot_matches_at, parse_dt};
use crate::selector::TrackQueueManager;

const DEFAULT_OVERRUN_CAP_SEC: f64 = 3600.0;

#[derive(Default)]
struct RuntimeState {
    skipped_slots: HashMap<String, HashSet<(String, String)>>,
    consumed_slot_sources: HashMap<String, HashMap<(String, String), HashSet<String>>>,
    failed_sources: HashSet<String>,
    manual_queue: HashMap<String, Vec<ManualQueueEntry>>,
}

fn source_map(db: &RadioDb) -> Result<HashMap<String, Source>, CoreError> {
    Ok(db
        .list_sources()?
        .into_iter()
        .map(|s| (s.id.clone(), s))
        .collect())
}

#[derive(uniffi::Object)]
pub struct RadioCore {
    db: Arc<RadioDb>,
    picker: Arc<TrackQueueManager>,
    runtime: Mutex<RuntimeState>,
}

#[uniffi::export]
impl RadioCore {
    #[uniffi::constructor]
    pub fn open(db_path: String, seed: Option<u64>) -> Result<Self, CoreError> {
        let db = Arc::new(RadioDb::open_internal(&db_path)?);
        let picker = Arc::new(TrackQueueManager::new(seed));
        picker.set_votes(db.list_votes(None)?);
        Ok(Self {
            db,
            picker,
            runtime: Mutex::new(RuntimeState::default()),
        })
    }

    pub fn db(&self) -> Arc<RadioDb> {
        Arc::clone(&self.db)
    }

    pub fn picker(&self) -> Arc<TrackQueueManager> {
        Arc::clone(&self.picker)
    }

    pub fn get_language(&self) -> Result<String, CoreError> {
        self.db.get_language()
    }

    pub fn set_language(&self, language: String) -> Result<String, CoreError> {
        self.db.set_language(language)
    }

    pub fn get_fade_settings(&self) -> Result<FadeSettings, CoreError> {
        self.db.get_fade_settings()
    }

    pub fn set_fade_settings(&self, settings: FadeSettings) -> Result<FadeSettings, CoreError> {
        self.db.set_fade_settings(settings)
    }

    pub fn get_auto_delete_played_episodes(&self) -> Result<bool, CoreError> {
        self.db.get_auto_delete_played_episodes()
    }

    pub fn set_auto_delete_played_episodes(&self, enabled: bool) -> Result<bool, CoreError> {
        self.db.set_auto_delete_played_episodes(enabled)
    }

    pub fn list_sources(&self) -> Result<Vec<Source>, CoreError> {
        self.db.list_sources()
    }

    pub fn list_root_sources(&self) -> Result<Vec<Source>, CoreError> {
        self.db.list_root_sources()
    }

    pub fn list_contents(
        &self,
        parent_source_id: Option<String>,
    ) -> Result<Vec<Source>, CoreError> {
        self.db.list_contents(parent_source_id)
    }

    pub fn get_source(&self, source_id: String) -> Result<Option<Source>, CoreError> {
        self.db.get_source(source_id)
    }

    pub fn create_source(&self, input: SourceInput) -> Result<Source, CoreError> {
        self.db.create_source(input)
    }

    pub fn update_source(
        &self,
        source_id: String,
        input: SourceInput,
    ) -> Result<Source, CoreError> {
        self.db.update_source(source_id, input)
    }

    pub fn delete_source(&self, source_id: String) -> Result<(), CoreError> {
        self.db.delete_source(source_id)
    }

    pub fn list_programs(&self) -> Result<ProgramsList, CoreError> {
        self.db.list_programs()
    }

    pub fn get_program(&self, program_id: String) -> Result<ProgramDetail, CoreError> {
        self.db.get_program(program_id)
    }

    pub fn get_active_program(&self) -> Result<ProgramDetail, CoreError> {
        self.db.get_active_program()
    }

    pub fn set_active_program_id(&self, program_id: String) -> Result<ProgramDetail, CoreError> {
        let prog = self.db.set_active_program_id(program_id)?;
        self.on_program_changed();
        Ok(prog)
    }

    pub fn create_program(&self, input: ProgramCreateInput) -> Result<ProgramDetail, CoreError> {
        self.db.create_program(input)
    }

    pub fn update_program(
        &self,
        program_id: String,
        input: ProgramUpdateInput,
    ) -> Result<ProgramDetail, CoreError> {
        let prog = self.db.update_program(program_id.clone(), input)?;
        self.picker
            .clear_slot_choices(program_id.clone(), None, None);
        self.runtime
            .lock()
            .unwrap()
            .consumed_slot_sources
            .remove(&program_id);
        Ok(prog)
    }

    pub fn delete_program(&self, program_id: String) -> Result<bool, CoreError> {
        let switched = self.db.delete_program(program_id.clone())?;
        self.picker
            .clear_slot_choices(program_id.clone(), None, None);
        {
            let mut rt = self.runtime.lock().unwrap();
            rt.manual_queue.remove(&program_id);
            rt.skipped_slots.remove(&program_id);
            rt.consumed_slot_sources.remove(&program_id);
        }
        if switched {
            self.on_program_changed();
        }
        Ok(switched)
    }

    pub fn export_config_json(&self, program_id: Option<String>) -> Result<String, CoreError> {
        crate::config_io::export_config_json(&self.db, program_id)
    }

    pub fn export_sources_json(&self) -> Result<String, CoreError> {
        crate::config_io::export_sources_json(&self.db)
    }

    pub fn import_config_json(
        &self,
        json_text: String,
    ) -> Result<crate::models::ImportSummary, CoreError> {
        let summary = crate::config_io::import_config_json(&self.db, &json_text)?;
        if summary.programs_updated > 0 || summary.programs_created > 0 {
            self.on_program_changed();
        }
        Ok(summary)
    }

    pub fn start_radio_history(
        &self,
        program_id: String,
        source_id: String,
    ) -> Result<i64, CoreError> {
        self.db.start_radio_history(program_id, source_id)
    }

    pub fn update_radio_history(&self, row_id: i64) -> Result<(), CoreError> {
        self.db.update_radio_history(row_id)
    }

    pub fn increment_music_play(
        &self,
        program_id: String,
        source_id: Option<String>,
        file_path: String,
    ) -> Result<(), CoreError> {
        self.db
            .increment_music_play(program_id, source_id, file_path)
    }

    pub fn record_podcast_played(
        &self,
        program_id: String,
        source_id: String,
        episode_guid: String,
        episode_title: Option<String>,
        episode_url: Option<String>,
        published_at: Option<String>,
    ) -> Result<(), CoreError> {
        self.db.record_podcast_played(
            program_id,
            source_id,
            episode_guid,
            episode_title,
            episode_url,
            published_at,
        )
    }

    pub fn get_played_guids(
        &self,
        program_id: String,
        source_id: String,
    ) -> Result<Vec<String>, CoreError> {
        self.db.get_played_guids(program_id, source_id)
    }

    pub fn get_all_played_guids(&self, source_id: String) -> Result<Vec<String>, CoreError> {
        self.db.get_all_played_guids(source_id)
    }

    pub fn upsert_podcast_progress(
        &self,
        program_id: String,
        source_id: String,
        episode_guid: String,
        position_sec: f64,
        duration_sec: Option<f64>,
    ) -> Result<(), CoreError> {
        self.db.upsert_podcast_progress(
            program_id,
            source_id,
            episode_guid,
            position_sec,
            duration_sec,
        )
    }

    pub fn get_podcast_progress(
        &self,
        program_id: String,
        source_id: String,
        episode_guid: String,
    ) -> Result<Option<f64>, CoreError> {
        self.db
            .get_podcast_progress(program_id, source_id, episode_guid)
    }

    pub fn clear_podcast_progress(
        &self,
        program_id: String,
        source_id: String,
        episode_guid: String,
    ) -> Result<(), CoreError> {
        self.db
            .clear_podcast_progress(program_id, source_id, episode_guid)
    }

    pub fn upsert_vote(
        &self,
        file_path: String,
        source_id: Option<String>,
        vote: i32,
    ) -> Result<TrackVoteState, CoreError> {
        let state = self.db.upsert_vote(file_path, source_id, vote)?;
        self.picker.apply_vote(state.clone(), None);
        Ok(state)
    }

    pub fn upsert_vote_at(
        &self,
        file_path: String,
        source_id: Option<String>,
        vote: i32,
        now_iso: String,
    ) -> Result<TrackVoteState, CoreError> {
        let state = self
            .db
            .upsert_vote_at(file_path, source_id, vote, now_iso.clone())?;
        self.picker.apply_vote(state.clone(), Some(now_iso));
        Ok(state)
    }

    pub fn get_vote(&self, file_path: String) -> Result<i32, CoreError> {
        self.db.get_vote(file_path)
    }

    pub fn get_vote_state(&self, file_path: String) -> Result<TrackVoteState, CoreError> {
        self.db.get_vote_state(file_path)
    }

    pub fn get_vote_state_at(
        &self,
        file_path: String,
        now_iso: String,
    ) -> Result<TrackVoteState, CoreError> {
        self.db.get_vote_state_at(file_path, now_iso)
    }

    pub fn list_votes(&self, now_iso: Option<String>) -> Result<Vec<TrackVoteState>, CoreError> {
        self.db.list_votes(now_iso)
    }

    pub fn set_vote_level(
        &self,
        file_path: String,
        source_id: Option<String>,
        level: i32,
    ) -> Result<TrackVoteState, CoreError> {
        let state = self.db.set_vote_level(file_path, source_id, level)?;
        self.picker.apply_vote(state.clone(), None);
        Ok(state)
    }

    pub fn set_vote_level_at(
        &self,
        file_path: String,
        source_id: Option<String>,
        level: i32,
        now_iso: String,
    ) -> Result<TrackVoteState, CoreError> {
        let state = self
            .db
            .set_vote_level_at(file_path, source_id, level, now_iso.clone())?;
        self.picker.apply_vote(state.clone(), Some(now_iso));
        Ok(state)
    }

    pub fn rate_unrated_files(
        &self,
        file_paths: Vec<String>,
        source_id: Option<String>,
        level: i32,
    ) -> Result<BulkRatingResult, CoreError> {
        let res = self.db.rate_unrated_files(file_paths, source_id, level)?;
        self.picker
            .apply_votes_bulk(res.updated_votes.clone(), None);
        Ok(res)
    }

    pub fn rate_unrated_files_at(
        &self,
        file_paths: Vec<String>,
        source_id: Option<String>,
        level: i32,
        now_iso: String,
    ) -> Result<BulkRatingResult, CoreError> {
        let res = self
            .db
            .rate_unrated_files_at(file_paths, source_id, level, now_iso.clone())?;
        self.picker
            .apply_votes_bulk(res.updated_votes.clone(), Some(now_iso));
        Ok(res)
    }

    pub fn rate_folder_files(
        &self,
        file_paths: Vec<String>,
        source_id: Option<String>,
        level: i32,
        overwrite_rated: bool,
    ) -> Result<BulkRatingResult, CoreError> {
        let res = self
            .db
            .rate_folder_files(file_paths, source_id, level, overwrite_rated)?;
        self.picker
            .apply_votes_bulk(res.updated_votes.clone(), None);
        Ok(res)
    }

    pub fn rate_folder_files_at(
        &self,
        file_paths: Vec<String>,
        source_id: Option<String>,
        level: i32,
        overwrite_rated: bool,
        now_iso: String,
    ) -> Result<BulkRatingResult, CoreError> {
        let res = self.db.rate_folder_files_at(
            file_paths,
            source_id,
            level,
            overwrite_rated,
            now_iso.clone(),
        )?;
        self.picker
            .apply_votes_bulk(res.updated_votes.clone(), Some(now_iso));
        Ok(res)
    }

    pub fn list_music_play_stats(&self) -> Result<Vec<MusicPlayStats>, CoreError> {
        self.db.list_music_play_stats()
    }

    pub fn get_music_play_stats(&self, file_path: String) -> Result<MusicPlayStats, CoreError> {
        self.db.get_music_play_stats(file_path)
    }

    pub fn get_program_history(&self, program_id: String) -> Result<ProgramHistory, CoreError> {
        self.db.get_program_history(program_id)
    }

    pub fn get_file_metadata_many(
        &self,
        file_paths: Vec<String>,
    ) -> Result<HashMap<String, FileMetadataRow>, CoreError> {
        self.db.get_file_metadata_many(file_paths)
    }

    pub fn upsert_file_metadata_many(&self, rows: Vec<FileMetadataRow>) -> Result<(), CoreError> {
        self.db.upsert_file_metadata_many(rows)
    }

    #[allow(clippy::too_many_arguments)]
    pub fn upsert_cached_podcast_episode(
        &self,
        source_id: String,
        episode_guid: String,
        file_name: String,
        episode_title: String,
        episode_url: String,
        published_at: Option<String>,
        duration_sec: Option<f64>,
        file_size_bytes: i64,
    ) -> Result<CachedPodcastEpisode, CoreError> {
        self.db.upsert_cached_podcast_episode(
            source_id,
            episode_guid,
            file_name,
            episode_title,
            episode_url,
            published_at,
            duration_sec,
            file_size_bytes,
        )
    }

    pub fn get_cached_podcast_episode(
        &self,
        source_id: String,
        episode_guid: String,
    ) -> Result<Option<CachedPodcastEpisode>, CoreError> {
        self.db.get_cached_podcast_episode(source_id, episode_guid)
    }

    pub fn list_cached_podcast_episodes(&self) -> Result<Vec<CachedPodcastEpisode>, CoreError> {
        self.db.list_cached_podcast_episodes()
    }

    pub fn delete_cached_podcast_episodes(
        &self,
        keys: Vec<PodcastCacheKey>,
    ) -> Result<Vec<String>, CoreError> {
        self.db.delete_cached_podcast_episodes(keys)
    }

    pub fn on_program_changed(&self) {
        let mut rt = self.runtime.lock().unwrap();
        rt.failed_sources.clear();
        rt.consumed_slot_sources.clear();
        self.picker.clear_all_slot_choices();
    }

    pub fn mark_source_failed(&self, source_id: String) {
        self.runtime
            .lock()
            .unwrap()
            .failed_sources
            .insert(source_id);
    }

    pub fn clear_failed_sources(&self) {
        self.runtime.lock().unwrap().failed_sources.clear();
    }

    pub fn mark_slot_source_consumed(
        &self,
        program_id: String,
        slot_id: String,
        window_start: String,
        source_id: String,
    ) {
        self.runtime
            .lock()
            .unwrap()
            .consumed_slot_sources
            .entry(program_id)
            .or_default()
            .entry((slot_id, window_start))
            .or_default()
            .insert(source_id);
    }

    pub fn mark_slot_completed(&self, program_id: String, slot_id: String, window_start: String) {
        let key = (slot_id, window_start);
        let mut rt = self.runtime.lock().unwrap();
        rt.skipped_slots
            .entry(program_id.clone())
            .or_default()
            .insert(key.clone());
        if let Some(consumed_map) = rt.consumed_slot_sources.get_mut(&program_id) {
            consumed_map.remove(&key);
        }
    }

    pub fn skip_active_and_overlapping_slots(
        &self,
        program_id: String,
        active_slot_id: String,
        active_window_start: String,
        now_iso: String,
    ) -> Result<(), CoreError> {
        let program = self.db.get_program(program_id.clone())?;
        let mut rt = self.runtime.lock().unwrap();
        let active_key = (active_slot_id, active_window_start);
        let mut to_clear = vec![active_key.clone()];
        let entry = rt.skipped_slots.entry(program_id.clone()).or_default();
        entry.insert(active_key);
        if let Some(now) = parse_dt(&now_iso) {
            for m in active_slot_matches_at(&program.slots, now, entry) {
                let k = (m.slot.id, m.window_start);
                to_clear.push(k.clone());
                entry.insert(k);
            }
        }
        if let Some(consumed_map) = rt.consumed_slot_sources.get_mut(&program_id) {
            for k in to_clear {
                consumed_map.remove(&k);
            }
        }
        Ok(())
    }

    pub fn needs_schedule_switch(
        &self,
        program_id: String,
        active_slot_id: Option<String>,
        active_window_start: Option<String>,
        active_source_id: Option<String>,
        active_is_manual: bool,
        now_iso: String,
    ) -> Result<bool, CoreError> {
        if active_is_manual {
            return Ok(false);
        }
        let program = self.db.get_program(program_id.clone())?;
        let Some(now) = parse_dt(&now_iso) else {
            return Ok(false);
        };
        let (skipped, failed) = {
            let rt = self.runtime.lock().unwrap();
            (
                rt.skipped_slots
                    .get(&program_id)
                    .cloned()
                    .unwrap_or_default(),
                rt.failed_sources.clone(),
            )
        };
        let matches = active_slot_matches_at(&program.slots, now, &skipped);
        let top_match = matches.first();
        let top_key = top_match.map(|m| (m.slot.id.clone(), m.window_start.clone()));
        if top_key != active_slot_id.zip(active_window_start) {
            return Ok(true);
        }
        let Some(cur_sid) = active_source_id else {
            return Ok(false);
        };
        let sources = source_map(&self.db)?;
        if let Some(cur_src) = sources.get(&cur_sid) {
            if cur_src.source_type == SourceType::Radio
                && !is_radio_content_playable_at(cur_src, now)
            {
                return Ok(true);
            }
        }
        let check_list: Vec<String> = match top_match {
            Some(m) if m.slot.selection_mode == SelectionMode::Queue => m.slot.source_ids.clone(),
            Some(_) => Vec::new(),
            None => program.effective_source_ids(),
        };
        let cur_pos = check_list
            .iter()
            .position(|sid| sid == &cur_sid)
            .unwrap_or(check_list.len());
        for sid in &check_list[..cur_pos] {
            if failed.contains(sid) {
                continue;
            }
            if let Some(src) = sources.get(sid) {
                if radio_window_of(src).is_some() && is_radio_content_playable_at(src, now) {
                    return Ok(true);
                }
            }
        }
        Ok(false)
    }

    pub fn resolve_next_item(
        &self,
        now_iso: String,
        files_by_source: HashMap<String, Vec<String>>,
        episodes_by_source: HashMap<String, Vec<EpisodeInfo>>,
        durations: HashMap<String, f64>,
        source_errors: HashMap<String, String>,
    ) -> Result<NextPlayDecision, CoreError> {
        self.resolve_item_inner(
            now_iso,
            files_by_source,
            episodes_by_source,
            durations,
            source_errors,
            true,
        )
    }

    pub fn resolve_primary_recovery(
        &self,
        now_iso: String,
        files_by_source: HashMap<String, Vec<String>>,
        episodes_by_source: HashMap<String, Vec<EpisodeInfo>>,
        durations: HashMap<String, f64>,
        source_errors: HashMap<String, String>,
    ) -> Result<NextPlayDecision, CoreError> {
        let dec = self.resolve_item_inner(
            now_iso,
            files_by_source,
            episodes_by_source,
            durations,
            source_errors,
            false,
        )?;
        if dec.item.is_some() {
            self.clear_failed_sources();
        }
        Ok(dec)
    }

    pub fn resolve_source_item(
        &self,
        source_id: String,
        on_fallback: bool,
        slot_match: Option<SlotMatch>,
        now_iso: String,
        files_by_source: HashMap<String, Vec<String>>,
        episodes_by_source: HashMap<String, Vec<EpisodeInfo>>,
        durations: HashMap<String, f64>,
        source_errors: HashMap<String, String>,
    ) -> Result<NextPlayDecision, CoreError> {
        let program = self.db.get_active_program()?;
        let sources = source_map(&self.db)?;
        let now_dt = parse_dt(&now_iso).ok_or_else(|| {
            CoreError::validation("invalid_timestamp", "Invalid ISO-8601 timestamp")
        })?;
        let env = ResolveEnv {
            sources: &sources,
            files_by_source: &files_by_source,
            episodes_by_source: &episodes_by_source,
            durations: &durations,
            source_errors: &source_errors,
            now_dt,
        };
        Ok(resolve_standalone_source(
            &self.db,
            &self.picker,
            &program.id,
            &source_id,
            on_fallback,
            slot_match,
            now_dt,
            &env,
        ))
    }

    pub fn project_upcoming_items(
        &self,
        now_iso: String,
        limit: u32,
        files_by_source: HashMap<String, Vec<String>>,
        episodes_by_source: HashMap<String, Vec<EpisodeInfo>>,
        durations: HashMap<String, f64>,
        active: Option<ActiveSnapshot>,
    ) -> Result<ProjectionResult, CoreError> {
        let program = self.db.get_active_program()?;
        let sources = source_map(&self.db)?;
        let now_dt = parse_dt(&now_iso).ok_or_else(|| {
            CoreError::validation("invalid_timestamp", "Invalid ISO-8601 timestamp")
        })?;
        let need = (limit as usize).max(1) + 5;
        let mut peeked_decks = HashMap::new();
        for src in sources.values() {
            if src.source_type == SourceType::File {
                let eff_files = effective_files_for_source(src, &files_by_source);
                if !eff_files.is_empty() {
                    let peeked = self.picker.peek_at(
                        program.id.clone(),
                        src.id.clone(),
                        eff_files,
                        need as u32,
                        now_iso.clone(),
                    );
                    peeked_decks.insert(src.id.clone(), peeked);
                }
            }
        }
        let mut played_guids = HashMap::new();
        for src in sources.values() {
            if src.source_type == SourceType::Podcast {
                let hist_sid = history_source_id(src).to_string();
                played_guids.entry(hist_sid.clone()).or_insert_with(|| {
                    self.db
                        .get_played_guids(program.id.clone(), hist_sid)
                        .unwrap_or_default()
                });
            }
        }
        let (skipped, manual_queue, consumed_slot_sources) = {
            let rt = self.runtime.lock().unwrap();
            let consumed = rt
                .consumed_slot_sources
                .get(&program.id)
                .map(|m| {
                    m.iter()
                        .flat_map(|((slot_id, window_start), sids)| {
                            sids.iter().map(|sid| ConsumedSlotSource {
                                slot_id: slot_id.clone(),
                                window_start: window_start.clone(),
                                source_id: sid.clone(),
                            })
                        })
                        .collect()
                })
                .unwrap_or_default();
            (
                rt.skipped_slots
                    .get(&program.id)
                    .cloned()
                    .unwrap_or_default(),
                rt.manual_queue
                    .get(&program.id)
                    .cloned()
                    .unwrap_or_default(),
                consumed,
            )
        };
        let data = ProjectionData {
            sources,
            peeked_decks,
            durations,
            episodes_by_source,
            played_guids,
            manual_queue,
            consumed_slot_sources,
        };
        Ok(project_upcoming_inner(
            &program,
            &self.picker,
            &data,
            now_dt,
            limit as usize,
            &skipped,
            active.as_ref(),
            DEFAULT_OVERRUN_CAP_SEC,
        ))
    }

    pub fn move_upcoming(
        &self,
        source_id: String,
        files: Vec<String>,
        file_path: String,
        from_index: u32,
        to_index: u32,
    ) -> Result<bool, CoreError> {
        let program = self.db.get_active_program()?;
        Ok(self.picker.move_item(
            program.id, source_id, files, file_path, from_index, to_index,
        ))
    }

    pub fn remove_upcoming(
        &self,
        source_id: String,
        files: Vec<String>,
        file_path: String,
        deck_index: u32,
    ) -> Result<bool, CoreError> {
        let program = self.db.get_active_program()?;
        Ok(self
            .picker
            .remove_item(program.id, source_id, files, file_path, deck_index))
    }

    pub fn reshuffle_upcoming(
        &self,
        source_id: Option<String>,
        keep_slot_id: Option<String>,
        keep_slot_start: Option<String>,
    ) -> Result<(), CoreError> {
        let program = self.db.get_active_program()?;
        self.picker
            .reshuffle(program.id, source_id, keep_slot_id, keep_slot_start);
        Ok(())
    }

    pub fn skip_future_slot(&self, slot_id: String, window_start: String) -> Result<(), CoreError> {
        let program = self.db.get_active_program()?;
        self.mark_slot_completed(program.id, slot_id, window_start);
        Ok(())
    }

    pub fn restore_skipped_slots(&self, now_iso: String) -> Result<i32, CoreError> {
        let program = self.db.get_active_program()?;
        let Some(now_dt) = parse_dt(&now_iso) else {
            return Ok(0);
        };
        let mut rt = self.runtime.lock().unwrap();
        let entry = rt.skipped_slots.entry(program.id).or_default();
        let before = entry.len();
        remove_future_skipped_set(entry, now_dt);
        Ok((before - entry.len()) as i32)
    }

    pub fn count_future_skipped(&self, now_iso: String) -> Result<i32, CoreError> {
        let program = self.db.get_active_program()?;
        let Some(now_dt) = parse_dt(&now_iso) else {
            return Ok(0);
        };
        let rt = self.runtime.lock().unwrap();
        let empty = HashSet::new();
        let skipped = rt.skipped_slots.get(&program.id).unwrap_or(&empty);
        Ok(count_future_skipped_set(skipped, now_dt))
    }

    pub fn list_manual_queue(&self) -> Result<Vec<ManualQueueEntry>, CoreError> {
        let program = self.db.get_active_program()?;
        let rt = self.runtime.lock().unwrap();
        Ok(rt
            .manual_queue
            .get(&program.id)
            .cloned()
            .unwrap_or_default())
    }

    pub fn has_manual_queue(&self) -> Result<bool, CoreError> {
        let program = self.db.get_active_program()?;
        let rt = self.runtime.lock().unwrap();
        Ok(rt
            .manual_queue
            .get(&program.id)
            .map(|q| !q.is_empty())
            .unwrap_or(false))
    }

    pub fn has_manual_queue_for(&self, program_id: String) -> bool {
        let rt = self.runtime.lock().unwrap();
        rt.manual_queue
            .get(&program_id)
            .map(|q| !q.is_empty())
            .unwrap_or(false)
    }

    pub fn peek_manual_queue_for(&self, program_id: String) -> Option<ManualQueueEntry> {
        let rt = self.runtime.lock().unwrap();
        rt.manual_queue
            .get(&program_id)
            .and_then(|q| q.first().cloned())
    }

    pub fn manual_queue_count_for(&self, program_id: String) -> i32 {
        let rt = self.runtime.lock().unwrap();
        rt.manual_queue
            .get(&program_id)
            .map(|q| q.len() as i32)
            .unwrap_or(0)
    }

    pub fn enqueue_manual_item(
        &self,
        input: ManualQueueInput,
    ) -> Result<ManualQueueEntry, CoreError> {
        let program = self.db.get_active_program()?;
        let Some(source) = self.db.get_source(input.source_id.clone())? else {
            return Err(CoreError::not_found("source_not_found", "Source not found"));
        };
        let entry = build_manual_entry(&source, input)?;
        let mut rt = self.runtime.lock().unwrap();
        let queue = rt.manual_queue.entry(program.id).or_default();
        if queue.len() >= MAX_MANUAL_QUEUE {
            return Err(CoreError::conflict(
                "manual_queue_full",
                "Up to 5 items can be queued manually",
            ));
        }
        queue.push(entry.clone());
        Ok(entry)
    }

    pub fn remove_manual_item(&self, manual_id: String) -> Result<bool, CoreError> {
        let program = self.db.get_active_program()?;
        let mut rt = self.runtime.lock().unwrap();
        let Some(queue) = rt.manual_queue.get_mut(&program.id) else {
            return Ok(false);
        };
        let before = queue.len();
        queue.retain(|e| e.id != manual_id);
        Ok(queue.len() < before)
    }
}

fn is_safe_rel_path(fp: &str) -> bool {
    if fp.is_empty() || fp.starts_with('/') || fp.starts_with('\\') || fp.contains('\0') {
        return false;
    }
    let path = std::path::Path::new(fp);
    if path.is_absolute() {
        return false;
    }
    path.components().all(|c| match c {
        std::path::Component::Normal(s) => !s.to_string_lossy().starts_with('.'),
        _ => false,
    })
}

fn is_http_url(url: &str) -> bool {
    let lower = url.trim().to_ascii_lowercase();
    lower.starts_with("http://") || lower.starts_with("https://")
}

fn build_manual_entry(
    source: &Source,
    input: ManualQueueInput,
) -> Result<ManualQueueEntry, CoreError> {
    let id = Uuid::new_v4().to_string();
    match source.source_type {
        SourceType::File => {
            let fp = input.file_path.unwrap_or_default().trim().to_string();
            if !is_safe_rel_path(&fp) {
                return Err(CoreError::validation(
                    "validation_error",
                    "Valid relative file_path is required for music sources",
                ));
            }
            let title = file_stem(&fp);
            Ok(ManualQueueEntry {
                id,
                source_id: source.id.clone(),
                source_name: source.name.clone(),
                source_type: SourceType::File,
                title,
                file_path: Some(fp),
                episode: None,
                duration_sec: input.duration_sec,
            })
        }
        SourceType::Podcast => {
            let Some(ep) = input.episode else {
                return Err(CoreError::validation(
                    "validation_error",
                    "episode is required for podcast sources",
                ));
            };
            if ep.guid.trim().is_empty() || !is_http_url(&ep.url) {
                return Err(CoreError::validation(
                    "validation_error",
                    "episode guid and http(s) url are required",
                ));
            }
            let title = ep.title.clone();
            let dur = ep.duration_sec.or(input.duration_sec);
            Ok(ManualQueueEntry {
                id,
                source_id: source.id.clone(),
                source_name: source.name.clone(),
                source_type: SourceType::Podcast,
                title,
                file_path: None,
                episode: Some(ep),
                duration_sec: dur,
            })
        }
        SourceType::Radio => Err(CoreError::validation(
            "validation_error",
            "Only music tracks or podcast episodes can be queued manually",
        )),
    }
}

impl RadioCore {
    fn pop_manual_playback_item(
        &self,
        program_id: &str,
        env: &ResolveEnv<'_>,
    ) -> Option<crate::models::PlaybackItem> {
        loop {
            let next = {
                let mut rt = self.runtime.lock().unwrap();
                let queue = rt.manual_queue.get_mut(program_id)?;
                if queue.is_empty() {
                    return None;
                }
                queue.remove(0)
            };
            if let Some(item) = build_manual_item(&self.db, program_id, &next, env) {
                return Some(item);
            }
        }
    }

    fn resolve_item_inner(
        &self,
        now_iso: String,
        files_by_source: HashMap<String, Vec<String>>,
        episodes_by_source: HashMap<String, Vec<EpisodeInfo>>,
        durations: HashMap<String, f64>,
        source_errors: HashMap<String, String>,
        allow_fallback: bool,
    ) -> Result<NextPlayDecision, CoreError> {
        let program = self.db.get_active_program()?;
        let sources = source_map(&self.db)?;
        let now_dt = parse_dt(&now_iso).ok_or_else(|| {
            CoreError::validation("invalid_timestamp", "Invalid ISO-8601 timestamp")
        })?;
        let env = ResolveEnv {
            sources: &sources,
            files_by_source: &files_by_source,
            episodes_by_source: &episodes_by_source,
            durations: &durations,
            source_errors: &source_errors,
            now_dt,
        };
        if allow_fallback {
            if let Some(item) = self.pop_manual_playback_item(&program.id, &env) {
                return Ok(NextPlayDecision {
                    item: Some(item),
                    completed_slot_key: None,
                    status_note_code: None,
                    error_code: None,
                    error_detail: None,
                });
            }
        }
        let (skipped, mut failed) = {
            let rt = self.runtime.lock().unwrap();
            let skip = rt
                .skipped_slots
                .get(&program.id)
                .cloned()
                .unwrap_or_default();
            let fail = if allow_fallback {
                rt.failed_sources.clone()
            } else {
                HashSet::new()
            };
            (skip, fail)
        };

        let matches = active_slot_matches_at(&program.slots, now_dt, &skipped);
        if let Some(m) = matches.into_iter().next() {
            return Ok(self.resolve_slot_match(
                &program,
                &m,
                now_dt,
                &mut failed,
                &env,
                allow_fallback,
            ));
        }

        if allow_fallback {
            Ok(resolve_default_or_fallback(
                &self.db,
                &self.picker,
                &program,
                &failed,
                now_dt,
                &env,
            ))
        } else {
            let def_id = program
                .effective_source_ids()
                .into_iter()
                .next()
                .unwrap_or(program.default_source_id);
            Ok(resolve_standalone_source(
                &self.db,
                &self.picker,
                &program.id,
                &def_id,
                false,
                None,
                now_dt,
                &env,
            ))
        }
    }

    fn resolve_slot_match(
        &self,
        program: &ProgramDetail,
        m: &SlotMatch,
        now_dt: chrono::DateTime<chrono::FixedOffset>,
        failed: &mut HashSet<String>,
        env: &ResolveEnv<'_>,
        allow_fallback: bool,
    ) -> NextPlayDecision {
        let mut candidates: Vec<SlotCandidate> = Vec::new();
        let mut had_error = false;
        let mut has_deferred_radio_window = false;
        let mut err_code: Option<String> = None;
        let mut err_detail: Option<String> = None;
        let slot_win_end = parse_dt(&m.window_end);
        let consumed: HashSet<String> = self
            .runtime
            .lock()
            .unwrap()
            .consumed_slot_sources
            .get(&program.id)
            .and_then(|map| map.get(&(m.slot.id.clone(), m.window_start.clone())))
            .cloned()
            .unwrap_or_default();

        for sid in &m.slot.source_ids {
            if consumed.contains(sid) {
                continue;
            }
            if failed.contains(sid) {
                had_error = true;
                continue;
            }
            let Some(src) = env.sources.get(sid) else {
                had_error = true;
                err_code = Some("source_not_found".into());
                continue;
            };
            if let Some(detail) = effective_source_error(src, env.source_errors) {
                had_error = true;
                err_code = Some("rss_fetch_failed".into());
                err_detail = Some(detail.clone());
                continue;
            }
            match src.source_type {
                SourceType::Podcast => {
                    let hist_sid = history_source_id(src).to_string();
                    let played: HashSet<String> = self
                        .db
                        .get_played_guids(program.id.clone(), hist_sid)
                        .unwrap_or_default()
                        .into_iter()
                        .collect();
                    let raw_eps = effective_episodes_for_source(src, env.episodes_by_source);
                    let eligible = filter_content_episodes_at(raw_eps, src, &played, now_dt);
                    if let Some(top) = eligible.into_iter().next() {
                        candidates.push(SlotCandidate {
                            source: src.clone(),
                            playable: true,
                            episode: Some(top),
                        });
                    }
                }
                SourceType::File => {
                    let files = effective_files_for_source(src, env.files_by_source);
                    if files.is_empty() {
                        had_error = true;
                        err_code = Some("nas_empty".into());
                        err_detail = Some(src.name.clone());
                    } else {
                        candidates.push(SlotCandidate {
                            source: src.clone(),
                            playable: true,
                            episode: None,
                        });
                    }
                }
                SourceType::Radio => {
                    if is_radio_content_playable_at(src, now_dt) {
                        candidates.push(SlotCandidate {
                            source: src.clone(),
                            playable: true,
                            episode: None,
                        });
                    } else if let (Some(win), Some(we)) = (radio_window_of(src), slot_win_end) {
                        if next_radio_window_start_at(win, now_dt)
                            .map(|next| next < we)
                            .unwrap_or(false)
                        {
                            has_deferred_radio_window = true;
                        }
                    }
                }
            }
        }

        let mut remaining = candidates;
        while let Some(chosen) =
            self.picker
                .choose_slot_candidate(program.id.clone(), m.clone(), remaining.clone())
        {
            match build_item_for_candidate(
                &self.db,
                &self.picker,
                &program.id,
                &chosen,
                Some(m.clone()),
                false,
                env,
            ) {
                Ok(item) => {
                    return NextPlayDecision {
                        item: Some(item),
                        completed_slot_key: None,
                        status_note_code: None,
                        error_code: None,
                        error_detail: None,
                    };
                }
                Err((code, detail)) => {
                    had_error = true;
                    err_code = Some(code.into());
                    err_detail = Some(detail);
                    failed.insert(chosen.source.id.clone());
                    remaining.retain(|c| c.source.id != chosen.source.id);
                }
            }
        }

        if !had_error {
            if has_deferred_radio_window {
                let mut def = if allow_fallback {
                    resolve_default_or_fallback(
                        &self.db,
                        &self.picker,
                        program,
                        &HashSet::new(),
                        now_dt,
                        env,
                    )
                } else {
                    NextPlayDecision {
                        item: None,
                        completed_slot_key: None,
                        status_note_code: None,
                        error_code: None,
                        error_detail: None,
                    }
                };
                if let Some(ref mut item) = def.item {
                    item.slot_match = Some(m.clone());
                }
                def.status_note_code = Some("outside_window".into());
                return def;
            }
            let key = SlotInstanceKey {
                slot_id: m.slot.id.clone(),
                window_start: m.window_start.clone(),
            };
            self.mark_slot_completed(
                program.id.clone(),
                key.slot_id.clone(),
                key.window_start.clone(),
            );
            let def_id = program
                .effective_source_ids()
                .into_iter()
                .next()
                .unwrap_or_else(|| program.default_source_id.clone());
            let mut def = if allow_fallback {
                resolve_default_or_fallback(
                    &self.db,
                    &self.picker,
                    program,
                    &HashSet::new(),
                    now_dt,
                    env,
                )
            } else {
                resolve_standalone_source(
                    &self.db,
                    &self.picker,
                    &program.id,
                    &def_id,
                    false,
                    None,
                    now_dt,
                    env,
                )
            };
            def.completed_slot_key = Some(key);
            def.status_note_code = if consumed.is_empty() {
                Some("no_eligible_episodes".into())
            } else {
                None
            };
            return def;
        }

        if !allow_fallback {
            return NextPlayDecision {
                item: None,
                completed_slot_key: None,
                status_note_code: None,
                error_code: err_code,
                error_detail: err_detail,
            };
        }

        let fb = resolve_slot_fallback(&self.db, &self.picker, program, failed, m, now_dt, env);
        NextPlayDecision {
            item: fb.item,
            completed_slot_key: None,
            status_note_code: fb.status_note_code,
            error_code: err_code.or(fb.error_code),
            error_detail: err_detail.or(fb.error_detail),
        }
    }
}

#[cfg(test)]
mod tests {
    use super::*;
    use crate::models::{ProgramSlotInput, SelectionMode};
    use uuid::Uuid;

    fn temp_core(name: &str) -> (std::path::PathBuf, RadioCore) {
        let path = std::env::temp_dir().join(format!("radio_core_{name}_{}.db", Uuid::new_v4()));
        let core = RadioCore::open(path.to_string_lossy().to_string(), Some(42)).unwrap();
        (path, core)
    }

    #[test]
    fn resolves_default_files_and_upcoming_mutations() {
        let (path, core) = temp_core("default");
        let files_vec = vec!["a.mp3".into(), "b.mp3".into(), "c.mp3".into()];
        let files = HashMap::from([("nas_default".into(), files_vec.clone())]);
        let durations = HashMap::from([
            ("a.mp3".into(), 180.0),
            ("b.mp3".into(), 200.0),
            ("c.mp3".into(), 210.0),
        ]);

        let proj = core
            .project_upcoming_items(
                "2026-04-06T08:00:00+02:00".into(),
                5,
                files.clone(),
                HashMap::new(),
                durations.clone(),
                None,
            )
            .unwrap();
        assert_eq!(proj.items.len(), 5);
        assert!(proj.items[0].can_reorder);

        // Move index 2 to 0 and verify next resolved item matches
        let promoted = proj.items[2].file_path.clone().unwrap();
        assert!(core
            .move_upcoming(
                "nas_default".into(),
                files_vec.clone(),
                promoted.clone(),
                2,
                0
            )
            .unwrap());
        let dec = core
            .resolve_next_item(
                "2026-04-06T08:00:00+02:00".into(),
                files,
                HashMap::new(),
                durations,
                HashMap::new(),
            )
            .unwrap();
        let item = dec.item.unwrap();
        assert_eq!(item.file_path.as_deref(), Some(promoted.as_str()));
        assert!(!item.is_http);

        // Remove and reshuffle
        assert!(core
            .remove_upcoming(
                "nas_default".into(),
                files_vec,
                proj.items[1].file_path.clone().unwrap(),
                0
            )
            .unwrap());
        core.reshuffle_upcoming(None, None, None).unwrap();

        let _ = std::fs::remove_file(path);
    }

    #[test]
    fn resolves_standalone_podcast_and_slot_skip_restore() {
        let (path, core) = temp_core("podcast");
        core.update_program(
            "standardprogramm".into(),
            ProgramUpdateInput {
                name: "Standardprogramm".into(),
                source_ids: vec!["ard_0630".into(), "br3_live".into()],
                crossfade_ms: 500,
                slots: vec![ProgramSlotInput {
                    id: Some("slot-radio".into()),
                    name: "News".into(),
                    enabled: true,
                    selection_mode: SelectionMode::Queue,
                    start_minute: 9 * 60,
                    end_minute: 9 * 60 + 15,
                    repeat_hourly: false,
                    repeat_until_minute: None,
                    weekdays: vec![0, 1, 2, 3, 4, 5, 6],
                    soft_end: true,
                    source_fill_modes: HashMap::new(),
                    sort_order: 0,
                    source_ids: vec!["br24_live".into()],
                }],
            },
        )
        .unwrap();

        let ep_url = "https://cdn.example.com/ep1.mp3".to_string();
        let episodes = HashMap::from([(
            "ard_0630".into(),
            vec![EpisodeInfo {
                guid: "ep-1".into(),
                title: "0630 Today".into(),
                url: ep_url.clone(),
                published_at: Some("2026-04-06T06:30:00+02:00".into()),
                duration_sec: Some(600.0),
            }],
        )]);

        // Standalone default podcast resolves to enclosure MP3, never RSS feed URL
        let dec = core
            .resolve_next_item(
                "2026-04-06T08:00:00+02:00".into(),
                HashMap::new(),
                episodes.clone(),
                HashMap::new(),
                HashMap::new(),
            )
            .unwrap();
        let item = dec.item.unwrap();
        assert_eq!(item.media_target, ep_url);
        assert!(!item.on_fallback);
        assert_eq!(item.resume_position_sec, 0.0);

        // Save mid-episode progress -> next resolve resumes at saved position
        core.upsert_podcast_progress(
            "standardprogramm".into(),
            "ard_0630".into(),
            "ep-1".into(),
            142.5,
            Some(600.0),
        )
        .unwrap();
        let resumed = core
            .resolve_next_item(
                "2026-04-06T08:05:00+02:00".into(),
                HashMap::new(),
                episodes.clone(),
                HashMap::new(),
                HashMap::new(),
            )
            .unwrap()
            .item
            .unwrap();
        assert_eq!(resumed.resume_position_sec, 142.5);

        // Once played/skipped, progress is cleared and falls back cleanly to br3_live
        core.record_podcast_played(
            "standardprogramm".into(),
            "ard_0630".into(),
            "ep-1".into(),
            None,
            None,
            None,
        )
        .unwrap();
        assert_eq!(
            core.get_podcast_progress("standardprogramm".into(), "ard_0630".into(), "ep-1".into())
                .unwrap(),
            None
        );
        let fb = core
            .resolve_next_item(
                "2026-04-06T08:00:00+02:00".into(),
                HashMap::new(),
                episodes,
                HashMap::new(),
                HashMap::new(),
            )
            .unwrap();
        assert!(fb.item.unwrap().on_fallback);
        assert_eq!(fb.status_note_code.as_deref(), Some("no_eligible_episodes"));

        // Schedule switch & future slot skip/restore
        assert!(core
            .needs_schedule_switch(
                "standardprogramm".into(),
                None,
                None,
                Some("br3_live".into()),
                false,
                "2026-04-06T09:05:00+02:00".into(),
            )
            .unwrap());
        core.skip_future_slot("slot-radio".into(), "2026-04-06T09:00:00+02:00".into())
            .unwrap();
        assert_eq!(
            core.count_future_skipped("2026-04-06T08:00:00+02:00".into())
                .unwrap(),
            1
        );
        assert_eq!(
            core.restore_skipped_slots("2026-04-06T08:00:00+02:00".into())
                .unwrap(),
            1
        );

        let _ = std::fs::remove_file(path);
    }

    #[test]
    fn primary_recovery_preserves_fallback_and_recovers() {
        let (path, core) = temp_core("recovery");
        core.update_program(
            "standardprogramm".into(),
            ProgramUpdateInput {
                name: "Standardprogramm".into(),
                source_ids: vec!["ard_0630".into(), "nas_default".into()],
                crossfade_ms: 500,
                slots: vec![ProgramSlotInput {
                    id: Some("slot-pod".into()),
                    name: "Podcast Slot".into(),
                    enabled: true,
                    selection_mode: SelectionMode::Queue,
                    start_minute: 9 * 60,
                    end_minute: 9 * 60 + 30,
                    repeat_hourly: false,
                    repeat_until_minute: None,
                    weekdays: vec![0, 1, 2, 3, 4, 5, 6],
                    soft_end: true,
                    source_fill_modes: HashMap::new(),
                    sort_order: 0,
                    source_ids: vec!["ard_0630".into()],
                }],
            },
        )
        .unwrap();

        let files_vec = vec!["a.mp3".into(), "b.mp3".into(), "c.mp3".into()];
        let files = HashMap::from([("nas_default".into(), files_vec.clone())]);

        // 1. Default podcast empty -> falls back to nas_default track #1
        let fb = core
            .resolve_next_item(
                "2026-04-06T08:00:00+02:00".into(),
                files.clone(),
                HashMap::new(),
                HashMap::new(),
                HashMap::new(),
            )
            .unwrap();
        let fb_item = fb.item.unwrap();
        assert!(fb_item.on_fallback);
        assert_eq!(fb_item.source.id, "nas_default");
        let peek_before = core.picker().peek(
            "standardprogramm".into(),
            "nas_default".into(),
            files_vec.clone(),
            3,
        );

        // 2. Recovery check while podcast still empty -> None and deck untouched
        let miss = core
            .resolve_primary_recovery(
                "2026-04-06T08:02:00+02:00".into(),
                files.clone(),
                HashMap::new(),
                HashMap::new(),
                HashMap::new(),
            )
            .unwrap();
        assert!(miss.item.is_none());
        assert_eq!(
            miss.status_note_code.as_deref(),
            Some("no_eligible_episodes")
        );
        let peek_after = core.picker().peek(
            "standardprogramm".into(),
            "nas_default".into(),
            files_vec,
            3,
        );
        assert_eq!(peek_before, peek_after);

        // 3. New episode arrives -> recovery succeeds with on_fallback = false
        let new_eps = HashMap::from([(
            "ard_0630".into(),
            vec![EpisodeInfo {
                guid: "ep-new".into(),
                title: "Fresh Episode".into(),
                url: "https://cdn.example.com/fresh.mp3".into(),
                published_at: Some("2026-04-06T08:01:00+02:00".into()),
                duration_sec: Some(300.0),
            }],
        )]);
        let recovered = core
            .resolve_primary_recovery(
                "2026-04-06T08:03:00+02:00".into(),
                files.clone(),
                new_eps.clone(),
                HashMap::new(),
                HashMap::new(),
            )
            .unwrap();
        let rec_item = recovered.item.unwrap();
        assert!(!rec_item.on_fallback);
        assert_eq!(rec_item.source.id, "ard_0630");

        // 4. Failing active slot falls back with slot_match intact (no 1 s thrash)
        let errs = HashMap::from([("ard_0630".into(), "HTTP 503".into())]);
        let slot_fb = core
            .resolve_next_item(
                "2026-04-06T09:05:00+02:00".into(),
                files.clone(),
                HashMap::new(),
                HashMap::new(),
                errs.clone(),
            )
            .unwrap();
        let slot_fb_item = slot_fb.item.unwrap();
        assert!(slot_fb_item.on_fallback);
        let sm = slot_fb_item
            .slot_match
            .expect("slot fallback keeps slot_match");
        assert!(!core
            .needs_schedule_switch(
                "standardprogramm".into(),
                Some(sm.slot.id.clone()),
                Some(sm.window_start.clone()),
                Some("nas_default".into()),
                false,
                "2026-04-06T09:06:00+02:00".into(),
            )
            .unwrap());
        assert!(core
            .needs_schedule_switch(
                "standardprogramm".into(),
                Some(sm.slot.id),
                Some(sm.window_start),
                Some("nas_default".into()),
                false,
                "2026-04-06T09:31:00+02:00".into(),
            )
            .unwrap());

        // Slot still failing -> recovery returns None without touching fallback
        let slot_miss = core
            .resolve_primary_recovery(
                "2026-04-06T09:07:00+02:00".into(),
                files.clone(),
                HashMap::new(),
                HashMap::new(),
                errs,
            )
            .unwrap();
        assert!(slot_miss.item.is_none());
        assert_eq!(slot_miss.error_code.as_deref(), Some("rss_fetch_failed"));

        // Slot feed recovers -> recovery returns slot podcast item
        let slot_rec = core
            .resolve_primary_recovery(
                "2026-04-06T09:08:00+02:00".into(),
                files,
                new_eps,
                HashMap::new(),
                HashMap::new(),
            )
            .unwrap();
        let slot_rec_item = slot_rec.item.unwrap();
        assert!(!slot_rec_item.on_fallback);
        assert_eq!(slot_rec_item.source.id, "ard_0630");
        assert!(slot_rec_item.slot_match.is_some());

        let _ = std::fs::remove_file(path);
    }

    #[test]
    fn three_source_fallback_cascade_and_recovery() {
        let (path, core) = temp_core("cascade3");
        core.update_program(
            "standardprogramm".into(),
            ProgramUpdateInput {
                name: "Standardprogramm".into(),
                source_ids: vec![
                    "nas_default".into(),
                    "antenne_bayern".into(),
                    "br3_live".into(),
                ],
                crossfade_ms: 500,
                slots: vec![],
            },
        )
        .unwrap();

        let files = HashMap::from([("nas_default".into(), vec!["song.mp3".into()])]);

        // S0 failing -> plays S1 with on_fallback = true
        core.mark_source_failed("nas_default".into());
        let step1 = core
            .resolve_next_item(
                "2026-04-06T08:00:00+02:00".into(),
                files.clone(),
                HashMap::new(),
                HashMap::new(),
                HashMap::new(),
            )
            .unwrap()
            .item
            .unwrap();
        assert_eq!(step1.source.id, "antenne_bayern");
        assert!(step1.on_fallback);

        // S1 also fails -> cascades to S2 (br3_live) with on_fallback = true
        core.mark_source_failed("antenne_bayern".into());
        let step2 = core
            .resolve_next_item(
                "2026-04-06T08:01:00+02:00".into(),
                files.clone(),
                HashMap::new(),
                HashMap::new(),
                HashMap::new(),
            )
            .unwrap()
            .item
            .unwrap();
        assert_eq!(step2.source.id, "br3_live");
        assert!(step2.on_fallback);

        // Recovery switches back to S0 (nas_default) with on_fallback = false
        let rec = core
            .resolve_primary_recovery(
                "2026-04-06T08:02:00+02:00".into(),
                files,
                HashMap::new(),
                HashMap::new(),
                HashMap::new(),
            )
            .unwrap()
            .item
            .unwrap();
        assert_eq!(rec.source.id, "nas_default");
        assert!(!rec.on_fallback);

        let _ = std::fs::remove_file(path);
    }

    #[test]
    fn radio_content_window_switches_live_and_music_content_filters_tracks() {
        use crate::models::{ContentConfig, PodcastAgeFilter, PodcastOrder, RadioTimeWindow};
        let (path, core) = temp_core("content_engine");
        let news = core
            .create_source(SourceInput {
                name: "Bayern 3 Nachrichten".into(),
                source_type: SourceType::Radio,
                url: None,
                path: None,
                podcast_order: PodcastOrder::NewestFirst,
                podcast_age_filter: PodcastAgeFilter::All,
                parent_source_id: Some("br3_live".into()),
                content_config: Some(ContentConfig {
                    radio_window: Some(RadioTimeWindow {
                        start_minute: 7 * 60,
                        end_minute: 7 * 60 + 10,
                        repeat_hourly: true,
                        repeat_until_minute: Some(19 * 60),
                        weekdays: vec![0, 1, 2, 3, 4],
                    }),
                    ..ContentConfig::default()
                }),
            })
            .unwrap();
        let jazz = core
            .create_source(SourceInput {
                name: "Jazz Playlist".into(),
                source_type: SourceType::File,
                url: None,
                path: None,
                podcast_order: PodcastOrder::NewestFirst,
                podcast_age_filter: PodcastAgeFilter::All,
                parent_source_id: Some("nas_default".into()),
                content_config: Some(ContentConfig {
                    selected_dirs: vec!["Jazz".into()],
                    excluded_files: vec!["Jazz/skip.mp3".into()],
                    ..ContentConfig::default()
                }),
            })
            .unwrap();
        core.update_program(
            "standardprogramm".into(),
            ProgramUpdateInput {
                name: "Standardprogramm".into(),
                source_ids: vec![news.id.clone(), jazz.id.clone()],
                crossfade_ms: 500,
                slots: vec![],
            },
        )
        .unwrap();

        let files = HashMap::from([(
            "nas_default".into(),
            vec![
                "Jazz/miles.mp3".into(),
                "Jazz/skip.mp3".into(),
                "Rock/other.mp3".into(),
            ],
        )]);

        // At 06:55, news is outside its window -> cleanly yields to Jazz Playlist (only Jazz/miles.mp3)
        let before = core
            .resolve_next_item(
                "2026-04-06T06:55:00+02:00".into(),
                files.clone(),
                HashMap::new(),
                HashMap::new(),
                HashMap::new(),
            )
            .unwrap();
        let before_item = before.item.unwrap();
        assert_eq!(before_item.source.id, jazz.id);
        assert_eq!(before_item.file_path.as_deref(), Some("Jazz/miles.mp3"));
        assert_eq!(before.status_note_code.as_deref(), Some("outside_window"));
        assert!(before.error_code.is_none());

        // Still 06:59 -> no switch yet; at 07:00 -> switch live into news!
        assert!(!core
            .needs_schedule_switch(
                "standardprogramm".into(),
                None,
                None,
                Some(jazz.id.clone()),
                false,
                "2026-04-06T06:59:00+02:00".into(),
            )
            .unwrap());
        assert!(core
            .needs_schedule_switch(
                "standardprogramm".into(),
                None,
                None,
                Some(jazz.id.clone()),
                false,
                "2026-04-06T07:00:00+02:00".into(),
            )
            .unwrap());

        let during = core
            .resolve_next_item(
                "2026-04-06T07:02:00+02:00".into(),
                files,
                HashMap::new(),
                HashMap::new(),
                HashMap::new(),
            )
            .unwrap()
            .item
            .unwrap();
        assert_eq!(during.source.id, news.id);
        assert!(during.media_target.contains("br3"));

        // At 07:09 news stays active; at 07:10 window ends -> switches back!
        assert!(!core
            .needs_schedule_switch(
                "standardprogramm".into(),
                None,
                None,
                Some(news.id.clone()),
                false,
                "2026-04-06T07:09:00+02:00".into(),
            )
            .unwrap());
        assert!(core
            .needs_schedule_switch(
                "standardprogramm".into(),
                None,
                None,
                Some(news.id),
                false,
                "2026-04-06T07:10:00+02:00".into(),
            )
            .unwrap());

        let _ = std::fs::remove_file(path);
    }

    #[test]
    fn export_sources_json_and_scoped_program_export_round_trip() {
        use crate::models::{ContentConfig, PodcastAgeFilter, PodcastOrder, RadioTimeWindow};
        let (path_a, core_a) = temp_core("export_a");
        let (path_b, core_b) = temp_core("export_b");

        core_a
            .set_fade_settings(FadeSettings {
                crossfade_ms: 1400,
                same_source_crossfade_ms: 350,
            })
            .unwrap();
        let _local_folder = core_a
            .create_source(SourceInput {
                name: "Phone Folder".into(),
                source_type: SourceType::File,
                url: None,
                path: Some("content://com.android.externalstorage/tree/primary%3AMusic".into()),
                podcast_order: PodcastOrder::NewestFirst,
                podcast_age_filter: PodcastAgeFilter::All,
                parent_source_id: None,
                content_config: None,
            })
            .unwrap();
        let jazz_fm = core_a
            .create_source(SourceInput {
                name: "Jazz FM".into(),
                source_type: SourceType::Radio,
                url: Some("https://jazz.example.com/live.mp3".into()),
                path: None,
                podcast_order: PodcastOrder::NewestFirst,
                podcast_age_filter: PodcastAgeFilter::All,
                parent_source_id: None,
                content_config: None,
            })
            .unwrap();
        let _daily_pod = core_a
            .create_source(SourceInput {
                name: "Daily Pod".into(),
                source_type: SourceType::Podcast,
                url: Some("https://feeds.example.com/daily.xml".into()),
                path: None,
                podcast_order: PodcastOrder::NewestFirst,
                podcast_age_filter: PodcastAgeFilter::All,
                parent_source_id: None,
                content_config: None,
            })
            .unwrap();
        let jazz_news = core_a
            .create_source(SourceInput {
                name: "Jazz News".into(),
                source_type: SourceType::Radio,
                url: None,
                path: None,
                podcast_order: PodcastOrder::NewestFirst,
                podcast_age_filter: PodcastAgeFilter::All,
                parent_source_id: Some(jazz_fm.id),
                content_config: Some(ContentConfig {
                    radio_window: Some(RadioTimeWindow {
                        start_minute: 420,
                        end_minute: 430,
                        repeat_hourly: true,
                        repeat_until_minute: Some(1140),
                        weekdays: vec![0, 1, 2, 3, 4],
                    }),
                    ..ContentConfig::default()
                }),
            })
            .unwrap();
        let focus = core_a
            .create_program(ProgramCreateInput {
                name: "Focus".into(),
                source_ids: vec![jazz_news.id],
                crossfade_ms: 800,
            })
            .unwrap();

        // Sources-only export via RadioCore facade
        let sources_json = core_a.export_sources_json().unwrap();
        let src_val: serde_json::Value = serde_json::from_str(&sources_json).unwrap();
        assert_eq!(src_val["schema_version"], 2);
        assert!(src_val.get("active_program_name").is_none());
        assert!(src_val.get("settings").is_none());
        assert!(src_val["contents"].as_array().unwrap().is_empty());
        assert!(src_val["programs"].as_array().unwrap().is_empty());
        let exported_sources = src_val["sources"].as_array().unwrap();
        assert!(exported_sources.iter().any(|s| s["name"] == "Jazz FM"));
        assert!(exported_sources.iter().any(|s| s["name"] == "Daily Pod"));
        assert!(exported_sources.iter().any(|s| s["id"] == "br3_live"));
        assert!(exported_sources
            .iter()
            .any(|s| s["id"] == "nas_default" && s["type"] == "file" && s["path"] == ""));
        assert!(exported_sources
            .iter()
            .any(|s| s["name"] == "Phone Folder" && s["type"] == "file" && s["path"] == ""));
        assert!(!exported_sources.iter().any(|s| s["name"] == "Jazz News"));

        core_b
            .set_fade_settings(FadeSettings {
                crossfade_ms: 900,
                same_source_crossfade_ms: 150,
            })
            .unwrap();
        let src_summary = core_b.import_config_json(sources_json).unwrap();
        assert_eq!(src_summary.sources_created, 3);
        assert_eq!(src_summary.sources_deduplicated, 6);
        assert_eq!(src_summary.contents_created, 0);
        assert_eq!(src_summary.programs_created, 0);
        assert_eq!(src_summary.programs_updated, 0);
        assert_eq!(
            core_b.get_fade_settings().unwrap(),
            FadeSettings {
                crossfade_ms: 900,
                same_source_crossfade_ms: 150,
            }
        );
        assert_eq!(core_b.list_programs().unwrap().programs.len(), 1);

        // Scoped per-program export via RadioCore facade
        let scoped_json = core_a.export_config_json(Some(focus.id)).unwrap();
        let scoped_val: serde_json::Value = serde_json::from_str(&scoped_json).unwrap();
        assert!(scoped_val.get("active_program_name").is_none());
        assert!(scoped_val.get("settings").is_none());
        assert_eq!(scoped_val["programs"].as_array().unwrap().len(), 1);
        let scoped_sources = scoped_val["sources"].as_array().unwrap();
        assert_eq!(scoped_sources.len(), 1);
        assert_eq!(scoped_sources[0]["name"], "Jazz FM");
        let scoped_contents = scoped_val["contents"].as_array().unwrap();
        assert_eq!(scoped_contents.len(), 1);
        assert_eq!(scoped_contents[0]["name"], "Jazz News");

        let scoped_summary = core_b.import_config_json(scoped_json).unwrap();
        assert_eq!(scoped_summary.programs_created, 1);
        assert_eq!(scoped_summary.contents_created, 1);
        assert_eq!(scoped_summary.sources_created, 0);
        assert_eq!(
            core_b.get_fade_settings().unwrap(),
            FadeSettings {
                crossfade_ms: 900,
                same_source_crossfade_ms: 150,
            }
        );

        let _ = std::fs::remove_file(path_a);
        let _ = std::fs::remove_file(path_b);
    }

    #[test]
    fn manual_queue_fifo_limit_removal_and_playback_resolution() {
        let (path, core) = temp_core("manual_queue");
        let files = HashMap::from([(
            "nas_default".into(),
            vec!["bg1.mp3".into(), "bg2.mp3".into(), "m1.mp3".into()],
        )]);
        let durations = HashMap::from([
            ("bg1.mp3".into(), 180.0),
            ("bg2.mp3".into(), 180.0),
            ("m1.mp3".into(), 120.0),
        ]);

        // Enqueue 4 songs + 1 podcast episode = 5 (max)
        let mut ids = Vec::new();
        for idx in 1..=4 {
            let e = core
                .enqueue_manual_item(ManualQueueInput {
                    source_id: "nas_default".into(),
                    file_path: Some(format!("m{idx}.mp3")),
                    episode: None,
                    duration_sec: Some(120.0),
                })
                .unwrap();
            ids.push(e.id);
        }
        let pod_ep = EpisodeInfo {
            guid: "ep-manual".into(),
            title: "Manual Episode".into(),
            url: "https://example.com/ep.mp3".into(),
            published_at: None,
            duration_sec: Some(600.0),
        };
        let e5 = core
            .enqueue_manual_item(ManualQueueInput {
                source_id: "ard_0630".into(),
                file_path: None,
                episode: Some(pod_ep),
                duration_sec: Some(600.0),
            })
            .unwrap();
        ids.push(e5.id);
        assert_eq!(core.list_manual_queue().unwrap().len(), 5);

        // 6th item rejected with manual_queue_full without losing existing 5
        let err = core
            .enqueue_manual_item(ManualQueueInput {
                source_id: "nas_default".into(),
                file_path: Some("m6.mp3".into()),
                episode: None,
                duration_sec: None,
            })
            .unwrap_err();
        assert!(format!("{err:?}").contains("manual_queue_full"));
        assert_eq!(core.list_manual_queue().unwrap().len(), 5);

        // Reshuffle must NOT delete manual entries
        core.reshuffle_upcoming(None, None, None).unwrap();
        assert_eq!(core.list_manual_queue().unwrap().len(), 5);

        // Remove entry #2 only -> 4 remain in exact order
        assert!(core.remove_manual_item(ids[1].clone()).unwrap());
        let after_rm = core.list_manual_queue().unwrap();
        assert_eq!(after_rm.len(), 4);
        assert_eq!(after_rm[0].file_path.as_deref(), Some("m1.mp3"));
        assert_eq!(after_rm[1].file_path.as_deref(), Some("m3.mp3"));
        assert_eq!(after_rm[3].source_type, SourceType::Podcast);

        // Projection lists all 4 manual items first
        let proj = core
            .project_upcoming_items(
                "2026-04-06T08:00:00+02:00".into(),
                6,
                files.clone(),
                HashMap::new(),
                durations.clone(),
                None,
            )
            .unwrap();
        assert_eq!(proj.manual_queue_count, 4);
        assert!(proj.items[0].is_manual);
        assert_eq!(proj.items[0].file_path.as_deref(), Some("m1.mp3"));
        assert!(proj.items[3].is_manual);
        assert!(!proj.items[4].is_manual);

        // Active manual item must not be interrupted by schedule switch
        assert!(!core
            .needs_schedule_switch(
                "standardprogramm".into(),
                None,
                None,
                Some("nas_default".into()),
                true,
                "2026-04-06T08:00:00+02:00".into(),
            )
            .unwrap());

        // Pop first manual item via resolve_next_item -> 3 remain
        let first = core
            .resolve_next_item(
                "2026-04-06T08:00:00+02:00".into(),
                files,
                HashMap::new(),
                durations,
                HashMap::new(),
            )
            .unwrap()
            .item
            .unwrap();
        assert!(first.is_manual);
        assert_eq!(first.file_path.as_deref(), Some("m1.mp3"));
        assert_eq!(core.list_manual_queue().unwrap().len(), 3);

        // Invalid paths and non-http URLs must be rejected
        assert!(core
            .enqueue_manual_item(ManualQueueInput {
                source_id: "nas_default".into(),
                file_path: Some("../secret.mp3".into()),
                episode: None,
                duration_sec: None,
            })
            .is_err());
        assert!(core
            .enqueue_manual_item(ManualQueueInput {
                source_id: "nas_default".into(),
                file_path: Some("/abs/track.mp3".into()),
                episode: None,
                duration_sec: None,
            })
            .is_err());
        assert!(core
            .enqueue_manual_item(ManualQueueInput {
                source_id: "podcast_0630".into(),
                file_path: None,
                episode: Some(EpisodeInfo {
                    guid: "g_bad".into(),
                    title: "Bad".into(),
                    url: "file:///etc/passwd".into(),
                    published_at: None,
                    duration_sec: None,
                }),
                duration_sec: None,
            })
            .is_err());

        let _ = std::fs::remove_file(path);
    }

    #[test]
    fn in_memory_manual_queue_accessors_and_delete_program_cleanup() {
        let (path, core) = temp_core("manual_for");
        let p2 = core
            .create_program(ProgramCreateInput {
                name: "Second".into(),
                source_ids: vec!["nas_default".into()],
                crossfade_ms: 500,
            })
            .unwrap();
        core.set_active_program_id(p2.id.clone()).unwrap();

        assert!(!core.has_manual_queue_for(p2.id.clone()));
        assert_eq!(core.manual_queue_count_for(p2.id.clone()), 0);
        assert!(core.peek_manual_queue_for(p2.id.clone()).is_none());

        let added = core
            .enqueue_manual_item(ManualQueueInput {
                source_id: "nas_default".into(),
                file_path: Some("first.mp3".into()),
                episode: None,
                duration_sec: Some(120.0),
            })
            .unwrap();
        assert!(core.has_manual_queue_for(p2.id.clone()));
        assert_eq!(core.manual_queue_count_for(p2.id.clone()), 1);
        assert_eq!(
            core.peek_manual_queue_for(p2.id.clone()).map(|e| e.id),
            Some(added.id)
        );
        assert!(!core.has_manual_queue_for("standardprogramm".into()));
        assert_eq!(core.manual_queue_count_for("unknown".into()), 0);
        assert!(core
            .peek_manual_queue_for("standardprogramm".into())
            .is_none());

        core.mark_slot_completed(
            p2.id.clone(),
            "slot_1".into(),
            "2026-04-06T08:00:00+02:00".into(),
        );
        core.delete_program(p2.id.clone()).unwrap();

        let rt = core.runtime.lock().unwrap();
        assert!(!rt.manual_queue.contains_key(&p2.id));
        assert!(!rt.skipped_slots.contains_key(&p2.id));
        drop(rt);

        let _ = std::fs::remove_file(path);
    }

    #[test]
    fn rating_levels_bulk_unrated_and_play_stats_work() {
        let (path, core) = temp_core("bulk_rate");
        let now = "2026-12-01T12:00:00+00:00".to_string();

        let l3 = core
            .set_vote_level_at(
                "a/liked.mp3".into(),
                Some("nas_default".into()),
                3,
                now.clone(),
            )
            .unwrap();
        assert_eq!(l3.vote, 1);
        assert_eq!(l3.like_count, 3);
        assert!((l3.effective_weight - 3.5).abs() < 1e-9);

        core.set_vote_level_at(
            "a/disliked.mp3".into(),
            Some("nas_default".into()),
            -1,
            now.clone(),
        )
        .unwrap();
        core.set_vote_level_at(
            "a/neutral.mp3".into(),
            Some("nas_default".into()),
            0,
            now.clone(),
        )
        .unwrap();

        assert!(core
            .rate_unrated_files_at(vec!["a/new.mp3".into()], None, 0, now.clone())
            .is_err());
        assert!(core
            .set_vote_level_at("a/new.mp3".into(), None, 5, now.clone())
            .is_err());

        let bulk = core
            .rate_unrated_files_at(
                vec![
                    "a/liked.mp3".into(),
                    "a/disliked.mp3".into(),
                    "a/neutral.mp3".into(),
                    "a/new.mp3".into(),
                    "a/new.mp3".into(),
                ],
                Some("nas_default".into()),
                2,
                now,
            )
            .unwrap();
        assert_eq!(bulk.rated_count, 2);
        assert_eq!(bulk.skipped_count, 2);
        assert_eq!(
            core.get_vote_state("a/liked.mp3".into())
                .unwrap()
                .like_count,
            3
        );
        assert_eq!(
            core.get_vote_state("a/disliked.mp3".into()).unwrap().vote,
            -1
        );
        assert_eq!(
            core.get_vote_state("a/neutral.mp3".into())
                .unwrap()
                .like_count,
            2
        );
        assert_eq!(
            core.get_vote_state("a/new.mp3".into()).unwrap().like_count,
            2
        );

        let p2 = core
            .create_program(ProgramCreateInput {
                name: "P2".into(),
                source_ids: vec!["nas_default".into()],
                crossfade_ms: 500,
            })
            .unwrap();
        core.increment_music_play(
            "standardprogramm".into(),
            Some("nas_default".into()),
            "a/new.mp3".into(),
        )
        .unwrap();
        core.increment_music_play(p2.id, Some("nas_default".into()), "a/new.mp3".into())
            .unwrap();
        let st = core.get_music_play_stats("a/new.mp3".into()).unwrap();
        assert_eq!(st.total_play_count, 2);
        assert!(st.last_played_at.is_some());
        let list = core.list_music_play_stats().unwrap();
        assert_eq!(list.len(), 1);
        assert_eq!(list[0].total_play_count, 2);
        let empty = core.get_music_play_stats("missing.mp3".into()).unwrap();
        assert_eq!(empty.total_play_count, 0);
        assert!(empty.last_played_at.is_none());

        let _ = std::fs::remove_file(path);
    }

    #[test]
    fn rate_folder_files_overwrite_rerates_and_clears() {
        let (path, core) = temp_core("rate_folder_overwrite");
        let now = "2026-12-20T10:00:00+00:00".to_string();

        core.set_vote_level_at(
            "a/liked.mp3".into(),
            Some("nas_default".into()),
            3,
            now.clone(),
        )
        .unwrap();
        core.set_vote_level_at(
            "a/disliked.mp3".into(),
            Some("nas_default".into()),
            -1,
            now.clone(),
        )
        .unwrap();

        let paths = vec![
            "a/liked.mp3".to_string(),
            "a/disliked.mp3".to_string(),
            "a/new.mp3".to_string(),
        ];

        assert!(core
            .rate_folder_files_at(
                paths.clone(),
                Some("nas_default".into()),
                0,
                false,
                now.clone()
            )
            .is_err());

        let unrated = core
            .rate_folder_files_at(
                paths.clone(),
                Some("nas_default".into()),
                2,
                false,
                now.clone(),
            )
            .unwrap();
        assert_eq!(unrated.rated_count, 1);
        assert_eq!(unrated.skipped_count, 2);

        let overwrite = core
            .rate_folder_files_at(
                paths.clone(),
                Some("nas_default".into()),
                4,
                true,
                now.clone(),
            )
            .unwrap();
        assert_eq!(overwrite.rated_count, 3);
        assert_eq!(overwrite.skipped_count, 0);
        for p in &paths {
            let st = core.get_vote_state(p.clone()).unwrap();
            assert_eq!(st.vote, 1);
            assert_eq!(st.like_count, 4);
        }

        let cleared = core
            .rate_folder_files_at(paths.clone(), Some("nas_default".into()), 0, true, now)
            .unwrap();
        assert_eq!(cleared.rated_count, 3);
        assert_eq!(cleared.skipped_count, 0);
        for p in &paths {
            let st = core.get_vote_state(p.clone()).unwrap();
            assert_eq!(st.vote, 0);
            assert_eq!(st.like_count, 0);
            assert!((st.effective_weight - 1.0).abs() < 1e-6);
        }

        let _ = std::fs::remove_file(path);
    }

    #[test]
    fn consumed_slot_sources_chain_and_suppress_empty_note() {
        use crate::models::{PodcastAgeFilter, PodcastFillMode, PodcastOrder, SourceInput};
        let (path, core) = temp_core("consumed_chain");
        let pod2 = core
            .create_source(SourceInput {
                name: "Sketch".into(),
                source_type: SourceType::Podcast,
                url: Some("https://example.com/sketch.rss".into()),
                path: None,
                podcast_order: PodcastOrder::NewestFirst,
                podcast_age_filter: PodcastAgeFilter::All,
                parent_source_id: None,
                content_config: None,
            })
            .unwrap();
        core.update_program(
            "standardprogramm".into(),
            ProgramUpdateInput {
                name: "Standardprogramm".into(),
                source_ids: vec!["br3_live".into()],
                crossfade_ms: 500,
                slots: vec![ProgramSlotInput {
                    id: Some("s_chain".into()),
                    name: "Chain".into(),
                    enabled: true,
                    selection_mode: SelectionMode::Queue,
                    start_minute: 8 * 60,
                    end_minute: 8 * 60 + 15,
                    repeat_hourly: false,
                    repeat_until_minute: None,
                    weekdays: vec![0, 1, 2, 3, 4, 5, 6],
                    soft_end: true,
                    source_fill_modes: HashMap::from([
                        ("ard_0630".into(), PodcastFillMode::NextSource),
                        (pod2.id.clone(), PodcastFillMode::NextSource),
                    ]),
                    sort_order: 0,
                    source_ids: vec!["ard_0630".into(), pod2.id.clone()],
                }],
            },
        )
        .unwrap();
        let eps = HashMap::from([
            (
                "ard_0630".into(),
                vec![EpisodeInfo {
                    guid: "n1".into(),
                    title: "News".into(),
                    url: "https://example.com/n1.mp3".into(),
                    published_at: Some("2026-04-06T07:50:00+02:00".into()),
                    duration_sec: Some(120.0),
                }],
            ),
            (
                pod2.id.clone(),
                vec![EpisodeInfo {
                    guid: "k1".into(),
                    title: "Sketch".into(),
                    url: "https://example.com/k1.mp3".into(),
                    published_at: Some("2026-04-06T07:55:00+02:00".into()),
                    duration_sec: Some(300.0),
                }],
            ),
        ]);
        let now = "2026-04-06T08:00:00+02:00".to_string();
        let d1 = core
            .resolve_next_item(
                now.clone(),
                HashMap::new(),
                eps.clone(),
                HashMap::new(),
                HashMap::new(),
            )
            .unwrap();
        assert_eq!(d1.item.as_ref().unwrap().source.id, "ard_0630");
        core.mark_slot_source_consumed(
            "standardprogramm".into(),
            "s_chain".into(),
            now.clone(),
            "ard_0630".into(),
        );
        let d2 = core
            .resolve_next_item(
                "2026-04-06T08:02:00+02:00".into(),
                HashMap::new(),
                eps.clone(),
                HashMap::new(),
                HashMap::new(),
            )
            .unwrap();
        assert_eq!(d2.item.as_ref().unwrap().source.id, pod2.id);
        core.mark_slot_source_consumed("standardprogramm".into(), "s_chain".into(), now, pod2.id);
        let d3 = core
            .resolve_next_item(
                "2026-04-06T08:07:00+02:00".into(),
                HashMap::new(),
                eps,
                HashMap::new(),
                HashMap::new(),
            )
            .unwrap();
        assert_eq!(d3.item.as_ref().unwrap().source.id, "br3_live");
        assert!(d3.completed_slot_key.is_some());
        assert_eq!(d3.status_note_code, None);
        let _ = std::fs::remove_file(path);
    }
}
