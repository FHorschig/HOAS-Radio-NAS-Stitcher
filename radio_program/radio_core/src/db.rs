use std::collections::{HashMap, HashSet};
use std::path::PathBuf;
use std::sync::Mutex;

use rusqlite::{params, OptionalExtension};
use uuid::Uuid;

use crate::db_history;
use crate::db_queries::{
    backfill_program_sources, backfill_seed_urls, ensure_sources_exist, fetch_program_detail_conn,
    fetch_program_sources, fetch_source_conn, is_constraint_err, normalize_program_sources,
    open_connection, replace_program_sources, row_to_source, seed_if_empty, utc_now_iso,
    validate_slot_input, validate_source_input,
};
use crate::db_schema::{DEFAULT_PROGRAM_ID, SCHEMA_SQL};
use crate::error::CoreError;
use crate::models::{
    FileMetadataRow, ProgramCreateInput, ProgramDetail, ProgramHistory, ProgramSummary,
    ProgramUpdateInput, ProgramsList, Source, SourceInput,
};

#[derive(uniffi::Object)]
pub struct RadioDb {
    path: PathBuf,
    lock: Mutex<()>,
}

impl RadioDb {
    pub fn open_internal(db_path: &str) -> Result<Self, CoreError> {
        let path = PathBuf::from(db_path);
        if let Some(parent) = path.parent() {
            if !parent.as_os_str().is_empty() {
                std::fs::create_dir_all(parent).map_err(|e| CoreError::Db {
                    detail: e.to_string(),
                })?;
            }
        }
        let db = Self {
            path,
            lock: Mutex::new(()),
        };
        db.init_schema()?;
        Ok(db)
    }

    fn init_schema(&self) -> Result<(), CoreError> {
        let _guard = self.lock.lock().unwrap();
        let conn = open_connection(&self.path)?;
        conn.execute_batch("PRAGMA journal_mode=WAL;")?;
        conn.execute_batch(SCHEMA_SQL)?;
        let now = utc_now_iso();
        seed_if_empty(&conn, &now)?;
        backfill_seed_urls(&conn, &now)?;
        backfill_program_sources(&conn)?;
        Ok(())
    }
}

#[uniffi::export]
impl RadioDb {
    #[uniffi::constructor]
    pub fn open(db_path: String) -> Result<Self, CoreError> {
        Self::open_internal(&db_path)
    }

    pub fn get_setting(&self, key: String, default_value: String) -> Result<String, CoreError> {
        let conn = open_connection(&self.path)?;
        let val: Option<String> = conn
            .query_row(
                "SELECT value FROM settings WHERE key = ?1",
                params![key],
                |r| r.get(0),
            )
            .optional()?;
        Ok(val.unwrap_or(default_value))
    }

    pub fn get_language(&self) -> Result<String, CoreError> {
        let val = self.get_setting("language".into(), "de".into())?;
        Ok(if val == "en" { "en" } else { "de" }.to_string())
    }

    pub fn set_language(&self, language: String) -> Result<String, CoreError> {
        let lang = if language == "en" { "en" } else { "de" }.to_string();
        let _guard = self.lock.lock().unwrap();
        let conn = open_connection(&self.path)?;
        conn.execute(
            "INSERT OR REPLACE INTO settings (key, value) VALUES ('language', ?1)",
            params![lang],
        )?;
        Ok(lang)
    }

    pub fn get_active_program_id(&self) -> Result<String, CoreError> {
        self.get_setting("active_program_id".into(), DEFAULT_PROGRAM_ID.into())
    }

    pub fn set_active_program_id(&self, program_id: String) -> Result<ProgramDetail, CoreError> {
        let _guard = self.lock.lock().unwrap();
        let conn = open_connection(&self.path)?;
        let detail = fetch_program_detail_conn(&conn, &program_id)?
            .ok_or_else(|| CoreError::not_found("program_not_found", &program_id))?;
        conn.execute(
            "INSERT OR REPLACE INTO settings (key, value) VALUES ('active_program_id', ?1)",
            params![program_id],
        )?;
        Ok(detail)
    }

