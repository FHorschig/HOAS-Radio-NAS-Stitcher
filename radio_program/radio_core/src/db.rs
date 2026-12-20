use std::collections::{HashMap, HashSet};
use std::path::PathBuf;
use std::sync::{Mutex, MutexGuard};

use rusqlite::{params, Connection, OptionalExtension, TransactionBehavior};
use uuid::Uuid;

use crate::db_history;
use crate::db_podcast_cache;
use crate::db_queries::{
    backfill_fade_settings_in_tx, backfill_program_sources, backfill_seed_urls,
    ensure_sources_exist, fetch_program_detail_conn, fetch_program_sources, fetch_source_conn,
    is_constraint_err, migrate_slot_fill_and_soft_end, migrate_slot_repeat_until,
    migrate_source_content_columns, normalize_program_sources, open_connection,
    replace_program_sources, resolve_and_validate_source_input, row_to_source, seed_if_empty,
    utc_now_iso, validate_slot_input, SOURCE_SELECT_SQL,
};
use crate::db_schema::{DEFAULT_PROGRAM_ID, SCHEMA_SQL};
use crate::error::CoreError;
use crate::models::{
    BulkRatingResult, CachedPodcastEpisode, FadeSettings, FileMetadataRow, MusicPlayStats,
    PodcastCacheKey, PodcastFillMode, ProgramCreateInput, ProgramDetail, ProgramHistory,
    ProgramSummary, ProgramUpdateInput, ProgramsList, Source, SourceInput, TrackVoteState,
};

pub const DEFAULT_CROSSFADE_MS: i32 = 500;
pub const MAX_CROSSFADE_MS: i32 = 5000;

#[derive(uniffi::Object)]
pub struct RadioDb {
    conn: Mutex<Connection>,
}

fn init_schema_conn(conn: &mut Connection) -> Result<(), CoreError> {
    conn.execute_batch("PRAGMA journal_mode=WAL;")?;
    let tx = conn.transaction_with_behavior(TransactionBehavior::Immediate)?;
    tx.execute_batch(SCHEMA_SQL)?;
    migrate_source_content_columns(&tx)?;
    migrate_slot_repeat_until(&tx)?;
    migrate_slot_fill_and_soft_end(&tx)?;
    db_history::migrate_song_votes_global_in_tx(&tx)?;
    let now = utc_now_iso();
    seed_if_empty(&tx, &now)?;
    backfill_seed_urls(&tx, &now)?;
    backfill_program_sources(&tx)?;
    backfill_fade_settings_in_tx(&tx)?;
    tx.commit()?;
    Ok(())
}

fn get_setting_conn(
    conn: &Connection,
    key: &str,
    default_value: &str,
) -> Result<String, CoreError> {
    let val: Option<String> = conn
        .query_row(
            "SELECT value FROM settings WHERE key = ?1",
            params![key],
            |r| r.get(0),
        )
        .optional()?;
    Ok(val.unwrap_or_else(|| default_value.to_string()))
}

fn read_fade_ms_conn(conn: &Connection, key: &str) -> Result<i32, CoreError> {
    let raw = get_setting_conn(conn, key, &DEFAULT_CROSSFADE_MS.to_string())?;
    Ok(raw
        .trim()
        .parse::<i32>()
        .unwrap_or(DEFAULT_CROSSFADE_MS)
        .clamp(0, MAX_CROSSFADE_MS))
}

impl RadioDb {
    pub fn open_internal(db_path: &str) -> Result<Self, CoreError> {
        let path = PathBuf::from(db_path);
        if db_path != ":memory:" {
            if let Some(parent) = path.parent() {
                if !parent.as_os_str().is_empty() {
                    std::fs::create_dir_all(parent).map_err(|e| CoreError::Db {
                        detail: e.to_string(),
                    })?;
                }
            }
        }
        let mut conn = open_connection(&path)?;
        init_schema_conn(&mut conn)?;
        Ok(Self {
            conn: Mutex::new(conn),
        })
    }

    fn lock_conn(&self) -> MutexGuard<'_, Connection> {
        self.conn.lock().unwrap_or_else(|e| e.into_inner())
    }
}

fn validate_program_crossfade(crossfade_ms: i32) -> Result<(), CoreError> {
    if !(0..=MAX_CROSSFADE_MS).contains(&crossfade_ms) {
        return Err(CoreError::validation(
            "invalid_crossfade",
            "crossfade_ms must be in 0..=5000",
        ));
    }
    Ok(())
}

#[uniffi::export]
impl RadioDb {
    #[uniffi::constructor]
    pub fn open(db_path: String) -> Result<Self, CoreError> {
        Self::open_internal(&db_path)
    }

    pub fn get_setting(&self, key: String, default_value: String) -> Result<String, CoreError> {
        let conn = self.lock_conn();
        get_setting_conn(&conn, &key, &default_value)
    }

    pub fn get_fade_settings(&self) -> Result<FadeSettings, CoreError> {
        let conn = self.lock_conn();
        let crossfade_ms = read_fade_ms_conn(&conn, "crossfade_ms")?;
        let same_source_crossfade_ms = read_fade_ms_conn(&conn, "same_source_crossfade_ms")?;
        Ok(FadeSettings {
            crossfade_ms,
            same_source_crossfade_ms,
        })
    }

    pub fn set_fade_settings(&self, settings: FadeSettings) -> Result<FadeSettings, CoreError> {
        if !(0..=MAX_CROSSFADE_MS).contains(&settings.crossfade_ms)
            || !(0..=MAX_CROSSFADE_MS).contains(&settings.same_source_crossfade_ms)
        {
            return Err(CoreError::validation(
                "invalid_crossfade",
                "fade duration must be in 0..=5000",
            ));
        }
        let mut conn = self.lock_conn();
        let tx = conn.transaction()?;
        tx.execute(
            "INSERT OR REPLACE INTO settings (key, value) VALUES ('crossfade_ms', ?1)",
            params![settings.crossfade_ms.to_string()],
        )?;
        tx.execute(
            "INSERT OR REPLACE INTO settings (key, value) VALUES ('same_source_crossfade_ms', ?1)",
            params![settings.same_source_crossfade_ms.to_string()],
        )?;
        tx.commit()?;
        Ok(settings)
    }

    pub fn get_auto_delete_played_episodes(&self) -> Result<bool, CoreError> {
        let conn = self.lock_conn();
        let val = get_setting_conn(&conn, "auto_delete_played_episodes", "0")?;
        Ok(val == "1" || val.eq_ignore_ascii_case("true"))
    }

    pub fn set_auto_delete_played_episodes(&self, enabled: bool) -> Result<bool, CoreError> {
        let conn = self.lock_conn();
        conn.execute(
            "INSERT OR REPLACE INTO settings (key, value) \
             VALUES ('auto_delete_played_episodes', ?1)",
            params![if enabled { "1" } else { "0" }],
        )?;
        Ok(enabled)
    }

    pub fn get_language(&self) -> Result<String, CoreError> {
        let conn = self.lock_conn();
        let val = get_setting_conn(&conn, "language", "de")?;
        Ok(if val == "en" { "en" } else { "de" }.to_string())
    }

    pub fn set_language(&self, language: String) -> Result<String, CoreError> {
        let lang = if language == "en" { "en" } else { "de" }.to_string();
        let conn = self.lock_conn();
        conn.execute(
            "INSERT OR REPLACE INTO settings (key, value) VALUES ('language', ?1)",
            params![lang],
        )?;
        Ok(lang)
    }

    pub fn get_active_program_id(&self) -> Result<String, CoreError> {
        let conn = self.lock_conn();
        get_setting_conn(&conn, "active_program_id", DEFAULT_PROGRAM_ID)
    }

    pub fn set_active_program_id(&self, program_id: String) -> Result<ProgramDetail, CoreError> {
        let conn = self.lock_conn();
        let detail = fetch_program_detail_conn(&conn, &program_id)?
            .ok_or_else(|| CoreError::not_found("program_not_found", &program_id))?;
        conn.execute(
            "INSERT OR REPLACE INTO settings (key, value) VALUES ('active_program_id', ?1)",
            params![program_id],
        )?;
        Ok(detail)
    }

    pub fn list_sources(&self) -> Result<Vec<Source>, CoreError> {
        let conn = self.lock_conn();
        let sql = format!(
            "{SOURCE_SELECT_SQL} ORDER BY (s.parent_source_id IS NOT NULL) ASC, \
             s.created_at ASC, s.name ASC"
        );
        let mut stmt = conn.prepare(&sql)?;
        let rows = stmt.query_map([], row_to_source)?;
        let mut out = Vec::new();
        for item in rows {
            out.push(item?);
        }
        Ok(out)
    }

    pub fn list_root_sources(&self) -> Result<Vec<Source>, CoreError> {
        let conn = self.lock_conn();
        let sql = format!(
            "{SOURCE_SELECT_SQL} WHERE s.parent_source_id IS NULL \
             ORDER BY s.created_at ASC, s.name ASC"
        );
        let mut stmt = conn.prepare(&sql)?;
        let rows = stmt.query_map([], row_to_source)?;
        let mut out = Vec::new();
        for item in rows {
            out.push(item?);
        }
        Ok(out)
    }

    pub fn list_contents(
        &self,
        parent_source_id: Option<String>,
    ) -> Result<Vec<Source>, CoreError> {
        let conn = self.lock_conn();
        let mut out = Vec::new();
        if let Some(pid) = parent_source_id {
            let sql = format!(
                "{SOURCE_SELECT_SQL} WHERE s.parent_source_id = ?1 \
                 ORDER BY s.created_at ASC, s.name ASC"
            );
            let mut stmt = conn.prepare(&sql)?;
            let rows = stmt.query_map(params![pid], row_to_source)?;
            for item in rows {
                out.push(item?);
            }
        } else {
            let sql = format!(
                "{SOURCE_SELECT_SQL} WHERE s.parent_source_id IS NOT NULL \
                 ORDER BY s.created_at ASC, s.name ASC"
            );
            let mut stmt = conn.prepare(&sql)?;
            let rows = stmt.query_map([], row_to_source)?;
            for item in rows {
                out.push(item?);
            }
        }
        Ok(out)
    }

