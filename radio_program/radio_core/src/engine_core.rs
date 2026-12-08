use std::collections::{HashMap, HashSet};
use std::path::Path;
use std::sync::{Arc, Mutex};

use crate::db::RadioDb;
use crate::error::CoreError;
use crate::models::{
    ActiveSnapshot, EpisodeInfo, FileMetadataRow, NextPlayDecision,
    PlaybackItem, ProgramCreateInput, ProgramDetail, ProgramHistory,
    ProgramUpdateInput, ProgramsList, ProjectionData, ProjectionResult,
    SlotCandidate, SlotInstanceKey, SlotMatch, Source, SourceInput, SourceType,
};
use crate::projector::project_upcoming_inner;
use crate::projector_time::{count_future_skipped_set, remove_future_skipped_set};
use crate::scheduler::{active_slot_matches_at, filter_episodes_at, parse_dt};
use crate::selector::TrackQueueManager;

const DEFAULT_OVERRUN_CAP_SEC: f64 = 1800.0;

#[derive(Default)]
struct RuntimeState {
    skipped_slots: HashMap<String, HashSet<(String, String)>>,
    failed_sources: HashSet<String>,
}

fn file_stem(file_path: &str) -> String {
    Path::new(file_path)
        .file_stem()
        .and_then(|s| s.to_str())
        .unwrap_or(file_path)
        .to_string()
}

fn source_map(db: &RadioDb) -> Result<HashMap<String, Source>, CoreError> {
    let list = db.list_sources()?;
    Ok(list.into_iter().map(|s| (s.id.clone(), s)).collect())
}

#[derive(uniffi::Object)]
pub struct RadioCore {
    db: Arc<RadioDb>,
    picker: Arc<TrackQueueManager>,
    runtime: Mutex<RuntimeState>,
}

impl RadioCore {
    fn build_item_for_candidate(
        &self,
        program_id: &str,
        cand: &SlotCandidate,
        slot_match: Option<SlotMatch>,
        on_fallback: bool,
        files_by_source: &HashMap<String, Vec<String>>,
        durations: &HashMap<String, f64>,
    ) -> Result<PlaybackItem, (&'static str, String)> {
        match cand.source.source_type {
            SourceType::File => {
                let files = files_by_source
                    .get(&cand.source.id)
                    .cloned()
                    .unwrap_or_default();
                let Some(chosen) = self.picker.pick_next(
                    program_id.to_string(),
                    cand.source.id.clone(),
                    files,
                ) else {
                    return Err(("nas_empty", cand.source.name.clone()));
                };
                let title = file_stem(&chosen);
                let dur = durations.get(&chosen).copied();
                Ok(PlaybackItem {
                    source: cand.source.clone(),
                    media_target: chosen.clone(),
                    is_http: false,
                    title,
                    file_path: Some(chosen),
                    episode: None,
                    slot_match,
                    on_fallback,
                    duration_sec: dur,
                })
            }
            SourceType::Podcast => {
                let Some(ep) = cand.episode.clone() else {
                    return Err(("no_eligible_episodes", cand.source.name.clone()));
                };
                let title = format!("{} - {}", cand.source.name, ep.title);
                let dur = ep.duration_sec;
                Ok(PlaybackItem {
                    source: cand.source.clone(),
                    media_target: ep.url.clone(),
                    is_http: true,
                    title,
                    file_path: None,
                    episode: Some(ep),
                    slot_match,
                    on_fallback,
                    duration_sec: dur,
                })
            }
            SourceType::Radio => {
                let url = cand
                    .source
                    .url
                    .as_deref()
                    .unwrap_or("")
                    .trim()
                    .to_string();
                if url.is_empty() {
                    return Err(("source_no_url", cand.source.name.clone()));
                }
                Ok(PlaybackItem {
                    source: cand.source.clone(),
                    media_target: url,
                    is_http: true,
                    title: cand.source.name.clone(),
                    file_path: None,
                    episode: None,
                    slot_match,
                    on_fallback,
                    duration_sec: None,
                })
            }
        }
    }

