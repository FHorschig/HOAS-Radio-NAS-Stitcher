use std::collections::{HashMap, HashSet};
use std::path::PathBuf;
use std::sync::Mutex;

use chrono::Utc;
use rusqlite::{params, Connection, ErrorCode, OptionalExtension, Row};
use uuid::Uuid;

use crate::db_schema::{
    ARD_0630_URL, DEFAULT_PROGRAM_ID, DEFAULT_PROGRAM_NAME, DEFAULT_SOURCE_ID,
    FALLBACK_SOURCE_ID, SCHEMA_SQL, SEED_SOURCES,
};
use crate::error::CoreError;
use crate::models::{
    FileMetadataRow, MusicPlayCountEntry, PodcastAgeFilter, PodcastOrder,
    PodcastPlayedEntry, ProgramCreateInput, ProgramDetail, ProgramHistory,
    ProgramSlot, ProgramSlotInput, ProgramSummary, ProgramUpdateInput,
    ProgramsList, RadioHistoryEntry, SelectionMode, Source, SourceInput,
    SourceType,
};

const CHUNK_SIZE: usize = 500;

fn utc_now_iso() -> String {
    Utc::now().to_rfc3339()
}

fn is_constraint_err(err: &rusqlite::Error) -> bool {
    matches!(
        err,
        rusqlite::Error::SqliteFailure(e, _)
            if e.code == ErrorCode::ConstraintViolation
    )
}

fn open_connection(path: &PathBuf) -> Result<Connection, CoreError> {
    let conn = Connection::open(path)?;
    conn.execute_batch("PRAGMA foreign_keys=ON; PRAGMA busy_timeout=5000;")?;
    Ok(conn)
}

fn row_to_source(row: &Row<'_>) -> rusqlite::Result<Source> {
    let raw_type: String = row.get("type")?;
    let raw_order: String = row.get("podcast_order")?;
    let raw_age: String = row.get("podcast_age_filter")?;
    Ok(Source {
        id: row.get("id")?,
        name: row.get("name")?,
        source_type: SourceType::parse(&raw_type),
        url: row.get("url")?,
        path: row.get("path")?,
        podcast_order: PodcastOrder::parse(&raw_order),
        podcast_age_filter: PodcastAgeFilter::parse(&raw_age),
        created_at: row.get("created_at")?,
        updated_at: row.get("updated_at")?,
    })
}

fn fetch_source_conn(
    conn: &Connection,
    source_id: &str,
) -> Result<Option<Source>, CoreError> {
    let mut stmt = conn.prepare("SELECT * FROM sources WHERE id = ?1")?;
    let res = stmt.query_row(params![source_id], row_to_source).optional()?;
    Ok(res)
}

fn fetch_slot_sources(
    conn: &Connection,
    slot_id: &str,
) -> Result<Vec<String>, CoreError> {
    let mut stmt = conn.prepare(
        "SELECT source_id FROM program_slot_sources \
         WHERE slot_id = ?1 ORDER BY position ASC, id ASC",
    )?;
    let rows = stmt.query_map(params![slot_id], |r| r.get::<_, String>(0))?;
    let mut out = Vec::new();
    for item in rows {
        out.push(item?);
    }
    Ok(out)
}