    pub fn get_source(&self, source_id: String) -> Result<Option<Source>, CoreError> {
        let conn = self.lock_conn();
        fetch_source_conn(&conn, &source_id)
    }

    pub fn create_source(&self, input: SourceInput) -> Result<Source, CoreError> {
        let conn = self.lock_conn();
        let norm = resolve_and_validate_source_input(&conn, &input, None)?;
        let id = Uuid::new_v4().to_string();
        let now = utc_now_iso();
        conn.execute(
            "INSERT INTO sources (id, name, type, url, path, podcast_order, \
             podcast_age_filter, parent_source_id, content_config, created_at, updated_at) \
             VALUES (?1, ?2, ?3, ?4, ?5, ?6, ?7, ?8, ?9, ?10, ?11)",
            params![
                id,
                norm.name,
                norm.source_type.as_str(),
                norm.url,
                norm.path,
                norm.podcast_order.as_str(),
                norm.podcast_age_filter.as_str(),
                norm.parent_source_id,
                norm.content_config_json,
                now,
                now
            ],
        )?;
        fetch_source_conn(&conn, &id)?.ok_or_else(|| CoreError::Db {
            detail: "Insert source failed".to_string(),
        })
    }

    pub fn update_source(
        &self,
        source_id: String,
        input: SourceInput,
    ) -> Result<Source, CoreError> {
        let conn = self.lock_conn();
        let norm = resolve_and_validate_source_input(&conn, &input, Some(&source_id))?;
        let now = utc_now_iso();
        let changed = conn.execute(
            "UPDATE sources SET name = ?1, type = ?2, url = ?3, path = ?4, \
             podcast_order = ?5, podcast_age_filter = ?6, parent_source_id = ?7, \
             content_config = ?8, updated_at = ?9 \
             WHERE id = ?10",
            params![
                norm.name,
                norm.source_type.as_str(),
                norm.url,
                norm.path,
                norm.podcast_order.as_str(),
                norm.podcast_age_filter.as_str(),
                norm.parent_source_id,
                norm.content_config_json,
                now,
                source_id
            ],
        )?;
        if changed == 0 {
            return Err(CoreError::not_found("source_not_found", source_id));
        }
        fetch_source_conn(&conn, &source_id)?
            .ok_or_else(|| CoreError::not_found("source_not_found", source_id))
    }

    pub fn delete_source(&self, source_id: String) -> Result<(), CoreError> {
        let conn = self.lock_conn();
        let changed = match conn.execute("DELETE FROM sources WHERE id = ?1", params![source_id]) {
            Ok(n) => n,
            Err(err) if is_constraint_err(&err) => {
                return Err(CoreError::in_use("source_in_use", source_id));
            }
            Err(err) => return Err(err.into()),
        };
        if changed == 0 {
            return Err(CoreError::not_found("source_not_found", source_id));
        }
        Ok(())
    }

    pub fn list_programs(&self) -> Result<ProgramsList, CoreError> {
        let conn = self.lock_conn();
        let mut stmt = conn.prepare(
            "SELECT p.id, p.name, p.default_source_id, p.fallback_source_id, \
             p.crossfade_ms, COUNT(s.id) AS slot_count \
             FROM programs p LEFT JOIN program_slots s ON s.program_id = p.id \
             GROUP BY p.id ORDER BY p.created_at ASC, p.name ASC",
        )?;
        let rows = stmt.query_map([], |r| {
            Ok((
                r.get::<_, String>(0)?,
                r.get::<_, String>(1)?,
                r.get::<_, String>(2)?,
                r.get::<_, String>(3)?,
                r.get::<_, i32>(4)?,
                r.get::<_, i32>(5)?,
            ))
        })?;
        let mut programs = Vec::new();
        for item in rows {
            let (id, name, default_source_id, fallback_source_id, crossfade_ms, slot_count) = item?;
            let source_ids =
                fetch_program_sources(&conn, &id, &default_source_id, &fallback_source_id)?;
            programs.push(ProgramSummary {
                id,
                name,
                default_source_id,
                fallback_source_id,
                source_ids,
                crossfade_ms,
                slot_count,
            });
        }
        let active_id: Option<String> = conn
            .query_row(
                "SELECT value FROM settings WHERE key = 'active_program_id'",
                [],
                |r| r.get(0),
            )
            .optional()?;
        Ok(ProgramsList {
            active_program_id: active_id.unwrap_or_else(|| DEFAULT_PROGRAM_ID.to_string()),
            programs,
        })
    }

    pub fn get_program(&self, program_id: String) -> Result<ProgramDetail, CoreError> {
        let conn = self.lock_conn();
        fetch_program_detail_conn(&conn, &program_id)?
            .ok_or_else(|| CoreError::not_found("program_not_found", program_id))
    }

    pub fn get_active_program(&self) -> Result<ProgramDetail, CoreError> {
        let conn = self.lock_conn();
        let active_id = get_setting_conn(&conn, "active_program_id", DEFAULT_PROGRAM_ID)?;
        if let Some(detail) = fetch_program_detail_conn(&conn, &active_id)? {
            return Ok(detail);
        }
        let first_id: Option<String> = conn
            .query_row("SELECT id FROM programs LIMIT 1", [], |r| r.get(0))
            .optional()?;
        let Some(fid) = first_id else {
            return Err(CoreError::not_found(
                "no_programs_available",
                "No programs in database",
            ));
        };
        fetch_program_detail_conn(&conn, &fid)?
            .ok_or_else(|| CoreError::not_found("no_programs_available", fid))
    }

    pub fn create_program(&self, input: ProgramCreateInput) -> Result<ProgramDetail, CoreError> {
        if input.name.trim().is_empty() {
            return Err(CoreError::validation(
                "invalid_name",
                "Program name required",
            ));
        }
        validate_program_crossfade(input.crossfade_ms)?;
        let normalized = normalize_program_sources(&input.source_ids)?;
        let default_source_id = normalized[0].clone();
        let fallback_source_id = normalized
            .get(1)
            .cloned()
            .unwrap_or_else(|| default_source_id.clone());

        let mut conn = self.lock_conn();
        let tx = conn.transaction()?;
        ensure_sources_exist(&tx, &normalized)?;
        let prog_id = Uuid::new_v4().to_string();
        let now = utc_now_iso();
        tx.execute(
            "INSERT INTO programs (id, name, default_source_id, \
             fallback_source_id, crossfade_ms, created_at, updated_at) \
             VALUES (?1, ?2, ?3, ?4, ?5, ?6, ?7)",
            params![
                prog_id,
                input.name.trim(),
                default_source_id,
                fallback_source_id,
                input.crossfade_ms,
                now,
                now
            ],
        )?;
        replace_program_sources(&tx, &prog_id, &normalized)?;
        tx.commit()?;
        fetch_program_detail_conn(&conn, &prog_id)?.ok_or_else(|| CoreError::Db {
            detail: "Insert program failed".to_string(),
        })
    }

    pub fn update_program(
        &self,
        program_id: String,
        input: ProgramUpdateInput,
    ) -> Result<ProgramDetail, CoreError> {
        if input.name.trim().is_empty() {
            return Err(CoreError::validation(
                "invalid_name",
                "Program name required",
            ));
        }
        validate_program_crossfade(input.crossfade_ms)?;
        let normalized = normalize_program_sources(&input.source_ids)?;
        let default_source_id = normalized[0].clone();
        let fallback_source_id = normalized
            .get(1)
            .cloned()
            .unwrap_or_else(|| default_source_id.clone());
        let mut refs = normalized.clone();
        for slot in &input.slots {
            validate_slot_input(slot)?;
            refs.extend(slot.source_ids.iter().cloned());
        }

        let mut conn = self.lock_conn();
        let tx = conn.transaction()?;
        ensure_sources_exist(&tx, &refs)?;
        let now = utc_now_iso();
        let changed = tx.execute(
            "UPDATE programs SET name = ?1, default_source_id = ?2, \
             fallback_source_id = ?3, crossfade_ms = ?4, updated_at = ?5 \
             WHERE id = ?6",
            params![
                input.name.trim(),
                default_source_id,
                fallback_source_id,
                input.crossfade_ms,
                now,
                program_id
            ],
        )?;
        if changed == 0 {
            return Err(CoreError::not_found("program_not_found", program_id));
        }
        replace_program_sources(&tx, &program_id, &normalized)?;
        tx.execute(
            "DELETE FROM program_slots WHERE program_id = ?1",
            params![program_id],
        )?;
        for (idx, slot) in input.slots.iter().enumerate() {
            let slot_id = slot
                .id
                .as_deref()
                .filter(|s| !s.is_empty())
                .map(ToString::to_string)
                .unwrap_or_else(|| Uuid::new_v4().to_string());
            let mut weekdays = slot.weekdays.clone();
            weekdays.sort_unstable();
            weekdays.dedup();
            let weekdays_json =
                serde_json::to_string(&weekdays).unwrap_or_else(|_| "[0,1,2,3,4,5,6]".to_string());
            let sort_order = if slot.sort_order != 0 {
                slot.sort_order
            } else {
                idx as i32
            };
            tx.execute(
                "INSERT INTO program_slots (id, program_id, name, enabled, \
                 selection_mode, start_minute, end_minute, repeat_hourly, \
                 repeat_until_minute, weekdays, end_on_episode_conclude, soft_end, sort_order) \
                 VALUES (?1, ?2, ?3, ?4, ?5, ?6, ?7, ?8, ?9, ?10, ?11, ?12, ?13)",
                params![
                    slot_id,
                    program_id,
                    slot.name.trim(),
                    i32::from(slot.enabled),
                    slot.selection_mode.as_str(),
                    slot.start_minute,
                    slot.end_minute,
                    i32::from(slot.repeat_hourly),
                    if slot.repeat_hourly {
                        slot.repeat_until_minute
                    } else {
                        None
                    },
                    weekdays_json,
                    i32::from(slot.soft_end),
                    i32::from(slot.soft_end),
                    sort_order
                ],
            )?;
            let mut seen_src = HashSet::new();
            let mut pos = 0i32;
            for src_id in &slot.source_ids {
                if seen_src.insert(src_id.clone()) {
                    let fill_mode = slot
                        .source_fill_modes
                        .get(src_id)
                        .copied()
                        .unwrap_or(PodcastFillMode::NextSource);
                    tx.execute(
                        "INSERT INTO program_slot_sources \
                         (slot_id, source_id, position, podcast_fill_mode) \
                         VALUES (?1, ?2, ?3, ?4)",
                        params![slot_id, src_id, pos, fill_mode.as_str()],
                    )?;
                    pos += 1;
                }
            }
        }
        tx.commit()?;
        fetch_program_detail_conn(&conn, &program_id)?
            .ok_or_else(|| CoreError::not_found("program_not_found", program_id))
    }