    pub fn list_sources(&self) -> Result<Vec<Source>, CoreError> {
        let conn = open_connection(&self.path)?;
        let mut stmt = conn.prepare("SELECT * FROM sources ORDER BY created_at ASC, name ASC")?;
        let rows = stmt.query_map([], row_to_source)?;
        let mut out = Vec::new();
        for item in rows {
            out.push(item?);
        }
        Ok(out)
    }

    pub fn get_source(&self, source_id: String) -> Result<Option<Source>, CoreError> {
        let conn = open_connection(&self.path)?;
        fetch_source_conn(&conn, &source_id)
    }

    pub fn create_source(&self, input: SourceInput) -> Result<Source, CoreError> {
        validate_source_input(&input)?;
        let _guard = self.lock.lock().unwrap();
        let conn = open_connection(&self.path)?;
        let id = Uuid::new_v4().to_string();
        let now = utc_now_iso();
        conn.execute(
            "INSERT INTO sources (id, name, type, url, path, podcast_order, \
             podcast_age_filter, created_at, updated_at) \
             VALUES (?1, ?2, ?3, ?4, ?5, ?6, ?7, ?8, ?9)",
            params![
                id,
                input.name.trim(),
                input.source_type.as_str(),
                input.url,
                input.path,
                input.podcast_order.as_str(),
                input.podcast_age_filter.as_str(),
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
        validate_source_input(&input)?;
        let _guard = self.lock.lock().unwrap();
        let conn = open_connection(&self.path)?;
        let now = utc_now_iso();
        let changed = conn.execute(
            "UPDATE sources SET name = ?1, type = ?2, url = ?3, path = ?4, \
             podcast_order = ?5, podcast_age_filter = ?6, updated_at = ?7 \
             WHERE id = ?8",
            params![
                input.name.trim(),
                input.source_type.as_str(),
                input.url,
                input.path,
                input.podcast_order.as_str(),
                input.podcast_age_filter.as_str(),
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
        let _guard = self.lock.lock().unwrap();
        let conn = open_connection(&self.path)?;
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
        let conn = open_connection(&self.path)?;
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
        let conn = open_connection(&self.path)?;
        fetch_program_detail_conn(&conn, &program_id)?
            .ok_or_else(|| CoreError::not_found("program_not_found", program_id))
    }

    pub fn get_active_program(&self) -> Result<ProgramDetail, CoreError> {
        let active_id = self.get_active_program_id()?;
        let conn = open_connection(&self.path)?;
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
        if !(0..=10000).contains(&input.crossfade_ms) {
            return Err(CoreError::validation(
                "invalid_crossfade",
                "crossfade_ms must be in 0..=10000",
            ));
        }
        let normalized = normalize_program_sources(&input.source_ids)?;
        let default_source_id = normalized[0].clone();
        let fallback_source_id = normalized
            .get(1)
            .cloned()
            .unwrap_or_else(|| default_source_id.clone());

        let _guard = self.lock.lock().unwrap();
        let mut conn = open_connection(&self.path)?;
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
        if !(0..=10000).contains(&input.crossfade_ms) {
            return Err(CoreError::validation(
                "invalid_crossfade",
                "crossfade_ms must be in 0..=10000",
            ));
        }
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

        let _guard = self.lock.lock().unwrap();
        let mut conn = open_connection(&self.path)?;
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
                 weekdays, end_on_episode_conclude, sort_order) \
                 VALUES (?1, ?2, ?3, ?4, ?5, ?6, ?7, ?8, ?9, ?10, ?11)",
                params![
                    slot_id,
                    program_id,
                    slot.name.trim(),
                    i32::from(slot.enabled),
                    slot.selection_mode.as_str(),
                    slot.start_minute,
                    slot.end_minute,
                    i32::from(slot.repeat_hourly),
                    weekdays_json,
                    i32::from(slot.end_on_episode_conclude),
                    sort_order
                ],
            )?;
            let mut seen_src = HashSet::new();
            let mut pos = 0i32;
            for src_id in &slot.source_ids {
                if seen_src.insert(src_id.clone()) {
                    tx.execute(
                        "INSERT INTO program_slot_sources (slot_id, source_id, position) \
                         VALUES (?1, ?2, ?3)",
                        params![slot_id, src_id, pos],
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
        let _guard = self.lock.lock().unwrap();
        let mut conn = open_connection(&self.path)?;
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
        let _guard = self.lock.lock().unwrap();
        let conn = open_connection(&self.path)?;
        db_history::start_radio(&conn, &program_id, &source_id)
    }

    pub fn update_radio_history(&self, row_id: i64) -> Result<(), CoreError> {
        let _guard = self.lock.lock().unwrap();
        let conn = open_connection(&self.path)?;
        db_history::update_radio(&conn, row_id)
    }

    pub fn increment_music_play(
        &self,
        program_id: String,
        source_id: Option<String>,
        file_path: String,
    ) -> Result<(), CoreError> {
        let _guard = self.lock.lock().unwrap();
        let conn = open_connection(&self.path)?;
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
        let _guard = self.lock.lock().unwrap();
        let conn = open_connection(&self.path)?;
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
        let conn = open_connection(&self.path)?;
        db_history::get_played_guids(&conn, &program_id, &source_id)
    }

    pub fn upsert_podcast_progress(
        &self,
        program_id: String,
        source_id: String,
        episode_guid: String,
        position_sec: f64,
        duration_sec: Option<f64>,
    ) -> Result<(), CoreError> {
        let _guard = self.lock.lock().unwrap();
        let conn = open_connection(&self.path)?;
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
        let conn = open_connection(&self.path)?;
        db_history::get_podcast_progress(&conn, &program_id, &source_id, &episode_guid)
    }

    pub fn clear_podcast_progress(
        &self,
        program_id: String,
        source_id: String,
        episode_guid: String,
    ) -> Result<(), CoreError> {
        let _guard = self.lock.lock().unwrap();
        let conn = open_connection(&self.path)?;
        db_history::clear_podcast_progress(&conn, &program_id, &source_id, &episode_guid)
    }

    pub fn upsert_vote(
        &self,
        program_id: String,
        file_path: String,
        source_id: Option<String>,
        vote: i32,
    ) -> Result<(), CoreError> {
        let _guard = self.lock.lock().unwrap();
        let conn = open_connection(&self.path)?;
        db_history::upsert_vote(&conn, &program_id, &file_path, source_id.as_deref(), vote)
    }

    pub fn get_vote(&self, program_id: String, file_path: String) -> Result<i32, CoreError> {
        let conn = open_connection(&self.path)?;
        db_history::get_vote(&conn, &program_id, &file_path)
    }

    pub fn get_program_history(&self, program_id: String) -> Result<ProgramHistory, CoreError> {
        let conn = open_connection(&self.path)?;
        db_history::get_program_history(&conn, &program_id)
    }

    pub fn get_file_metadata(
        &self,
        file_path: String,
    ) -> Result<Option<FileMetadataRow>, CoreError> {
        let conn = open_connection(&self.path)?;
        db_history::get_file_metadata(&conn, &file_path)
    }

    pub fn get_file_metadata_many(
        &self,
        file_paths: Vec<String>,
    ) -> Result<HashMap<String, FileMetadataRow>, CoreError> {
        let conn = open_connection(&self.path)?;
        db_history::get_file_metadata_many(&conn, &file_paths)
    }

    pub fn upsert_file_metadata_many(&self, rows: Vec<FileMetadataRow>) -> Result<(), CoreError> {
        let _guard = self.lock.lock().unwrap();
        let mut conn = open_connection(&self.path)?;
        db_history::upsert_file_metadata_many(&mut conn, &rows)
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
                        weekdays: vec![0, 1, 2, 3, 4],
                        end_on_episode_conclude: true,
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

        db.upsert_vote(p2.id.clone(), "a.mp3".into(), Some("nas_default".into()), 5)
            .unwrap();
        assert_eq!(db.get_vote(p2.id.clone(), "a.mp3".into()).unwrap(), 1);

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
}