fn fetch_program_detail_conn(
    conn: &Connection,
    program_id: &str,
) -> Result<Option<ProgramDetail>, CoreError> {
    let mut stmt = conn.prepare(
        "SELECT id, name, default_source_id, fallback_source_id, \
         crossfade_ms, created_at, updated_at FROM programs WHERE id = ?1",
    )?;
    let base = stmt
        .query_row(params![program_id], |r| {
            Ok((
                r.get::<_, String>(0)?,
                r.get::<_, String>(1)?,
                r.get::<_, String>(2)?,
                r.get::<_, String>(3)?,
                r.get::<_, i32>(4)?,
                r.get::<_, String>(5)?,
                r.get::<_, String>(6)?,
            ))
        })
        .optional()?;
    let Some((id, name, def_id, fb_id, crossfade_ms, created_at, updated_at)) =
        base
    else {
        return Ok(None);
    };

    let mut slot_stmt = conn.prepare(
        "SELECT id, name, enabled, selection_mode, start_minute, end_minute, \
         repeat_hourly, weekdays, end_on_episode_conclude, sort_order \
         FROM program_slots WHERE program_id = ?1 \
         ORDER BY sort_order ASC, start_minute ASC, id ASC",
    )?;
    let slot_rows = slot_stmt.query_map(params![program_id], |r| {
        Ok((
            r.get::<_, String>(0)?,
            r.get::<_, String>(1)?,
            r.get::<_, i32>(2)?,
            r.get::<_, String>(3)?,
            r.get::<_, i32>(4)?,
            r.get::<_, i32>(5)?,
            r.get::<_, i32>(6)?,
            r.get::<_, String>(7)?,
            r.get::<_, i32>(8)?,
            r.get::<_, i32>(9)?,
        ))
    })?;
    let mut slots = Vec::new();
    for row in slot_rows {
        let (
            slot_id,
            slot_name,
            enabled,
            sel_mode,
            start_min,
            end_min,
            repeat_hourly,
            weekdays_raw,
            end_on_ep,
            sort_order,
        ) = row?;
        let weekdays: Vec<i32> =
            serde_json::from_str(&weekdays_raw).unwrap_or_else(|_| vec![0, 1, 2, 3, 4, 5, 6]);
        let source_ids = fetch_slot_sources(conn, &slot_id)?;
        slots.push(ProgramSlot {
            id: slot_id,
            name: slot_name,
            enabled: enabled != 0,
            selection_mode: SelectionMode::parse(&sel_mode),
            start_minute: start_min,
            end_minute: end_min,
            repeat_hourly: repeat_hourly != 0,
            weekdays,
            end_on_episode_conclude: end_on_ep != 0,
            sort_order,
            source_ids,
        });
    }
    Ok(Some(ProgramDetail {
        id,
        name,
        default_source_id: def_id,
        fallback_source_id: fb_id,
        crossfade_ms,
        created_at,
        updated_at,
        slots,
    }))
}

fn ensure_sources_exist(
    conn: &Connection,
    source_ids: &[String],
) -> Result<(), CoreError> {
    let unique: Vec<&String> = source_ids
        .iter()
        .collect::<HashSet<_>>()
        .into_iter()
        .collect();
    if unique.is_empty() {
        return Ok(());
    }
    let placeholders = vec!["?"; unique.len()].join(",");
    let sql = format!("SELECT COUNT(*) FROM sources WHERE id IN ({placeholders})");
    let count: i64 = conn.query_row(
        &sql,
        rusqlite::params_from_iter(unique.iter()),
        |r| r.get(0),
    )?;
    if count as usize != unique.len() {
        return Err(CoreError::validation(
            "source_not_found",
            "One or more referenced source IDs do not exist",
        ));
    }
    Ok(())
}

fn validate_source_input(input: &SourceInput) -> Result<(), CoreError> {
    if input.name.trim().is_empty() {
        return Err(CoreError::validation("invalid_name", "Source name required"));
    }
    match input.source_type {
        SourceType::Radio | SourceType::Podcast => {
            let url = input.url.as_deref().unwrap_or("").trim();
            if !(url.starts_with("http://") || url.starts_with("https://")) {
                return Err(CoreError::validation(
                    "invalid_url",
                    "HTTP(S) URL required for radio/podcast source",
                ));
            }
        }
        SourceType::File => {
            if input.path.is_none() {
                return Err(CoreError::validation(
                    "invalid_path",
                    "Path or folder URI required for file source",
                ));
            }
        }
    }
    Ok(())
}