    pub fn delete_program(&self, program_id: String) -> Result<bool, CoreError> {
        let mut conn = self.lock_conn();
        let tx = conn.transaction()?;
        let total: i64 = tx.query_row("SELECT COUNT(*) FROM programs", [], |r| r.get(0))?;
        if total <= 1 {
            return Err(CoreError::validation(
                "cannot_delete_last_program",
                "Cannot delete the last remaining program",
            ));
        }
        let changed = tx.execute("DELETE FROM programs WHERE id = ?1", params![program_id])?;
        if changed == 0 {
            return Err(CoreError::not_found("program_not_found", program_id));
        }
        let active_id: Option<String> = tx
            .query_row(
                "SELECT value FROM settings WHERE key = 'active_program_id'",
                [],
                |r| r.get(0),
            )
            .optional()?;
        let switched = if active_id.as_deref() == Some(program_id.as_str()) {
            let new_id: String = tx.query_row(
                "SELECT id FROM programs ORDER BY created_at LIMIT 1",
                [],
                |r| r.get(0),
            )?;
            tx.execute(
                "INSERT OR REPLACE INTO settings (key, value) VALUES ('active_program_id', ?1)",
                params![new_id],
            )?;
            true
        } else {
            false
        };
        tx.commit()?;
        Ok(switched)
    }

    pub fn start_radio_history(
        &self,
        program_id: String,
        source_id: String,
    ) -> Result<i64, CoreError> {
        let conn = self.lock_conn();
        db_history::start_radio(&conn, &program_id, &source_id)
    }

    pub fn update_radio_history(&self, row_id: i64) -> Result<(), CoreError> {
        let conn = self.lock_conn();
        db_history::update_radio(&conn, row_id)
    }

    pub fn increment_music_play(
        &self,
        program_id: String,
        source_id: Option<String>,
        file_path: String,
    ) -> Result<(), CoreError> {
        let conn = self.lock_conn();
        db_history::increment_music(&conn, &program_id, source_id.as_deref(), &file_path)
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
        let conn = self.lock_conn();
        db_history::record_podcast(
            &conn,
            &program_id,
            &source_id,
            &episode_guid,
            episode_title.as_deref(),
            episode_url.as_deref(),
            published_at.as_deref(),
        )
    }

    pub fn get_played_guids(
        &self,
        program_id: String,
        source_id: String,
    ) -> Result<Vec<String>, CoreError> {
        let conn = self.lock_conn();
        db_history::get_played_guids(&conn, &program_id, &source_id)
    }

    pub fn get_all_played_guids(&self, source_id: String) -> Result<Vec<String>, CoreError> {
        let conn = self.lock_conn();
        db_history::get_all_played_guids(&conn, &source_id)
    }

    pub fn upsert_podcast_progress(
        &self,
        program_id: String,
        source_id: String,
        episode_guid: String,
        position_sec: f64,
        duration_sec: Option<f64>,
    ) -> Result<(), CoreError> {
        let conn = self.lock_conn();
        db_history::upsert_podcast_progress(
            &conn,
            &program_id,
            &source_id,
            &episode_guid,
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
        let conn = self.lock_conn();
        db_history::get_podcast_progress(&conn, &program_id, &source_id, &episode_guid)
    }

    pub fn clear_podcast_progress(
        &self,
        program_id: String,
        source_id: String,
        episode_guid: String,
    ) -> Result<(), CoreError> {
        let conn = self.lock_conn();
        db_history::clear_podcast_progress(&conn, &program_id, &source_id, &episode_guid)
    }

    pub fn upsert_vote(
        &self,
        file_path: String,
        source_id: Option<String>,
        vote: i32,
    ) -> Result<TrackVoteState, CoreError> {
        let mut conn = self.lock_conn();
        db_history::upsert_vote(&mut conn, &file_path, source_id.as_deref(), vote, None)
    }

    pub fn upsert_vote_at(
        &self,
        file_path: String,
        source_id: Option<String>,
        vote: i32,
        now_iso: String,
    ) -> Result<TrackVoteState, CoreError> {
        let mut conn = self.lock_conn();
        db_history::upsert_vote(
            &mut conn,
            &file_path,
            source_id.as_deref(),
            vote,
            Some(&now_iso),
        )
    }

    pub fn get_vote(&self, file_path: String) -> Result<i32, CoreError> {
        let conn = self.lock_conn();
        db_history::get_vote(&conn, &file_path)
    }

    pub fn get_vote_state(&self, file_path: String) -> Result<TrackVoteState, CoreError> {
        let conn = self.lock_conn();
        db_history::get_vote_state(&conn, &file_path, None)
    }

    pub fn get_vote_state_at(
        &self,
        file_path: String,
        now_iso: String,
    ) -> Result<TrackVoteState, CoreError> {
        let conn = self.lock_conn();
        db_history::get_vote_state(&conn, &file_path, Some(&now_iso))
    }

    pub fn list_votes(&self, now_iso: Option<String>) -> Result<Vec<TrackVoteState>, CoreError> {
        let conn = self.lock_conn();
        db_history::list_votes(&conn, now_iso.as_deref())
    }

    pub fn set_vote_level(
        &self,
        file_path: String,
        source_id: Option<String>,
        level: i32,
    ) -> Result<TrackVoteState, CoreError> {
        let mut conn = self.lock_conn();
        db_history::set_vote_level(&mut conn, &file_path, source_id.as_deref(), level, None)
    }

    pub fn set_vote_level_at(
        &self,
        file_path: String,
        source_id: Option<String>,
        level: i32,
        now_iso: String,
    ) -> Result<TrackVoteState, CoreError> {
        let mut conn = self.lock_conn();
        db_history::set_vote_level(
            &mut conn,
            &file_path,
            source_id.as_deref(),
            level,
            Some(&now_iso),
        )
    }

    pub fn rate_unrated_files(
        &self,
        file_paths: Vec<String>,
        source_id: Option<String>,
        level: i32,
    ) -> Result<BulkRatingResult, CoreError> {
        let mut conn = self.lock_conn();
        db_history::rate_unrated_files(&mut conn, &file_paths, source_id.as_deref(), level, None)
    }

    pub fn rate_unrated_files_at(
        &self,
        file_paths: Vec<String>,
        source_id: Option<String>,
        level: i32,
        now_iso: String,
    ) -> Result<BulkRatingResult, CoreError> {
        let mut conn = self.lock_conn();
        db_history::rate_unrated_files(
            &mut conn,
            &file_paths,
            source_id.as_deref(),
            level,
            Some(&now_iso),
        )
    }

    pub fn rate_folder_files(
        &self,
        file_paths: Vec<String>,
        source_id: Option<String>,
        level: i32,
        overwrite_rated: bool,
    ) -> Result<BulkRatingResult, CoreError> {
        let mut conn = self.lock_conn();
        db_history::rate_folder_files(
            &mut conn,
            &file_paths,
            source_id.as_deref(),
            level,
            overwrite_rated,
            None,
        )
    }

    pub fn rate_folder_files_at(
        &self,
        file_paths: Vec<String>,
        source_id: Option<String>,
        level: i32,
        overwrite_rated: bool,
        now_iso: String,
    ) -> Result<BulkRatingResult, CoreError> {
        let mut conn = self.lock_conn();
        db_history::rate_folder_files(
            &mut conn,
            &file_paths,
            source_id.as_deref(),
            level,
            overwrite_rated,
            Some(&now_iso),
        )
    }

    pub fn list_music_play_stats(&self) -> Result<Vec<MusicPlayStats>, CoreError> {
        let conn = self.lock_conn();
        db_history::list_music_play_stats(&conn)
    }

    pub fn get_music_play_stats(&self, file_path: String) -> Result<MusicPlayStats, CoreError> {
        let conn = self.lock_conn();
        db_history::get_music_play_stats(&conn, &file_path)
    }

    pub fn get_program_history(&self, program_id: String) -> Result<ProgramHistory, CoreError> {
        let conn = self.lock_conn();
        db_history::get_program_history(&conn, &program_id)
    }

    pub fn get_file_metadata(
        &self,
        file_path: String,
    ) -> Result<Option<FileMetadataRow>, CoreError> {
        let conn = self.lock_conn();
        db_history::get_file_metadata(&conn, &file_path)
    }

    pub fn get_file_metadata_many(
        &self,
        file_paths: Vec<String>,
    ) -> Result<HashMap<String, FileMetadataRow>, CoreError> {
        let conn = self.lock_conn();
        db_history::get_file_metadata_many(&conn, &file_paths)
    }

    pub fn upsert_file_metadata_many(&self, rows: Vec<FileMetadataRow>) -> Result<(), CoreError> {
        let mut conn = self.lock_conn();
        db_history::upsert_file_metadata_many(&mut conn, &rows)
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
        let conn = self.lock_conn();
        db_podcast_cache::upsert_cached_podcast_episode(
            &conn,
            &source_id,
            &episode_guid,
            &file_name,
            &episode_title,
            &episode_url,
            published_at.as_deref(),
            duration_sec,
            file_size_bytes,
        )
    }

    pub fn get_cached_podcast_episode(
        &self,
        source_id: String,
        episode_guid: String,
    ) -> Result<Option<CachedPodcastEpisode>, CoreError> {
        let conn = self.lock_conn();
        db_podcast_cache::get_cached_podcast_episode(&conn, &source_id, &episode_guid)
    }

    pub fn list_cached_podcast_episodes(&self) -> Result<Vec<CachedPodcastEpisode>, CoreError> {
        let conn = self.lock_conn();
        db_podcast_cache::list_cached_podcast_episodes(&conn)
    }

    pub fn delete_cached_podcast_episodes(
        &self,
        keys: Vec<PodcastCacheKey>,
    ) -> Result<Vec<String>, CoreError> {
        let mut conn = self.lock_conn();
        db_podcast_cache::delete_cached_podcast_episodes(&mut conn, &keys)
    }
}

#[cfg(test)]
mod tests {
    use super::*;
    use crate::db_schema::ARD_0630_URL;
    use crate::models::{
        PodcastAgeFilter, PodcastOrder, ProgramSlotInput, SelectionMode, SourceType,
    };