    #[allow(clippy::too_many_arguments)]
    fn resolve_standalone_source(
        &self,
        program_id: &str,
        source_id: &str,
        on_fallback: bool,
        slot_match: Option<SlotMatch>,
        now_dt: chrono::DateTime<chrono::FixedOffset>,
        sources: &HashMap<String, Source>,
        files_by_source: &HashMap<String, Vec<String>>,
        episodes_by_source: &HashMap<String, Vec<EpisodeInfo>>,
        durations: &HashMap<String, f64>,
        source_errors: &HashMap<String, String>,
    ) -> NextPlayDecision {
        let Some(source) = sources.get(source_id) else {
            return NextPlayDecision {
                item: None,
                completed_slot_key: None,
                status_note_code: None,
                error_code: Some("source_not_found".to_string()),
                error_detail: Some(source_id.to_string()),
            };
        };
        if let Some(err_detail) = source_errors.get(source_id) {
            return NextPlayDecision {
                item: None,
                completed_slot_key: None,
                status_note_code: None,
                error_code: Some("rss_fetch_failed".to_string()),
                error_detail: Some(err_detail.clone()),
            };
        }
        let cand = match source.source_type {
            SourceType::Podcast => {
                let played: HashSet<String> = self
                    .db
                    .get_played_guids(program_id.to_string(), source.id.clone())
                    .unwrap_or_default()
                    .into_iter()
                    .collect();
                let raw_eps = episodes_by_source
                    .get(&source.id)
                    .map(Vec::as_slice)
                    .unwrap_or(&[]);
                let eligible = filter_episodes_at(
                    raw_eps,
                    &source.podcast_age_filter,
                    &source.podcast_order,
                    &played,
                    now_dt,
                );
                let Some(top) = eligible.into_iter().next() else {
                    return NextPlayDecision {
                        item: None,
                        completed_slot_key: None,
                        status_note_code: Some("no_eligible_episodes".to_string()),
                        error_code: None,
                        error_detail: None,
                    };
                };
                SlotCandidate {
                    source: source.clone(),
                    playable: true,
                    episode: Some(top),
                }
            }
            _ => SlotCandidate {
                source: source.clone(),
                playable: true,
                episode: None,
            },
        };
        match self.build_item_for_candidate(
            program_id,
            &cand,
            slot_match,
            on_fallback,
            files_by_source,
            durations,
        ) {
            Ok(item) => NextPlayDecision {
                item: Some(item),
                completed_slot_key: None,
                status_note_code: None,
                error_code: None,
                error_detail: None,
            },
            Err((code, detail)) => NextPlayDecision {
                item: None,
                completed_slot_key: None,
                status_note_code: None,
                error_code: Some(code.to_string()),
                error_detail: Some(detail),
            },
        }
    }

    #[allow(clippy::too_many_arguments)]
    fn resolve_default_or_fallback_inner(
        &self,
        program: &ProgramDetail,
        failed: &HashSet<String>,
        now_dt: chrono::DateTime<chrono::FixedOffset>,
        sources: &HashMap<String, Source>,
        files_by_source: &HashMap<String, Vec<String>>,
        episodes_by_source: &HashMap<String, Vec<EpisodeInfo>>,
        durations: &HashMap<String, f64>,
        source_errors: &HashMap<String, String>,
    ) -> NextPlayDecision {
        if !failed.contains(&program.default_source_id) {
            let def_out = self.resolve_standalone_source(
                &program.id,
                &program.default_source_id,
                false,
                None,
                now_dt,
                sources,
                files_by_source,
                episodes_by_source,
                durations,
                source_errors,
            );
            if def_out.item.is_some() {
                return def_out;
            }
            let fb_out = self.resolve_standalone_source(
                &program.id,
                &program.fallback_source_id,
                true,
                None,
                now_dt,
                sources,
                files_by_source,
                episodes_by_source,
                durations,
                source_errors,
            );
            return NextPlayDecision {
                item: fb_out.item,
                completed_slot_key: None,
                status_note_code: def_out.status_note_code.or(fb_out.status_note_code),
                error_code: def_out.error_code.or(fb_out.error_code),
                error_detail: def_out.error_detail.or(fb_out.error_detail),
            };
        }
        self.resolve_standalone_source(
            &program.id,
            &program.fallback_source_id,
            true,
            None,
            now_dt,
            sources,
            files_by_source,
            episodes_by_source,
            durations,
            source_errors,
        )
    }
}