fn validate_slot_input(slot: &ProgramSlotInput) -> Result<(), CoreError> {
    if slot.name.trim().is_empty() {
        return Err(CoreError::validation("invalid_slot_name", "Slot name required"));
    }
    if slot.start_minute < 0 || slot.start_minute >= 1440 {
        return Err(CoreError::validation(
            "invalid_time_range",
            "start_minute must be in [0, 1439]",
        ));
    }
    if slot.end_minute <= slot.start_minute || slot.end_minute > 1440 {
        return Err(CoreError::validation(
            "invalid_time_range",
            "end_minute must be in (start_minute, 1440]",
        ));
    }
    if slot.repeat_hourly && slot.end_minute - slot.start_minute > 60 {
        return Err(CoreError::validation(
            "invalid_hourly_duration",
            "Hourly slot duration cannot exceed 60 minutes",
        ));
    }
    if slot.weekdays.is_empty()
        || slot.weekdays.iter().any(|&d| !(0..=6).contains(&d))
    {
        return Err(CoreError::validation(
            "invalid_weekdays",
            "Weekdays must be non-empty and in 0..=6",
        ));
    }
    if slot.source_ids.is_empty() {
        return Err(CoreError::validation(
            "empty_slot_sources",
            "Slot must reference at least one source",
        ));
    }
    Ok(())
}

fn seed_if_empty(conn: &Connection, now: &str) -> Result<(), CoreError> {
    let count: i64 =
        conn.query_row("SELECT COUNT(*) FROM sources", [], |r| r.get(0))?;
    if count > 0 {
        return Ok(());
    }
    for s in SEED_SOURCES {
        conn.execute(
            "INSERT INTO sources (id, name, type, url, path, podcast_order, \
             podcast_age_filter, created_at, updated_at) \
             VALUES (?1, ?2, ?3, ?4, ?5, ?6, ?7, ?8, ?9)",
            params![
                s.id,
                s.name,
                s.source_type,
                s.url,
                s.path,
                s.podcast_order,
                s.podcast_age_filter,
                now,
                now
            ],
        )?;
    }
    conn.execute(
        "INSERT INTO programs (id, name, default_source_id, \
         fallback_source_id, crossfade_ms, created_at, updated_at) \
         VALUES (?1, ?2, ?3, ?4, 500, ?5, ?6)",
        params![
            DEFAULT_PROGRAM_ID,
            DEFAULT_PROGRAM_NAME,
            DEFAULT_SOURCE_ID,
            FALLBACK_SOURCE_ID,
            now,
            now
        ],
    )?;
    conn.execute(
        "INSERT OR REPLACE INTO settings (key, value) VALUES (?1, ?2)",
        params!["active_program_id", DEFAULT_PROGRAM_ID],
    )?;
    conn.execute(
        "INSERT OR IGNORE INTO settings (key, value) VALUES (?1, ?2)",
        params!["language", "de"],
    )?;
    Ok(())
}

fn backfill_seed_urls(conn: &Connection, now: &str) -> Result<(), CoreError> {
    conn.execute(
        "UPDATE sources SET url = ?1, updated_at = ?2 \
         WHERE id = 'ard_0630' AND (url IS NULL OR TRIM(url) = '')",
        params![ARD_0630_URL, now],
    )?;
    Ok(())
}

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
        Ok(())
    }
}

#[uniffi::export]
impl RadioDb {
    #[uniffi::constructor]
    pub fn open(db_path: String) -> Result<Self, CoreError> {
        Self::open_internal(&db_path)
    }

    pub fn get_setting(
        &self,
        key: String,
        default_value: String,
    ) -> Result<String, CoreError> {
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
        let val = self.get_setting("language".to_string(), "de".to_string())?;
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
        self.get_setting(
            "active_program_id".to_string(),
            DEFAULT_PROGRAM_ID.to_string(),
        )
    }

    pub fn set_active_program_id(
        &self,
        program_id: String,
    ) -> Result<ProgramDetail, CoreError> {
        let _guard = self.lock.lock().unwrap();
        let conn = open_connection(&self.path)?;
        let detail = fetch_program_detail_conn(&conn, &program_id)?.ok_or_else(
            || CoreError::not_found("program_not_found", &program_id),
        )?;
        conn.execute(
            "INSERT OR REPLACE INTO settings (key, value) VALUES ('active_program_id', ?1)",
            params![program_id],
        )?;
        Ok(detail)
    }