    fn temp_db(name: &str) -> (PathBuf, RadioDb) {
        let path =
            std::env::temp_dir().join(format!("radio_core_test_{name}_{}.db", Uuid::new_v4()));
        let db = RadioDb::open(path.to_string_lossy().to_string()).unwrap();
        (path, db)
    }

    #[test]
    fn seeds_defaults_enforces_constraints_and_backfills_url() {
        let (path, db) = temp_db("seed");
        assert_eq!(db.list_sources().unwrap().len(), 6);
        let ard = db.get_source("ard_0630".into()).unwrap().unwrap();
        assert_eq!(ard.url.as_deref(), Some(ARD_0630_URL));

        assert!(matches!(
            db.delete_source("nas_default".into()).unwrap_err(),
            CoreError::InUse { .. }
        ));
        assert!(matches!(
            db.delete_program("standardprogramm".into()).unwrap_err(),
            CoreError::Validation { .. }
        ));

        // Blank ard_0630 URL gets backfilled on reopen
        let conn = open_connection(&path).unwrap();
        conn.execute("UPDATE sources SET url = '' WHERE id = 'ard_0630'", [])
            .unwrap();
        drop(conn);
        let reopened = RadioDb::open(path.to_string_lossy().to_string()).unwrap();
        assert_eq!(
            reopened
                .get_source("ard_0630".into())
                .unwrap()
                .unwrap()
                .url
                .as_deref(),
            Some(ARD_0630_URL)
        );
        let _ = std::fs::remove_file(path);
    }

    #[test]
    fn crud_sources_programs_history_votes_and_metadata() {
        let (path, db) = temp_db("crud");
        let custom = db
            .create_source(SourceInput {
                name: "Custom Radio".into(),
                source_type: SourceType::Radio,
                url: Some("https://example.com/live.mp3".into()),
                path: None,
                podcast_order: PodcastOrder::NewestFirst,
                podcast_age_filter: PodcastAgeFilter::All,
                parent_source_id: None,
                content_config: None,
            })
            .unwrap();
        let renamed = db
            .update_source(
                custom.id.clone(),
                SourceInput {
                    name: "Custom Radio HD".into(),
                    source_type: SourceType::Radio,
                    url: Some("https://example.com/hd.mp3".into()),
                    path: None,
                    podcast_order: PodcastOrder::NewestFirst,
                    podcast_age_filter: PodcastAgeFilter::All,
                    parent_source_id: None,
                    content_config: None,
                },
            )
            .unwrap();
        assert_eq!(renamed.name, "Custom Radio HD");

        // Validation rejects non-HTTP radio URL
        assert!(matches!(
            db.create_source(SourceInput {
                name: "Bad".into(),
                source_type: SourceType::Radio,
                url: Some("ftp://bad".into()),
                path: None,
                podcast_order: PodcastOrder::NewestFirst,
                podcast_age_filter: PodcastAgeFilter::All,
                parent_source_id: None,
                content_config: None,
            })
            .unwrap_err(),
            CoreError::Validation { .. }
        ));

        let p2 = db
            .create_program(ProgramCreateInput {
                name: "Evening".into(),
                source_ids: vec!["nas_default".into(), "br3_live".into()],
                crossfade_ms: 800,
            })
            .unwrap();
        assert_eq!(p2.source_ids, vec!["nas_default", "br3_live"]);
        let updated = db
            .update_program(
                p2.id.clone(),
                ProgramUpdateInput {
                    name: "Evening v2".into(),
                    source_ids: vec!["nas_default".into(), "br3_live".into()],
                    crossfade_ms: 1000,
                    slots: vec![ProgramSlotInput {
                        id: Some("slot-1".into()),
                        name: "News".into(),
                        enabled: true,
                        selection_mode: SelectionMode::Queue,
                        start_minute: 480,
                        end_minute: 495,
                        repeat_hourly: false,
                        repeat_until_minute: None,
                        weekdays: vec![0, 1, 2, 3, 4],
                        soft_end: true,
                        source_fill_modes: HashMap::new(),
                        sort_order: 0,
                        source_ids: vec!["ard_0630".into()],
                    }],
                },
            )
            .unwrap();
        assert_eq!(updated.slots.len(), 1);

        // History, votes, and metadata
        let r_id = db
            .start_radio_history(p2.id.clone(), "br3_live".into())
            .unwrap();
        db.update_radio_history(r_id).unwrap();
        db.increment_music_play(p2.id.clone(), Some("nas_default".into()), "a.mp3".into())
            .unwrap();
        db.increment_music_play(p2.id.clone(), Some("nas_default".into()), "a.mp3".into())
            .unwrap();
        db.record_podcast_played(
            p2.id.clone(),
            "ard_0630".into(),
            "g-1".into(),
            Some("Ep 1".into()),
            Some("https://example.com/e1.mp3".into()),
            None,
        )
        .unwrap();
        assert_eq!(
            db.get_played_guids(p2.id.clone(), "ard_0630".into())
                .unwrap(),
            vec!["g-1"]
        );
        let hist = db.get_program_history(p2.id.clone()).unwrap();
        assert_eq!(hist.radio.len(), 1);
        assert_eq!(hist.music[0].play_count, 2);
        assert_eq!(hist.podcasts.len(), 1);

        let vs = db
            .upsert_vote("a.mp3".into(), Some("nas_default".into()), 5)
            .unwrap();
        assert_eq!(vs.vote, 1);
        assert_eq!(vs.like_count, 1);
        assert_eq!(db.get_vote("a.mp3".into()).unwrap(), 1);

        db.upsert_file_metadata_many(vec![FileMetadataRow {
            file_path: "a.mp3".into(),
            mtime_ns: 100,
            file_size: 200,
            duration_sec: Some(212.5),
        }])
        .unwrap();
        assert_eq!(
            db.get_file_metadata_many(vec!["a.mp3".into()])
                .unwrap()
                .get("a.mp3")
                .unwrap()
                .duration_sec,
            Some(212.5)
        );

        // Deleting active program switches back to remaining program
        db.set_active_program_id(p2.id.clone()).unwrap();
        assert!(db.delete_program(p2.id).unwrap());
        assert_eq!(db.get_active_program_id().unwrap(), "standardprogramm");
        db.delete_source(custom.id).unwrap();

        let _ = std::fs::remove_file(path);
    }

    #[test]
    fn program_sources_preserve_order_backfill_and_block_delete() {
        let (path, db) = temp_db("prog_sources");
        let s3 = db
            .create_source(SourceInput {
                name: "Backup Three".into(),
                source_type: SourceType::Radio,
                url: Some("https://example.com/backup3.mp3".into()),
                path: None,
                podcast_order: PodcastOrder::NewestFirst,
                podcast_age_filter: PodcastAgeFilter::All,
                parent_source_id: None,
                content_config: None,
            })
            .unwrap();

        let created = db
            .create_program(ProgramCreateInput {
                name: "Cascade".into(),
                source_ids: vec![
                    "antenne_bayern".into(),
                    "br3_live".into(),
                    s3.id.clone(),
                    "br3_live".into(),
                ],
                crossfade_ms: 400,
            })
            .unwrap();
        assert_eq!(
            created.source_ids,
            vec!["antenne_bayern", "br3_live", s3.id.as_str()]
        );
        assert_eq!(created.default_source_id, "antenne_bayern");
        assert_eq!(created.fallback_source_id, "br3_live");

        // 3rd source in chain cannot be deleted while referenced
        assert!(matches!(
            db.delete_source(s3.id.clone()).unwrap_err(),
            CoreError::InUse { .. }
        ));

        let listed = db.list_programs().unwrap();
        let summary = listed
            .programs
            .into_iter()
            .find(|p| p.id == created.id)
            .unwrap();
        assert_eq!(summary.source_ids, created.source_ids);

        // Simulated legacy row without program_sources gets backfilled on reopen
        let conn = open_connection(&path).unwrap();
        conn.execute(
            "DELETE FROM program_sources WHERE program_id = ?1",
            params![created.id],
        )
        .unwrap();
        drop(conn);

        let reopened = RadioDb::open(path.to_string_lossy().to_string()).unwrap();
        let migrated = reopened.get_program(created.id).unwrap();
        assert_eq!(migrated.source_ids, vec!["antenne_bayern", "br3_live"]);

        // Now s3 is no longer referenced and can be deleted cleanly
        reopened.delete_source(s3.id).unwrap();
        let _ = std::fs::remove_file(path);
    }