#[uniffi::export]
impl RadioCore {
    #[uniffi::constructor]
    pub fn open(db_path: String, seed: Option<u64>) -> Result<Self, CoreError> {
        let db = Arc::new(RadioDb::open_internal(&db_path)?);
        let picker = Arc::new(TrackQueueManager::new(seed));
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

    // --- Settings, Sources & Programs shortcuts for ergonomics on Android ---

    pub fn get_language(&self) -> Result<String, CoreError> {
        self.db.get_language()
    }

    pub fn set_language(&self, language: String) -> Result<String, CoreError> {
        self.db.set_language(language)
    }

    pub fn list_sources(&self) -> Result<Vec<Source>, CoreError> {
        self.db.list_sources()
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

    pub fn set_active_program_id(
        &self,
        program_id: String,
    ) -> Result<ProgramDetail, CoreError> {
        let prog = self.db.set_active_program_id(program_id)?;
        self.on_program_changed();
        Ok(prog)
    }

    pub fn create_program(
        &self,
        input: ProgramCreateInput,
    ) -> Result<ProgramDetail, CoreError> {
        self.db.create_program(input)
    }

    pub fn update_program(
        &self,
        program_id: String,
        input: ProgramUpdateInput,
    ) -> Result<ProgramDetail, CoreError> {
        let prog = self.db.update_program(program_id.clone(), input)?;
        self.picker.clear_slot_choices(program_id, None, None);
        Ok(prog)
    }

    pub fn delete_program(&self, program_id: String) -> Result<bool, CoreError> {
        let switched = self.db.delete_program(program_id.clone())?;
        self.picker.clear_slot_choices(program_id, None, None);
        if switched {
            self.on_program_changed();
        }
        Ok(switched)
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
        self.db.increment_music_play(program_id, source_id, file_path)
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

    pub fn upsert_vote(
        &self,
        program_id: String,
        file_path: String,
        source_id: Option<String>,
        vote: i32,
    ) -> Result<(), CoreError> {
        self.db.upsert_vote(program_id, file_path, source_id, vote)
    }

    pub fn get_vote(
        &self,
        program_id: String,
        file_path: String,
    ) -> Result<i32, CoreError> {
        self.db.get_vote(program_id, file_path)
    }

    pub fn get_program_history(
        &self,
        program_id: String,
    ) -> Result<ProgramHistory, CoreError> {
        self.db.get_program_history(program_id)
    }

    pub fn get_file_metadata_many(
        &self,
        file_paths: Vec<String>,
    ) -> Result<HashMap<String, FileMetadataRow>, CoreError> {
        self.db.get_file_metadata_many(file_paths)
    }

    pub fn upsert_file_metadata_many(
        &self,
        rows: Vec<FileMetadataRow>,
    ) -> Result<(), CoreError> {
        self.db.upsert_file_metadata_many(rows)
    }

    // --- Runtime playback planning & interactive upcoming ---

    pub fn on_program_changed(&self) {
        let mut rt = self.runtime.lock().unwrap();
        rt.failed_sources.clear();
        self.picker.clear_all_slot_choices();
    }

    pub fn mark_source_failed(&self, source_id: String) {
        self.runtime.lock().unwrap().failed_sources.insert(source_id);
    }

    pub fn clear_failed_sources(&self) {
        self.runtime.lock().unwrap().failed_sources.clear();
    }

    pub fn mark_slot_completed(
        &self,
        program_id: String,
        slot_id: String,
        window_start: String,
    ) {
        self.runtime
            .lock()
            .unwrap()
            .skipped_slots
            .entry(program_id)
            .or_default()
            .insert((slot_id, window_start));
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
        let entry = rt.skipped_slots.entry(program_id).or_default();
        entry.insert((active_slot_id, active_window_start));
        if let Some(now) = parse_dt(&now_iso) {
            let overlapping = active_slot_matches_at(&program.slots, now, entry);
            for m in overlapping {
                entry.insert((m.slot.id, m.window_start));
            }
        }
        Ok(())
    }

    pub fn needs_schedule_switch(
        &self,
        program_id: String,
        active_slot_id: Option<String>,
        active_window_start: Option<String>,
        now_iso: String,
    ) -> Result<bool, CoreError> {
        let program = self.db.get_program(program_id.clone())?;
        let Some(now) = parse_dt(&now_iso) else {
            return Ok(false);
        };
        let rt = self.runtime.lock().unwrap();
        let empty = HashSet::new();
        let skipped = rt.skipped_slots.get(&program_id).unwrap_or(&empty);
        let matches = active_slot_matches_at(&program.slots, now, skipped);
        let top_key = matches
            .first()
            .map(|m| (m.slot.id.clone(), m.window_start.clone()));
        let cur_key = active_slot_id.zip(active_window_start);
        Ok(top_key != cur_key)
    }

    #[allow(clippy::too_many_arguments)]
    pub fn resolve_next_item(
        &self,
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
        let (skipped, mut failed) = {
            let rt = self.runtime.lock().unwrap();
            (
                rt.skipped_slots
                    .get(&program.id)
                    .cloned()
                    .unwrap_or_default(),
                rt.failed_sources.clone(),
            )
        };

        let matches = active_slot_matches_at(&program.slots, now_dt, &skipped);
        if let Some(m) = matches.into_iter().next() {
            let mut candidates: Vec<SlotCandidate> = Vec::new();
            let mut had_error = false;
            let mut err_code: Option<String> = None;
            let mut err_detail: Option<String> = None;

            for sid in &m.slot.source_ids {
                if failed.contains(sid) {
                    had_error = true;
                    continue;
                }
                let Some(src) = sources.get(sid) else {
                    had_error = true;
                    err_code = Some("source_not_found".to_string());
                    continue;
                };
                if let Some(detail) = source_errors.get(sid) {
                    had_error = true;
                    err_code = Some("rss_fetch_failed".to_string());
                    err_detail = Some(detail.clone());
                    continue;
                }
                match src.source_type {
                    SourceType::Podcast => {
                        let played: HashSet<String> = self
                            .db
                            .get_played_guids(program.id.clone(), src.id.clone())
                            .unwrap_or_default()
                            .into_iter()
                            .collect();
                        let raw_eps = episodes_by_source
                            .get(&src.id)
                            .map(Vec::as_slice)
                            .unwrap_or(&[]);
                        let eligible = filter_episodes_at(
                            raw_eps,
                            &src.podcast_age_filter,
                            &src.podcast_order,
                            &played,
                            now_dt,
                        );
                        if let Some(top) = eligible.into_iter().next() {
                            candidates.push(SlotCandidate {
                                source: src.clone(),
                                playable: true,
                                episode: Some(top),
                            });
                        }
                    }
                    SourceType::File => {
                        let files = files_by_source
                            .get(&src.id)
                            .map(Vec::as_slice)
                            .unwrap_or(&[]);
                        if files.is_empty() {
                            had_error = true;
                            err_code = Some("nas_empty".to_string());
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
                        candidates.push(SlotCandidate {
                            source: src.clone(),
                            playable: true,
                            episode: None,
                        });
                    }
                }
            }

            let mut remaining = candidates;
            while let Some(chosen) = self.picker.choose_slot_candidate(
                program.id.clone(),
                m.clone(),
                remaining.clone(),
            ) {
                match self.build_item_for_candidate(
                    &program.id,
                    &chosen,
                    Some(m.clone()),
                    false,
                    &files_by_source,
                    &durations,
                ) {
                    Ok(item) => {
                        return Ok(NextPlayDecision {
                            item: Some(item),
                            completed_slot_key: None,
                            status_note_code: None,
                            error_code: None,
                            error_detail: None,
                        });
                    }
                    Err((code, detail)) => {
                        had_error = true;
                        err_code = Some(code.to_string());
                        err_detail = Some(detail);
                        failed.insert(chosen.source.id.clone());
                        remaining.retain(|c| c.source.id != chosen.source.id);
                    }
                }
            }

            if !had_error {
                let key = SlotInstanceKey {
                    slot_id: m.slot.id.clone(),
                    window_start: m.window_start.clone(),
                };
                self.mark_slot_completed(
                    program.id.clone(),
                    key.slot_id.clone(),
                    key.window_start.clone(),
                );
                let mut def = self.resolve_default_or_fallback_inner(
                    &program,
                    &HashSet::new(),
                    now_dt,
                    &sources,
                    &files_by_source,
                    &episodes_by_source,
                    &durations,
                    &source_errors,
                );
                def.completed_slot_key = Some(key);
                def.status_note_code = Some("no_eligible_episodes".to_string());
                return Ok(def);
            }

            let fb = self.resolve_standalone_source(
                &program.id,
                &program.fallback_source_id,
                true,
                None,
                now_dt,
                &sources,
                &files_by_source,
                &episodes_by_source,
                &durations,
                &source_errors,
            );
            return Ok(NextPlayDecision {
                item: fb.item,
                completed_slot_key: None,
                status_note_code: fb.status_note_code,
                error_code: err_code.or(fb.error_code),
                error_detail: err_detail.or(fb.error_detail),
            });
        }

        Ok(self.resolve_default_or_fallback_inner(
            &program,
            &failed,
            now_dt,
            &sources,
            &files_by_source,
            &episodes_by_source,
            &durations,
            &source_errors,
        ))
    }

    #[allow(clippy::too_many_arguments)]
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
        Ok(self.resolve_standalone_source(
            &program.id,
            &source_id,
            on_fallback,
            slot_match,
            now_dt,
            &sources,
            &files_by_source,
            &episodes_by_source,
            &durations,
            &source_errors,
        ))
    }

    #[allow(clippy::too_many_arguments)]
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
        for (sid, files) in &files_by_source {
            let peeked = self.picker.peek(
                program.id.clone(),
                sid.clone(),
                files.clone(),
                need as u32,
            );
            peeked_decks.insert(sid.clone(), peeked);
        }
        let mut played_guids = HashMap::new();
        for src in sources.values() {
            if src.source_type == SourceType::Podcast {
                let guids = self
                    .db
                    .get_played_guids(program.id.clone(), src.id.clone())
                    .unwrap_or_default();
                played_guids.insert(src.id.clone(), guids);
            }
        }
        let data = ProjectionData {
            sources,
            peeked_decks,
            durations,
            episodes_by_source,
            played_guids,
        };
        let skipped = {
            let rt = self.runtime.lock().unwrap();
            rt.skipped_slots
                .get(&program.id)
                .cloned()
                .unwrap_or_default()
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
            program.id,
            source_id,
            files,
            file_path,
            from_index,
            to_index,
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
        Ok(self.picker.remove_item(
            program.id,
            source_id,
            files,
            file_path,
            deck_index,
        ))
    }

    pub fn reshuffle_upcoming(
        &self,
        source_id: Option<String>,
        keep_slot_id: Option<String>,
        keep_slot_start: Option<String>,
    ) -> Result<(), CoreError> {
        let program = self.db.get_active_program()?;
        self.picker.reshuffle(
            program.id,
            source_id,
            keep_slot_id,
            keep_slot_start,
        );
        Ok(())
    }

    pub fn skip_future_slot(
        &self,
        slot_id: String,
        window_start: String,
    ) -> Result<(), CoreError> {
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
}

#[cfg(test)]
mod tests {
    use super::*;
    use uuid::Uuid;

    #[test]
    fn resolves_default_podcast_and_projection() {
        let path = std::env::temp_dir()
            .join(format!("radio_core_engine_{}.db", Uuid::new_v4()));
        let core =
            RadioCore::open(path.to_string_lossy().to_string(), Some(42)).unwrap();

        let files = HashMap::from([(
            "nas_default".to_string(),
            vec!["a.mp3".to_string(), "b.mp3".to_string(), "c.mp3".to_string()],
        )]);
        let durations = HashMap::from([
            ("a.mp3".to_string(), 180.0),
            ("b.mp3".to_string(), 200.0),
            ("c.mp3".to_string(), 210.0),
        ]);

        let proj = core
            .project_upcoming_items(
                "2026-04-06T08:00:00+02:00".to_string(),
                5,
                files.clone(),
                HashMap::new(),
                durations.clone(),
                None,
            )
            .unwrap();
        assert_eq!(proj.items.len(), 5);
        assert!(proj.items[0].can_reorder);

        let dec = core
            .resolve_next_item(
                "2026-04-06T08:00:00+02:00".to_string(),
                files,
                HashMap::new(),
                durations,
                HashMap::new(),
            )
            .unwrap();
        let item = dec.item.unwrap();
        assert_eq!(item.source.id, "nas_default");
        assert!(!item.is_http);
        assert_eq!(item.file_path.as_deref(), proj.items[0].file_path.as_deref());

        let _ = std::fs::remove_file(path);
    }
}