    pub fn list_sources(&self) -> Result<Vec<Source>, CoreError> {
        let conn = open_connection(&self.path)?;
        let mut stmt = conn.prepare(
            "SELECT * FROM sources ORDER BY created_at ASC, name ASC",
        )?;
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
        fetch_source_conn(&conn, &id)?
            .ok_or_else(|| CoreError::Db { detail: "Insert source failed".to_string() })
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
        let changed = match conn
            .execute("DELETE FROM sources WHERE id = ?1", params![source_id])
        {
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
            Ok(ProgramSummary {
                id: r.get(0)?,
                name: r.get(1)?,
                default_source_id: r.get(2)?,
                fallback_source_id: r.get(3)?,
                crossfade_ms: r.get(4)?,
                slot_count: r.get(5)?,
            })
        })?;
        let mut programs = Vec::new();
        for item in rows {
            programs.push(item?);
        }
        let active_id: Option<String> = conn
            .query_row(
                "SELECT value FROM settings WHERE key = 'active_program_id'",
                [],
                |r| r.get(0),
            )
            .optional()?;
        Ok(ProgramsList {
            active_program_id: active_id
                .unwrap_or_else(|| DEFAULT_PROGRAM_ID.to_string()),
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

    pub fn create_program(
        &self,
        input: ProgramCreateInput,
    ) -> Result<ProgramDetail, CoreError> {
        if input.name.trim().is_empty() {
            return Err(CoreError::validation("invalid_name", "Program name required"));
        }
        if !(0..=10000).contains(&input.crossfade_ms) {
            return Err(CoreError::validation(
                "invalid_crossfade",
                "crossfade_ms must be in 0..=10000",
            ));
        }
        let _guard = self.lock.lock().unwrap();
        let conn = open_connection(&self.path)?;
        ensure_sources_exist(
            &conn,
            &[
                input.default_source_id.clone(),
                input.fallback_source_id.clone(),
            ],
        )?;
        let prog_id = Uuid::new_v4().to_string();
        let now = utc_now_iso();
        conn.execute(
            "INSERT INTO programs (id, name, default_source_id, \
             fallback_source_id, crossfade_ms, created_at, updated_at) \
             VALUES (?1, ?2, ?3, ?4, ?5, ?6, ?7)",
            params![
                prog_id,
                input.name.trim(),
                input.default_source_id,
                input.fallback_source_id,
                input.crossfade_ms,
                now,
                now
            ],
        )?;
        fetch_program_detail_conn(&conn, &prog_id)?
            .ok_or_else(|| CoreError::Db { detail: "Insert program failed".to_string() })
    }

    pub fn update_program(
        &self,
        program_id: String,
        input: ProgramUpdateInput,
    ) -> Result<ProgramDetail, CoreError> {
        if input.name.trim().is_empty() {
            return Err(CoreError::validation("invalid_name", "Program name required"));
        }
        if !(0..=10000).contains(&input.crossfade_ms) {
            return Err(CoreError::validation(
                "invalid_crossfade",
                "crossfade_ms must be in 0..=10000",
            ));
        }
        let mut refs = vec![
            input.default_source_id.clone(),
            input.fallback_source_id.clone(),
        ];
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
                input.default_source_id,
                input.fallback_source_id,
                input.crossfade_ms,
                now,
                program_id
            ],
        )?;
        if changed == 0 {
            return Err(CoreError::not_found("program_not_found", program_id));
        }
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
        let total: i64 =
            tx.query_row("SELECT COUNT(*) FROM programs", [], |r| r.get(0))?;
        if total <= 1 {
            return Err(CoreError::validation(
                "cannot_delete_last_program",
                "Cannot delete the last remaining program",
            ));
        }
        let changed = tx.execute(
            "DELETE FROM programs WHERE id = ?1",
            params![program_id],
        )?;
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

    // --- Play history & votes ---

    pub fn start_radio_history(
        &self,
        program_id: String,
        source_id: String,
    ) -> Result<i64, CoreError> {
        let _guard = self.lock.lock().unwrap();
        let conn = open_connection(&self.path)?;
        let now = utc_now_iso();
        conn.execute(
            "INSERT INTO radio_history (program_id, source_id, started_at, ended_at) \
             VALUES (?1, ?2, ?3, ?4)",
            params![program_id, source_id, now, now],
        )?;
        Ok(conn.last_insert_rowid())
    }

    pub fn update_radio_history(&self, row_id: i64) -> Result<(), CoreError> {
        let _guard = self.lock.lock().unwrap();
        let conn = open_connection(&self.path)?;
        let now = utc_now_iso();
        conn.execute(
            "UPDATE radio_history SET ended_at = ?1 WHERE id = ?2",
            params![now, row_id],
        )?;
        Ok(())
    }

    pub fn increment_music_play(
        &self,
        program_id: String,
        source_id: Option<String>,
        file_path: String,
    ) -> Result<(), CoreError> {
        let _guard = self.lock.lock().unwrap();
        let conn = open_connection(&self.path)?;
        let now = utc_now_iso();
        conn.execute(
            "INSERT INTO music_play_counts \
             (program_id, source_id, file_path, play_count, last_played_at) \
             VALUES (?1, ?2, ?3, 1, ?4) \
             ON CONFLICT(program_id, file_path) DO UPDATE SET \
             source_id = excluded.source_id, \
             play_count = music_play_counts.play_count + 1, \
             last_played_at = excluded.last_played_at",
            params![program_id, source_id, file_path, now],
        )?;
        Ok(())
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
        let now = utc_now_iso();
        conn.execute(
            "INSERT OR IGNORE INTO podcast_played_episodes \
             (program_id, source_id, episode_guid, episode_title, \
              episode_url, published_at, played_at) \
             VALUES (?1, ?2, ?3, ?4, ?5, ?6, ?7)",
            params![
                program_id,
                source_id,
                episode_guid,
                episode_title,
                episode_url,
                published_at,
                now
            ],
        )?;
        Ok(())
    }

    pub fn get_played_guids(
        &self,
        program_id: String,
        source_id: String,
    ) -> Result<Vec<String>, CoreError> {
        let conn = open_connection(&self.path)?;
        let mut stmt = conn.prepare(
            "SELECT episode_guid FROM podcast_played_episodes \
             WHERE program_id = ?1 AND source_id = ?2",
        )?;
        let rows = stmt.query_map(params![program_id, source_id], |r| {
            r.get::<_, String>(0)
        })?;
        let mut out = Vec::new();
        for item in rows {
            out.push(item?);
        }
        Ok(out)
    }

    pub fn upsert_vote(
        &self,
        program_id: String,
        file_path: String,
        source_id: Option<String>,
        vote: i32,
    ) -> Result<(), CoreError> {
        let clamped = if vote < 0 {
            -1
        } else if vote > 0 {
            1
        } else {
            0
        };
        let _guard = self.lock.lock().unwrap();
        let conn = open_connection(&self.path)?;
        let now = utc_now_iso();
        match conn.execute(
            "INSERT INTO song_votes \
             (program_id, file_path, source_id, vote, updated_at) \
             VALUES (?1, ?2, ?3, ?4, ?5) \
             ON CONFLICT(program_id, file_path) DO UPDATE SET \
             source_id = excluded.source_id, \
             vote = excluded.vote, \
             updated_at = excluded.updated_at",
            params![program_id, file_path, source_id, clamped, now],
        ) {
            Ok(_) => Ok(()),
            Err(err) if is_constraint_err(&err) => {
                Err(CoreError::not_found("program_not_found", program_id))
            }
            Err(err) => Err(err.into()),
        }
    }

    pub fn get_vote(
        &self,
        program_id: String,
        file_path: String,
    ) -> Result<i32, CoreError> {
        let conn = open_connection(&self.path)?;
        let val: Option<i32> = conn
            .query_row(
                "SELECT vote FROM song_votes WHERE program_id = ?1 AND file_path = ?2",
                params![program_id, file_path],
                |r| r.get(0),
            )
            .optional()?;
        Ok(match val {
            Some(v) if v < 0 => -1,
            Some(v) if v > 0 => 1,
            _ => 0,
        })
    }

    pub fn get_program_history(
        &self,
        program_id: String,
    ) -> Result<ProgramHistory, CoreError> {
        let conn = open_connection(&self.path)?;
        let exists: Option<i32> = conn
            .query_row(
                "SELECT 1 FROM programs WHERE id = ?1",
                params![program_id],
                |r| r.get(0),
            )
            .optional()?;
        if exists.is_none() {
            return Err(CoreError::not_found("program_not_found", program_id));
        }

        let mut r_stmt = conn.prepare(
            "SELECT source_id, started_at, ended_at FROM radio_history \
             WHERE program_id = ?1 ORDER BY started_at DESC LIMIT 50",
        )?;
        let radio = r_stmt
            .query_map(params![program_id], |r| {
                Ok(RadioHistoryEntry {
                    source_id: r.get(0)?,
                    started_at: r.get(1)?,
                    ended_at: r.get(2)?,
                })
            })?
            .collect::<Result<Vec<_>, _>>()?;

        let mut m_stmt = conn.prepare(
            "SELECT file_path, source_id, play_count, last_played_at \
             FROM music_play_counts WHERE program_id = ?1 \
             ORDER BY play_count DESC, last_played_at DESC LIMIT 50",
        )?;
        let music = m_stmt
            .query_map(params![program_id], |r| {
                Ok(MusicPlayCountEntry {
                    file_path: r.get(0)?,
                    source_id: r.get(1)?,
                    play_count: r.get(2)?,
                    last_played_at: r.get(3)?,
                })
            })?
            .collect::<Result<Vec<_>, _>>()?;

        let mut p_stmt = conn.prepare(
            "SELECT source_id, episode_guid, episode_title, episode_url, \
             published_at, played_at FROM podcast_played_episodes \
             WHERE program_id = ?1 ORDER BY played_at DESC LIMIT 50",
        )?;
        let podcasts = p_stmt
            .query_map(params![program_id], |r| {
                Ok(PodcastPlayedEntry {
                    source_id: r.get(0)?,
                    episode_guid: r.get(1)?,
                    episode_title: r.get(2)?,
                    episode_url: r.get(3)?,
                    published_at: r.get(4)?,
                    played_at: r.get(5)?,
                })
            })?
            .collect::<Result<Vec<_>, _>>()?;

        Ok(ProgramHistory {
            radio,
            music,
            podcasts,
        })
    }

    // --- File metadata cache ---

    pub fn get_file_metadata(
        &self,
        file_path: String,
    ) -> Result<Option<FileMetadataRow>, CoreError> {
        let conn = open_connection(&self.path)?;
        let row = conn
            .query_row(
                "SELECT file_path, mtime_ns, file_size, duration_sec \
                 FROM file_metadata WHERE file_path = ?1",
                params![file_path],
                |r| {
                    Ok(FileMetadataRow {
                        file_path: r.get(0)?,
                        mtime_ns: r.get(1)?,
                        file_size: r.get(2)?,
                        duration_sec: r.get(3)?,
                    })
                },
            )
            .optional()?;
        Ok(row)
    }

    pub fn get_file_metadata_many(
        &self,
        file_paths: Vec<String>,
    ) -> Result<HashMap<String, FileMetadataRow>, CoreError> {
        if file_paths.is_empty() {
            return Ok(HashMap::new());
        }
        let conn = open_connection(&self.path)?;
        let mut out = HashMap::new();
        for chunk in file_paths.chunks(CHUNK_SIZE) {
            let marks = vec!["?"; chunk.len()].join(",");
            let sql = format!(
                "SELECT file_path, mtime_ns, file_size, duration_sec \
                 FROM file_metadata WHERE file_path IN ({marks})"
            );
            let mut stmt = conn.prepare(&sql)?;
            let rows = stmt.query_map(
                rusqlite::params_from_iter(chunk.iter()),
                |r| {
                    Ok(FileMetadataRow {
                        file_path: r.get(0)?,
                        mtime_ns: r.get(1)?,
                        file_size: r.get(2)?,
                        duration_sec: r.get(3)?,
                    })
                },
            )?;
            for item in rows {
                let row = item?;
                out.insert(row.file_path.clone(), row);
            }
        }
        Ok(out)
    }

    pub fn upsert_file_metadata_many(
        &self,
        rows: Vec<FileMetadataRow>,
    ) -> Result<(), CoreError> {
        if rows.is_empty() {
            return Ok(());
        }
        let _guard = self.lock.lock().unwrap();
        let mut conn = open_connection(&self.path)?;
        let tx = conn.transaction()?;
        let now = utc_now_iso();
        {
            let mut stmt = tx.prepare(
                "INSERT INTO file_metadata \
                 (file_path, mtime_ns, file_size, duration_sec, updated_at) \
                 VALUES (?1, ?2, ?3, ?4, ?5) \
                 ON CONFLICT(file_path) DO UPDATE SET \
                 mtime_ns = excluded.mtime_ns, \
                 file_size = excluded.file_size, \
                 duration_sec = excluded.duration_sec, \
                 updated_at = excluded.updated_at",
            )?;
            for r in rows {
                stmt.execute(params![
                    r.file_path,
                    r.mtime_ns,
                    r.file_size,
                    r.duration_sec,
                    now
                ])?;
            }
        }
        tx.commit()?;
        Ok(())
    }
}

#[cfg(test)]
mod tests {
    use super::*;