    #[test]
    fn content_inherits_parent_url_and_blocks_parent_delete() {
        use crate::models::{ContentConfig, RadioTimeWindow};
        let (path, db) = temp_db("content_crud");
        let parent = db
            .create_source(SourceInput {
                name: "Radio Parent".into(),
                source_type: SourceType::Radio,
                url: Some("https://example.com/v1.mp3".into()),
                path: None,
                podcast_order: PodcastOrder::NewestFirst,
                podcast_age_filter: PodcastAgeFilter::All,
                parent_source_id: None,
                content_config: None,
            })
            .unwrap();
        let content = db
            .create_source(SourceInput {
                name: "Nachrichten".into(),
                source_type: SourceType::Radio,
                url: None,
                path: None,
                podcast_order: PodcastOrder::NewestFirst,
                podcast_age_filter: PodcastAgeFilter::All,
                parent_source_id: Some(parent.id.clone()),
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
        assert_eq!(
            content.parent_source_id.as_deref(),
            Some(parent.id.as_str())
        );
        assert_eq!(content.url.as_deref(), Some("https://example.com/v1.mp3"));
        assert_eq!(db.list_root_sources().unwrap().len(), 7);
        assert_eq!(db.list_contents(None).unwrap().len(), 1);
        assert_eq!(db.list_contents(Some(parent.id.clone())).unwrap().len(), 1);

        // Updating parent URL propagates live to content
        db.update_source(
            parent.id.clone(),
            SourceInput {
                name: "Radio Parent".into(),
                source_type: SourceType::Radio,
                url: Some("https://example.com/v2.mp3".into()),
                path: None,
                podcast_order: PodcastOrder::NewestFirst,
                podcast_age_filter: PodcastAgeFilter::All,
                parent_source_id: None,
                content_config: None,
            },
        )
        .unwrap();
        let refreshed = db.get_source(content.id.clone()).unwrap().unwrap();
        assert_eq!(refreshed.url.as_deref(), Some("https://example.com/v2.mp3"));

        // Nested content is rejected
        assert!(matches!(
            db.create_source(SourceInput {
                name: "Nested".into(),
                source_type: SourceType::Radio,
                url: None,
                path: None,
                podcast_order: PodcastOrder::NewestFirst,
                podcast_age_filter: PodcastAgeFilter::All,
                parent_source_id: Some(content.id.clone()),
                content_config: None,
            })
            .unwrap_err(),
            CoreError::Validation { .. }
        ));

        // Parent cannot be deleted while child content exists
        assert!(matches!(
            db.delete_source(parent.id.clone()).unwrap_err(),
            CoreError::InUse { .. }
        ));
        db.delete_source(content.id).unwrap();
        db.delete_source(parent.id).unwrap();
        let _ = std::fs::remove_file(path);
    }

    #[test]
    fn fade_settings_defaults_persistence_and_bounds() {
        let (path, db) = temp_db("fade_settings");
        let defaults = db.get_fade_settings().unwrap();
        assert_eq!(defaults.crossfade_ms, 500);
        assert_eq!(defaults.same_source_crossfade_ms, 500);

        let updated = db
            .set_fade_settings(FadeSettings {
                crossfade_ms: 1200,
                same_source_crossfade_ms: 0,
            })
            .unwrap();
        assert_eq!(updated.crossfade_ms, 1200);
        assert_eq!(updated.same_source_crossfade_ms, 0);

        let reloaded = db.get_fade_settings().unwrap();
        assert_eq!(reloaded, updated);

        assert!(matches!(
            db.set_fade_settings(FadeSettings {
                crossfade_ms: -1,
                same_source_crossfade_ms: 500,
            })
            .unwrap_err(),
            CoreError::Validation { .. }
        ));
        assert!(matches!(
            db.set_fade_settings(FadeSettings {
                crossfade_ms: 500,
                same_source_crossfade_ms: 5001,
            })
            .unwrap_err(),
            CoreError::Validation { .. }
        ));
        let _ = std::fs::remove_file(path);
    }

    #[test]
    fn set_fade_settings_rolls_back_atomically_on_second_write_failure() {
        let (path, db) = temp_db("fade_tx_rollback");
        db.set_fade_settings(FadeSettings {
            crossfade_ms: 1000,
            same_source_crossfade_ms: 400,
        })
        .unwrap();

        let conn = open_connection(&path).unwrap();
        conn.execute_batch(
            "CREATE TRIGGER fail_same_source_fade \
             BEFORE INSERT ON settings \
             WHEN NEW.key = 'same_source_crossfade_ms' \
             BEGIN \
                 SELECT RAISE(ABORT, 'simulated second write failure'); \
             END;",
        )
        .unwrap();
        drop(conn);

        let err = db
            .set_fade_settings(FadeSettings {
                crossfade_ms: 2500,
                same_source_crossfade_ms: 700,
            })
            .unwrap_err();
        assert!(matches!(err, CoreError::Db { .. }));
        assert_eq!(
            db.get_fade_settings().unwrap(),
            FadeSettings {
                crossfade_ms: 1000,
                same_source_crossfade_ms: 400,
            }
        );
        let _ = std::fs::remove_file(path);
    }

    #[test]
    fn program_crossfade_validation_enforces_0_to_5000_bounds() {
        let (path, db) = temp_db("prog_crossfade_bounds");
        let zero = db
            .create_program(ProgramCreateInput {
                name: "Zero Fade".into(),
                source_ids: vec!["nas_default".into(), "br3_live".into()],
                crossfade_ms: 0,
            })
            .unwrap();
        assert_eq!(zero.crossfade_ms, 0);

        let max = db
            .create_program(ProgramCreateInput {
                name: "Max Fade".into(),
                source_ids: vec!["nas_default".into(), "br3_live".into()],
                crossfade_ms: MAX_CROSSFADE_MS,
            })
            .unwrap();
        assert_eq!(max.crossfade_ms, 5000);

        for invalid in [-1, MAX_CROSSFADE_MS + 1] {
            let err = db
                .create_program(ProgramCreateInput {
                    name: format!("Bad {invalid}"),
                    source_ids: vec!["nas_default".into()],
                    crossfade_ms: invalid,
                })
                .unwrap_err();
            match err {
                CoreError::Validation { code, detail } => {
                    assert_eq!(code, "invalid_crossfade");
                    assert!(detail.contains("0..=5000"), "unexpected detail: {detail}");
                }
                other => panic!("expected validation error, got {other:?}"),
            }

            let upd_err = db
                .update_program(
                    zero.id.clone(),
                    ProgramUpdateInput {
                        name: "Zero Fade".into(),
                        source_ids: vec!["nas_default".into()],
                        crossfade_ms: invalid,
                        slots: vec![],
                    },
                )
                .unwrap_err();
            match upd_err {
                CoreError::Validation { code, detail } => {
                    assert_eq!(code, "invalid_crossfade");
                    assert!(detail.contains("0..=5000"), "unexpected detail: {detail}");
                }
                other => panic!("expected validation error, got {other:?}"),
            }
        }

        let updated_zero = db
            .update_program(
                zero.id.clone(),
                ProgramUpdateInput {
                    name: "Zero Fade".into(),
                    source_ids: vec!["nas_default".into()],
                    crossfade_ms: 0,
                    slots: vec![],
                },
            )
            .unwrap();
        assert_eq!(updated_zero.crossfade_ms, 0);

        let updated_max = db
            .update_program(
                max.id,
                ProgramUpdateInput {
                    name: "Max Fade".into(),
                    source_ids: vec!["nas_default".into()],
                    crossfade_ms: 5000,
                    slots: vec![],
                },
            )
            .unwrap();
        assert_eq!(updated_max.crossfade_ms, 5000);
        let _ = std::fs::remove_file(path);
    }

    #[test]
    fn bootstrap_seeds_fade_settings_from_active_program_and_is_idempotent() {
        let (path, db) = temp_db("bootstrap_seed");
        // Fresh DB persists both default fade keys on first open
        assert_eq!(
            db.get_setting("crossfade_ms".into(), "missing".into())
                .unwrap(),
            "500"
        );
        assert_eq!(
            db.get_setting("same_source_crossfade_ms".into(), "missing".into())
                .unwrap(),
            "500"
        );

        // Legacy upgrade: active program has crossfade_ms = 2000, fade keys absent
        let active_prog = db
            .create_program(ProgramCreateInput {
                name: "Evening".into(),
                source_ids: vec!["nas_default".into(), "br3_live".into()],
                crossfade_ms: 2000,
            })
            .unwrap();
        db.set_active_program_id(active_prog.id.clone()).unwrap();
        let conn = open_connection(&path).unwrap();
        conn.execute(
            "DELETE FROM settings WHERE key IN ('crossfade_ms', 'same_source_crossfade_ms')",
            [],
        )
        .unwrap();
        drop(conn);

        let reopened = RadioDb::open(path.to_string_lossy().to_string()).unwrap();
        assert_eq!(
            reopened.get_fade_settings().unwrap(),
            FadeSettings {
                crossfade_ms: 2000,
                same_source_crossfade_ms: 2000,
            }
        );

        // Legacy active program with explicit crossfade_ms = 0 preserves 0 (not 500)
        let zero_prog = reopened
            .create_program(ProgramCreateInput {
                name: "Hard Cut".into(),
                source_ids: vec!["nas_default".into()],
                crossfade_ms: 0,
            })
            .unwrap();
        reopened.set_active_program_id(zero_prog.id).unwrap();
        let conn = open_connection(&path).unwrap();
        conn.execute(
            "DELETE FROM settings WHERE key IN ('crossfade_ms', 'same_source_crossfade_ms')",
            [],
        )
        .unwrap();
        drop(conn);

        let reopened_zero = RadioDb::open(path.to_string_lossy().to_string()).unwrap();
        assert_eq!(
            reopened_zero.get_fade_settings().unwrap(),
            FadeSettings {
                crossfade_ms: 0,
                same_source_crossfade_ms: 0,
            }
        );

        // Already-migrated DB is never overwritten on subsequent opens
        let custom_prog = reopened_zero
            .create_program(ProgramCreateInput {
                name: "ThreeSec".into(),
                source_ids: vec!["nas_default".into()],
                crossfade_ms: 3000,
            })
            .unwrap();
        reopened_zero.set_active_program_id(custom_prog.id).unwrap();
        reopened_zero
            .set_fade_settings(FadeSettings {
                crossfade_ms: 1500,
                same_source_crossfade_ms: 250,
            })
            .unwrap();
        let reopened_again = RadioDb::open(path.to_string_lossy().to_string()).unwrap();
        assert_eq!(
            reopened_again.get_fade_settings().unwrap(),
            FadeSettings {
                crossfade_ms: 1500,
                same_source_crossfade_ms: 250,
            }
        );
        let _ = std::fs::remove_file(path);
    }

    #[test]
    fn bootstrap_clamps_legacy_out_of_range_program_crossfade() {
        let (path, db) = temp_db("bootstrap_clamp");
        let neg_prog = db
            .create_program(ProgramCreateInput {
                name: "Negative".into(),
                source_ids: vec!["nas_default".into()],
                crossfade_ms: 500,
            })
            .unwrap();
        let conn = open_connection(&path).unwrap();
        conn.execute(
            "UPDATE programs SET crossfade_ms = 8000 WHERE id = 'standardprogramm'",
            [],
        )
        .unwrap();
        conn.execute(
            "UPDATE programs SET crossfade_ms = -100 WHERE id = ?1",
            params![neg_prog.id],
        )
        .unwrap();
        conn.execute(
            "DELETE FROM settings WHERE key IN ('crossfade_ms', 'same_source_crossfade_ms')",
            [],
        )
        .unwrap();
        drop(conn);

        let reopened = RadioDb::open(path.to_string_lossy().to_string()).unwrap();
        assert_eq!(
            reopened.get_fade_settings().unwrap(),
            FadeSettings {
                crossfade_ms: 5000,
                same_source_crossfade_ms: 5000,
            }
        );
        let std_prog = reopened.get_program("standardprogramm".into()).unwrap();
        let neg_after = reopened.get_program(neg_prog.id.clone()).unwrap();
        assert_eq!(std_prog.crossfade_ms, 5000);
        assert_eq!(neg_after.crossfade_ms, 0);

        // Both clamped programs now pass N5 update_program validation cleanly
        reopened
            .update_program(
                std_prog.id,
                ProgramUpdateInput {
                    name: std_prog.name,
                    source_ids: std_prog.source_ids,
                    crossfade_ms: std_prog.crossfade_ms,
                    slots: vec![],
                },
            )
            .unwrap();
        reopened
            .update_program(
                neg_after.id.clone(),
                ProgramUpdateInput {
                    name: neg_after.name,
                    source_ids: neg_after.source_ids,
                    crossfade_ms: neg_after.crossfade_ms,
                    slots: vec![],
                },
            )
            .unwrap();

        // Active program with negative crossfade_ms clamps to 0 and seeds (0, 0)
        reopened.set_active_program_id(neg_prog.id.clone()).unwrap();
        let conn = open_connection(&path).unwrap();
        conn.execute(
            "UPDATE programs SET crossfade_ms = -250 WHERE id = ?1",
            params![neg_prog.id],
        )
        .unwrap();
        conn.execute(
            "DELETE FROM settings WHERE key IN ('crossfade_ms', 'same_source_crossfade_ms')",
            [],
        )
        .unwrap();
        drop(conn);

        let reopened_neg = RadioDb::open(path.to_string_lossy().to_string()).unwrap();
        assert_eq!(
            reopened_neg.get_fade_settings().unwrap(),
            FadeSettings {
                crossfade_ms: 0,
                same_source_crossfade_ms: 0,
            }
        );
        assert_eq!(
            reopened_neg
                .get_program(neg_prog.id.clone())
                .unwrap()
                .crossfade_ms,
            0
        );

        // Even when both fade settings keys already exist, out-of-range program rows are still clamped
        reopened_neg
            .set_fade_settings(FadeSettings {
                crossfade_ms: 1100,
                same_source_crossfade_ms: 300,
            })
            .unwrap();
        let conn = open_connection(&path).unwrap();
        conn.execute(
            "UPDATE programs SET crossfade_ms = 7500 WHERE id = ?1",
            params![neg_prog.id],
        )
        .unwrap();
        drop(conn);
        let reopened_existing = RadioDb::open(path.to_string_lossy().to_string()).unwrap();
        assert_eq!(
            reopened_existing
                .get_program(neg_prog.id)
                .unwrap()
                .crossfade_ms,
            5000
        );
        assert_eq!(
            reopened_existing.get_fade_settings().unwrap(),
            FadeSettings {
                crossfade_ms: 1100,
                same_source_crossfade_ms: 300,
            }
        );
        let _ = std::fs::remove_file(path);
    }

    #[test]
    fn bootstrap_preserves_existing_single_fade_key_and_seeds_missing_only() {
        let (path, db) = temp_db("bootstrap_partial");
        db.update_program(
            "standardprogramm".into(),
            ProgramUpdateInput {
                name: "Standardprogramm".into(),
                source_ids: vec!["nas_default".into(), "br3_live".into()],
                crossfade_ms: 2400,
                slots: vec![],
            },
        )
        .unwrap();

        // Only crossfade_ms exists (including 0 edge case checked below)
        let conn = open_connection(&path).unwrap();
        conn.execute(
            "INSERT OR REPLACE INTO settings (key, value) VALUES ('crossfade_ms', '1200')",
            [],
        )
        .unwrap();
        conn.execute(
            "DELETE FROM settings WHERE key = 'same_source_crossfade_ms'",
            [],
        )
        .unwrap();
        drop(conn);

        let reopened_a = RadioDb::open(path.to_string_lossy().to_string()).unwrap();
        assert_eq!(
            reopened_a.get_fade_settings().unwrap(),
            FadeSettings {
                crossfade_ms: 1200,
                same_source_crossfade_ms: 2400,
            }
        );

        // Only same_source_crossfade_ms exists (and holds 0)
        let conn = open_connection(&path).unwrap();
        conn.execute("DELETE FROM settings WHERE key = 'crossfade_ms'", [])
            .unwrap();
        conn.execute(
            "INSERT OR REPLACE INTO settings (key, value) \
             VALUES ('same_source_crossfade_ms', '0')",
            [],
        )
        .unwrap();
        drop(conn);

        let reopened_b = RadioDb::open(path.to_string_lossy().to_string()).unwrap();
        assert_eq!(
            reopened_b.get_fade_settings().unwrap(),
            FadeSettings {
                crossfade_ms: 2400,
                same_source_crossfade_ms: 0,
            }
        );
        let _ = std::fs::remove_file(path);
    }

    #[test]
    fn bootstrap_falls_back_deterministically_when_active_program_missing_or_dangling() {
        let (path, db) = temp_db("bootstrap_fallback");
        let zeta = db
            .create_program(ProgramCreateInput {
                name: "Zeta".into(),
                source_ids: vec!["nas_default".into()],
                crossfade_ms: 2200,
            })
            .unwrap();
        let alpha = db
            .create_program(ProgramCreateInput {
                name: "Alpha".into(),
                source_ids: vec!["nas_default".into()],
                crossfade_ms: 1400,
            })
            .unwrap();

        // Give Alpha and Zeta identical earliest created_at so name tie-breaker picks Alpha
        let conn = open_connection(&path).unwrap();
        conn.execute(
            "UPDATE programs SET created_at = '2020-01-01T00:00:00Z' WHERE id IN (?1, ?2)",
            params![alpha.id, zeta.id],
        )
        .unwrap();
        conn.execute(
            "DELETE FROM settings \
             WHERE key IN ('active_program_id', 'crossfade_ms', 'same_source_crossfade_ms')",
            [],
        )
        .unwrap();
        drop(conn);

        let reopened_missing = RadioDb::open(path.to_string_lossy().to_string()).unwrap();
        assert_eq!(
            reopened_missing.get_fade_settings().unwrap(),
            FadeSettings {
                crossfade_ms: 1400,
                same_source_crossfade_ms: 1400,
            }
        );

        // Dangling active_program_id pointing to nonexistent row also falls back to Alpha
        let conn = open_connection(&path).unwrap();
        conn.execute(
            "INSERT OR REPLACE INTO settings (key, value) \
             VALUES ('active_program_id', 'nonexistent-program-id')",
            [],
        )
        .unwrap();
        conn.execute(
            "DELETE FROM settings WHERE key IN ('crossfade_ms', 'same_source_crossfade_ms')",
            [],
        )
        .unwrap();
        drop(conn);

        let reopened_dangling = RadioDb::open(path.to_string_lossy().to_string()).unwrap();
        assert_eq!(
            reopened_dangling.get_fade_settings().unwrap(),
            FadeSettings {
                crossfade_ms: 1400,
                same_source_crossfade_ms: 1400,
            }
        );
        let _ = std::fs::remove_file(path);
    }

    #[test]
    fn bootstrap_handles_zero_programs_gracefully() {
        let path =
            std::env::temp_dir().join(format!("radio_core_test_zero_progs_{}.db", Uuid::new_v4()));
        let conn = open_connection(&path).unwrap();
        conn.execute_batch(SCHEMA_SQL).unwrap();
        conn.execute(
            "INSERT INTO sources (id, name, type, url, path, podcast_order, \
             podcast_age_filter, created_at, updated_at) \
             VALUES ('s1', 'Only Source', 'radio', 'https://example.com/s1.mp3', NULL, \
             'newest_first', 'all', '2025-01-01T00:00:00Z', '2025-01-01T00:00:00Z')",
            [],
        )
        .unwrap();
        drop(conn);

        let db = RadioDb::open(path.to_string_lossy().to_string()).unwrap();
        assert_eq!(
            db.get_fade_settings().unwrap(),
            FadeSettings {
                crossfade_ms: DEFAULT_CROSSFADE_MS,
                same_source_crossfade_ms: DEFAULT_CROSSFADE_MS,
            }
        );
        let _ = std::fs::remove_file(path);
    }

    #[test]
    fn legacy_song_votes_migrate_to_global_and_survive_program_deletion() {
        let path =
            std::env::temp_dir().join(format!("radio_core_test_votes_mig_{}.db", Uuid::new_v4()));
        let conn = open_connection(&path).unwrap();
        conn.execute_batch(
            "CREATE TABLE programs (
                 id TEXT PRIMARY KEY,
                 name TEXT NOT NULL,
                 default_source_id TEXT NOT NULL,
                 fallback_source_id TEXT NOT NULL,
                 crossfade_ms INTEGER NOT NULL DEFAULT 500,
                 created_at TEXT NOT NULL,
                 updated_at TEXT NOT NULL
             );
             CREATE TABLE sources (
                 id TEXT PRIMARY KEY,
                 name TEXT NOT NULL,
                 type TEXT NOT NULL,
                 url TEXT,
                 path TEXT,
                 podcast_order TEXT NOT NULL DEFAULT 'newest_first',
                 podcast_age_filter TEXT NOT NULL DEFAULT 'all',
                 parent_source_id TEXT,
                 content_config TEXT,
                 created_at TEXT NOT NULL,
                 updated_at TEXT NOT NULL
             );
             CREATE TABLE song_votes (
                 program_id TEXT NOT NULL,
                 file_path TEXT NOT NULL,
                 source_id TEXT,
                 vote INTEGER NOT NULL,
                 updated_at TEXT NOT NULL,
                 PRIMARY KEY (program_id, file_path)
             );",
        )
        .unwrap();
        conn.execute_batch(
            "INSERT INTO sources VALUES ('nas_default','NAS','file',NULL,'','newest_first','all',NULL,NULL,'2025-01-01T00:00:00Z','2025-01-01T00:00:00Z');
             INSERT INTO sources VALUES ('br3_live','BR3','radio','https://ex.com/b3',NULL,'newest_first','all',NULL,NULL,'2025-01-01T00:00:00Z','2025-01-01T00:00:00Z');
             INSERT INTO programs VALUES ('standardprogramm','Std','nas_default','br3_live',500,'2025-01-01T00:00:00Z','2025-01-01T00:00:00Z');
             INSERT INTO programs VALUES ('p2','Alt','nas_default','br3_live',500,'2025-01-02T00:00:00Z','2025-01-02T00:00:00Z');
             INSERT INTO song_votes VALUES ('standardprogramm','liked.mp3','nas_default',1,'2026-12-01T10:00:00Z');
             INSERT INTO song_votes VALUES ('p2','liked.mp3','nas_default',1,'2026-12-01T11:00:00Z');
             INSERT INTO song_votes VALUES ('standardprogramm','disliked.mp3','nas_default',1,'2026-12-01T09:00:00Z');
             INSERT INTO song_votes VALUES ('p2','disliked.mp3','nas_default',-1,'2026-12-01T12:00:00Z');
             INSERT INTO song_votes VALUES ('p2','cleared.mp3','nas_default',0,'2026-12-01T12:00:00Z');",
        )
        .unwrap();
        drop(conn);

        let db = RadioDb::open(path.to_string_lossy().to_string()).unwrap();
        let liked = db
            .get_vote_state_at("liked.mp3".into(), "2026-12-01T11:00:00Z".into())
            .unwrap();
        assert_eq!(liked.vote, 1);
        assert_eq!(liked.like_count, 2);
        assert!((liked.hotness - 2.0).abs() < 1e-9);
        assert!((liked.effective_weight - 2.75).abs() < 1e-9);

        let disliked = db.get_vote_state("disliked.mp3".into()).unwrap();
        assert_eq!(disliked.vote, -1);
        assert_eq!(disliked.like_count, 0);
        assert_eq!(disliked.effective_weight, 0.0);

        let cleared = db.get_vote_state("cleared.mp3".into()).unwrap();
        assert_eq!(cleared.vote, 0);
        assert_eq!(cleared.like_count, 0);

        // Delete p2 and reopen; global votes must survive and stay idempotent
        assert!(!db.delete_program("p2".into()).unwrap());
        drop(db);
        let reopened = RadioDb::open(path.to_string_lossy().to_string()).unwrap();
        let liked2 = reopened
            .get_vote_state_at("liked.mp3".into(), "2026-12-08T11:00:00Z".into())
            .unwrap();
        assert_eq!(liked2.like_count, 2);
        assert!((liked2.effective_hotness - 1.0).abs() < 1e-9);
        assert!((liked2.effective_weight - 2.0).abs() < 1e-9);
        assert_eq!(reopened.list_votes(None).unwrap().len(), 3);
        let _ = std::fs::remove_file(path);
    }

    #[test]
    fn podcast_episode_cache_and_auto_delete_round_trip() {
        let (path, db) = temp_db("podcast_cache");
        assert!(!db.get_auto_delete_played_episodes().unwrap());
        assert!(db.set_auto_delete_played_episodes(true).unwrap());
        assert!(db.get_auto_delete_played_episodes().unwrap());

        let c1 = db
            .upsert_cached_podcast_episode(
                "ard_0630".into(),
                "ep-1".into(),
                "ep1.mp3".into(),
                "Morning News 1".into(),
                "https://cdn.example/ep1.mp3".into(),
                Some("2026-12-01T06:30:00+01:00".into()),
                Some(360.0),
                123_456,
            )
            .unwrap();
        assert!(!c1.is_played);
        assert_eq!(c1.source_name, "0630 (ARD Audiothek)");

        db.upsert_cached_podcast_episode(
            "ard_0630".into(),
            "ep-2".into(),
            "ep2.mp3".into(),
            "Morning News 2".into(),
            "https://cdn.example/ep2.mp3".into(),
            None,
            None,
            654_321,
        )
        .unwrap();
        db.record_podcast_played(
            "standardprogramm".into(),
            "ard_0630".into(),
            "ep-1".into(),
            Some("Morning News 1".into()),
            Some("https://cdn.example/ep1.mp3".into()),
            None,
        )
        .unwrap();

        let listed = db.list_cached_podcast_episodes().unwrap();
        assert_eq!(listed.len(), 2);
        assert!(
            listed
                .iter()
                .find(|e| e.episode_guid == "ep-1")
                .unwrap()
                .is_played
        );
        assert!(
            !listed
                .iter()
                .find(|e| e.episode_guid == "ep-2")
                .unwrap()
                .is_played
        );

        let deleted = db
            .delete_cached_podcast_episodes(vec![PodcastCacheKey {
                source_id: "ard_0630".into(),
                episode_guid: "ep-1".into(),
            }])
            .unwrap();
        assert_eq!(deleted, vec!["ep1.mp3".to_string()]);
        assert!(db
            .get_cached_podcast_episode("ard_0630".into(), "ep-1".into())
            .unwrap()
            .is_none());
        assert!(db
            .get_cached_podcast_episode("ard_0630".into(), "ep-2".into())
            .unwrap()
            .is_some());

        let _ = std::fs::remove_file(path);
    }

    #[test]
    fn get_all_played_guids_unions_across_programs() {
        let (path, db) = temp_db("all_played_guids");
        let p2 = db
            .create_program(ProgramCreateInput {
                name: "Alt".into(),
                source_ids: vec!["nas_default".into(), "br3_live".into()],
                crossfade_ms: 500,
            })
            .unwrap();
        db.record_podcast_played(
            "standardprogramm".into(),
            "ard_0630".into(),
            "ep-a".into(),
            Some("Ep A".into()),
            Some("https://cdn.example/a.mp3".into()),
            None,
        )
        .unwrap();
        db.record_podcast_played(
            p2.id.clone(),
            "ard_0630".into(),
            "ep-a".into(),
            Some("Ep A".into()),
            Some("https://cdn.example/a.mp3".into()),
            None,
        )
        .unwrap();
        db.record_podcast_played(
            p2.id,
            "ard_0630".into(),
            "ep-b".into(),
            Some("Ep B".into()),
            Some("https://cdn.example/b.mp3".into()),
            None,
        )
        .unwrap();

        let scoped = db
            .get_played_guids("standardprogramm".into(), "ard_0630".into())
            .unwrap();
        assert_eq!(scoped, vec!["ep-a".to_string()]);
        let mut all = db.get_all_played_guids("ard_0630".into()).unwrap();
        all.sort();
        assert_eq!(all, vec!["ep-a".to_string(), "ep-b".to_string()]);
        let _ = std::fs::remove_file(path);
    }

    #[test]
    fn legacy_vote_migration_recovers_from_stale_temp_table() {
        let path = std::env::temp_dir().join(format!(
            "radio_core_test_stale_vote_mig_{}.db",
            Uuid::new_v4()
        ));
        let conn = open_connection(&path).unwrap();
        conn.execute_batch(
            "CREATE TABLE programs (
                 id TEXT PRIMARY KEY,
                 name TEXT NOT NULL,
                 default_source_id TEXT NOT NULL,
                 fallback_source_id TEXT NOT NULL,
                 crossfade_ms INTEGER NOT NULL DEFAULT 500,
                 created_at TEXT NOT NULL,
                 updated_at TEXT NOT NULL
             );
             CREATE TABLE sources (
                 id TEXT PRIMARY KEY,
                 name TEXT NOT NULL,
                 type TEXT NOT NULL,
                 url TEXT,
                 path TEXT,
                 podcast_order TEXT NOT NULL DEFAULT 'newest_first',
                 podcast_age_filter TEXT NOT NULL DEFAULT 'all',
                 parent_source_id TEXT,
                 content_config TEXT,
                 created_at TEXT NOT NULL,
                 updated_at TEXT NOT NULL
             );
             CREATE TABLE song_votes (
                 program_id TEXT NOT NULL,
                 file_path TEXT NOT NULL,
                 source_id TEXT,
                 vote INTEGER NOT NULL,
                 updated_at TEXT NOT NULL,
                 PRIMARY KEY (program_id, file_path)
             );
             CREATE TABLE song_votes_new (stale INTEGER);
             INSERT INTO sources VALUES ('nas_default','NAS','file',NULL,'','newest_first','all',NULL,NULL,'2025-01-01T00:00:00Z','2025-01-01T00:00:00Z');
             INSERT INTO sources VALUES ('br3_live','BR3','radio','https://ex.com/b3',NULL,'newest_first','all',NULL,NULL,'2025-01-01T00:00:00Z','2025-01-01T00:00:00Z');
             INSERT INTO programs VALUES ('standardprogramm','Std','nas_default','br3_live',500,'2025-01-01T00:00:00Z','2025-01-01T00:00:00Z');
             INSERT INTO song_votes VALUES ('standardprogramm','keep.mp3','nas_default',1,'2026-12-01T10:00:00Z');",
        )
        .unwrap();
        drop(conn);

        let db = RadioDb::open(path.to_string_lossy().to_string()).unwrap();
        assert_eq!(db.get_vote_state("keep.mp3".into()).unwrap().like_count, 1);
        let _ = std::fs::remove_file(path);
    }

    #[test]
    fn slot_repeat_until_migrates_legacy_db_and_persists() {
        let path = std::env::temp_dir().join(format!(
            "radio_core_test_slot_until_mig_{}.db",
            Uuid::new_v4()
        ));
        let conn = open_connection(&path).unwrap();
        conn.execute_batch(
            "CREATE TABLE sources (
                 id TEXT PRIMARY KEY,
                 name TEXT NOT NULL,
                 type TEXT NOT NULL,
                 url TEXT,
                 path TEXT,
                 podcast_order TEXT NOT NULL DEFAULT 'newest_first',
                 podcast_age_filter TEXT NOT NULL DEFAULT 'all',
                 parent_source_id TEXT,
                 content_config TEXT,
                 created_at TEXT NOT NULL,
                 updated_at TEXT NOT NULL
             );
             CREATE TABLE programs (
                 id TEXT PRIMARY KEY,
                 name TEXT NOT NULL,
                 default_source_id TEXT NOT NULL,
                 fallback_source_id TEXT NOT NULL,
                 crossfade_ms INTEGER NOT NULL DEFAULT 500,
                 created_at TEXT NOT NULL,
                 updated_at TEXT NOT NULL
             );
             CREATE TABLE program_slots (
                 id TEXT PRIMARY KEY,
                 program_id TEXT NOT NULL REFERENCES programs(id) ON DELETE CASCADE,
                 name TEXT NOT NULL,
                 enabled INTEGER NOT NULL DEFAULT 1,
                 selection_mode TEXT NOT NULL DEFAULT 'queue',
                 start_minute INTEGER NOT NULL,
                 end_minute INTEGER NOT NULL,
                 repeat_hourly INTEGER NOT NULL DEFAULT 0,
                 weekdays TEXT NOT NULL DEFAULT '[0,1,2,3,4,5,6]',
                 end_on_episode_conclude INTEGER NOT NULL DEFAULT 1,
                 sort_order INTEGER NOT NULL DEFAULT 0
             );
             INSERT INTO sources VALUES ('nas_default','NAS','file',NULL,'','newest_first','all',NULL,NULL,'2025-01-01T00:00:00Z','2025-01-01T00:00:00Z');
             INSERT INTO sources VALUES ('br3_live','BR3','radio','https://ex.com/b3',NULL,'newest_first','all',NULL,NULL,'2025-01-01T00:00:00Z','2025-01-01T00:00:00Z');
             INSERT INTO programs VALUES ('standardprogramm','Std','nas_default','br3_live',500,'2025-01-01T00:00:00Z','2025-01-01T00:00:00Z');
             INSERT INTO program_slots VALUES ('legacy-slot','standardprogramm','Legacy',1,'queue',0,5,1,'[0,1,2,3,4]',1,0);",
        )
        .unwrap();
        drop(conn);