    fn temp_db(name: &str) -> (PathBuf, RadioDb) {
        let path = std::env::temp_dir()
            .join(format!("radio_core_test_{name}_{}.db", Uuid::new_v4()));
        let db = RadioDb::open(path.to_string_lossy().to_string()).unwrap();
        (path, db)
    }

    #[test]
    fn seeds_defaults_and_enforces_constraints() {
        let (path, db) = temp_db("seed");
        let sources = db.list_sources().unwrap();
        assert_eq!(sources.len(), 6);
        let ard = db.get_source("ard_0630".to_string()).unwrap().unwrap();
        assert_eq!(ard.url.as_deref(), Some(ARD_0630_URL));

        // Cannot delete source referenced by Standardprogramm
        let err = db.delete_source("nas_default".to_string()).unwrap_err();
        assert!(matches!(err, CoreError::InUse { .. }));

        // Cannot delete last program
        let err = db
            .delete_program("standardprogramm".to_string())
            .unwrap_err();
        assert!(matches!(err, CoreError::Validation { .. }));

        // Create second program, update slots, and delete
        let p2 = db
            .create_program(ProgramCreateInput {
                name: "Test Program".to_string(),
                default_source_id: "nas_default".to_string(),
                fallback_source_id: "br3_live".to_string(),
                crossfade_ms: 800,
            })
            .unwrap();
        let updated = db
            .update_program(
                p2.id.clone(),
                ProgramUpdateInput {
                    name: "Test Program Edited".to_string(),
                    default_source_id: "nas_default".to_string(),
                    fallback_source_id: "br3_live".to_string(),
                    crossfade_ms: 1000,
                    slots: vec![ProgramSlotInput {
                        id: Some("slot-1".to_string()),
                        name: "Morning News".to_string(),
                        enabled: true,
                        selection_mode: SelectionMode::Queue,
                        start_minute: 480,
                        end_minute: 495,
                        repeat_hourly: false,
                        weekdays: vec![0, 1, 2, 3, 4],
                        end_on_episode_conclude: true,
                        sort_order: 0,
                        source_ids: vec!["ard_0630".to_string()],
                    }],
                },
            )
            .unwrap();
        assert_eq!(updated.slots.len(), 1);
        assert_eq!(updated.slots[0].id, "slot-1");

        // Votes, history, metadata
        db.upsert_vote(
            p2.id.clone(),
            "song.mp3".to_string(),
            Some("nas_default".to_string()),
            1,
        )
        .unwrap();
        assert_eq!(
            db.get_vote(p2.id.clone(), "song.mp3".to_string()).unwrap(),
            1
        );
        db.upsert_file_metadata_many(vec![FileMetadataRow {
            file_path: "song.mp3".to_string(),
            mtime_ns: 123,
            file_size: 456,
            duration_sec: Some(215.5),
        }])
        .unwrap();
        let meta = db
            .get_file_metadata("song.mp3".to_string())
            .unwrap()
            .unwrap();
        assert_eq!(meta.duration_sec, Some(215.5));

        let switched = db.delete_program(p2.id).unwrap();
        assert!(!switched);

        let _ = std::fs::remove_file(path);
    }
}