        let db = RadioDb::open(path.to_string_lossy().to_string()).unwrap();
        let before = db.get_program("standardprogramm".into()).unwrap();
        assert_eq!(before.slots.len(), 1);
        assert_eq!(before.slots[0].repeat_until_minute, None);

        let updated = db
            .update_program(
                "standardprogramm".into(),
                ProgramUpdateInput {
                    name: "Std".into(),
                    source_ids: vec!["nas_default".into(), "br3_live".into()],
                    crossfade_ms: 500,
                    slots: vec![ProgramSlotInput {
                        id: Some("hourly-slot".into()),
                        name: "Hourly".into(),
                        enabled: true,
                        selection_mode: SelectionMode::Queue,
                        start_minute: 8 * 60,
                        end_minute: 8 * 60 + 10,
                        repeat_hourly: true,
                        repeat_until_minute: Some(18 * 60),
                        weekdays: vec![0, 1, 2, 3, 4],
                        soft_end: true,
                        source_fill_modes: HashMap::new(),
                        sort_order: 0,
                        source_ids: vec!["br3_live".into()],
                    }],
                },
            )
            .unwrap();
        assert_eq!(updated.slots[0].repeat_until_minute, Some(18 * 60));
        let _ = std::fs::remove_file(path);
    }

    #[test]
    fn persistent_conn_memory_wal_and_sync_pragma() {
        use std::ffi::OsStr;

        assert_eq!(
            crate::db_queries::sync_pragma_for(None, false),
            "PRAGMA synchronous=NORMAL;"
        );
        assert_eq!(
            crate::db_queries::sync_pragma_for(Some(OsStr::new("0")), false),
            "PRAGMA synchronous=NORMAL;"
        );
        assert_eq!(
            crate::db_queries::sync_pragma_for(Some(OsStr::new("1")), false),
            "PRAGMA synchronous=OFF;"
        );
        assert_eq!(
            crate::db_queries::sync_pragma_for(None, true),
            "PRAGMA synchronous=OFF;"
        );

        let mem = RadioDb::open_internal(":memory:").unwrap();
        assert_eq!(mem.list_sources().unwrap().len(), 6);
        let prog = mem
            .create_program(ProgramCreateInput {
                name: "MemProg".into(),
                source_ids: vec!["nas_default".into()],
                crossfade_ms: 500,
            })
            .unwrap();
        assert_eq!(mem.get_program(prog.id).unwrap().name, "MemProg");
        assert_eq!(mem.get_fade_settings().unwrap().crossfade_ms, 500);

        let (path, db) = temp_db("wal_fk_pragmas");
        {
            let conn = db.lock_conn();
            let mode: String = conn
                .query_row("PRAGMA journal_mode;", [], |r| r.get(0))
                .unwrap();
            let fk: i64 = conn
                .query_row("PRAGMA foreign_keys;", [], |r| r.get(0))
                .unwrap();
            assert_eq!(mode.to_ascii_lowercase(), "wal");
            assert_eq!(fk, 1);
        }
        let _ = std::fs::remove_file(path);
    }

    #[test]
    fn migrates_legacy_end_on_episode_conclude_losslessly() {
        let (path, _) = temp_db("migrate_slot_fill");
        {
            let conn = Connection::open(&path).unwrap();
            conn.execute_batch(
                "DROP TABLE program_slot_sources;
                 DROP TABLE program_slots;
                 CREATE TABLE program_slots (
                     id TEXT PRIMARY KEY,
                     program_id TEXT NOT NULL REFERENCES programs(id) ON DELETE CASCADE,
                     name TEXT NOT NULL,
                     enabled INTEGER NOT NULL DEFAULT 1,
                     selection_mode TEXT NOT NULL DEFAULT 'queue',
                     start_minute INTEGER NOT NULL,
                     end_minute INTEGER NOT NULL,
                     repeat_hourly INTEGER NOT NULL DEFAULT 0,
                     repeat_until_minute INTEGER,
                     weekdays TEXT NOT NULL DEFAULT '[0,1,2,3,4,5,6]',
                     end_on_episode_conclude INTEGER NOT NULL DEFAULT 1,
                     sort_order INTEGER NOT NULL DEFAULT 0
                 );
                 CREATE TABLE program_slot_sources (
                     id INTEGER PRIMARY KEY AUTOINCREMENT,
                     slot_id TEXT NOT NULL REFERENCES program_slots(id) ON DELETE CASCADE,
                     source_id TEXT NOT NULL REFERENCES sources(id) ON DELETE RESTRICT,
                     position INTEGER NOT NULL DEFAULT 0,
                     UNIQUE (slot_id, source_id)
                 );
                 INSERT INTO sources (id, name, type, parent_source_id, created_at, updated_at)
                 VALUES ('pod_subset', 'Subset', 'podcast', 'ard_0630', '2026-01-01', '2026-01-01');
                 INSERT INTO program_slots VALUES
                     ('s_pod_end', 'standardprogramm', 'PodEnd', 1, 'queue', 480, 495, 0, NULL, '[0,1,2,3,4]', 1, 0),
                     ('s_pod_content', 'standardprogramm', 'PodContent', 1, 'queue', 500, 515, 0, NULL, '[0,1,2,3,4]', 1, 1),
                     ('s_music_end', 'standardprogramm', 'MusicOnly', 1, 'queue', 520, 535, 0, NULL, '[0,1,2,3,4]', 1, 2),
                     ('s_pod_multi', 'standardprogramm', 'PodMulti', 1, 'queue', 540, 555, 0, NULL, '[0,1,2,3,4]', 0, 3);
                 INSERT INTO program_slot_sources (slot_id, source_id, position) VALUES
                     ('s_pod_end', 'ard_0630', 0),
                     ('s_pod_end', 'nas_default', 1),
                     ('s_pod_content', 'pod_subset', 0),
                     ('s_music_end', 'nas_default', 0),
                     ('s_pod_multi', 'ard_0630', 0);",
            )
            .unwrap();
        }
        let db = RadioDb::open(path.to_string_lossy().to_string()).unwrap();
        let prog = db.get_program("standardprogramm".into()).unwrap();
        let by_id: HashMap<String, _> = prog.slots.into_iter().map(|s| (s.id.clone(), s)).collect();

        assert!(by_id["s_pod_end"].soft_end);
        assert_eq!(
            by_id["s_pod_end"].fill_mode_for("ard_0630"),
            PodcastFillMode::EndEarly
        );

        assert!(by_id["s_pod_content"].soft_end);
        assert_eq!(
            by_id["s_pod_content"].fill_mode_for("pod_subset"),
            PodcastFillMode::EndEarly
        );

        assert!(!by_id["s_music_end"].soft_end);
        assert_eq!(
            by_id["s_music_end"].fill_mode_for("nas_default"),
            PodcastFillMode::EndEarly
        );

        assert!(!by_id["s_pod_multi"].soft_end);
        assert_eq!(
            by_id["s_pod_multi"].fill_mode_for("ard_0630"),
            PodcastFillMode::PlayAnother
        );

        let _ = std::fs::remove_file(path);
    }
}
