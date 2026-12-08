use std::collections::HashSet;
use std::path::Path;

use chrono::Utc;
use rusqlite::{params, Connection, ErrorCode, OptionalExtension, Row};

use crate::db_schema::{
    ARD_0630_URL, DEFAULT_PROGRAM_ID, DEFAULT_PROGRAM_NAME, DEFAULT_SOURCE_ID, FALLBACK_SOURCE_ID,
    SEED_SOURCES,
};
use crate::error::CoreError;
use crate::models::{
    PodcastAgeFilter, PodcastOrder, ProgramDetail, ProgramSlot, ProgramSlotInput, SelectionMode,
    Source, SourceInput, SourceType,
};

pub fn utc_now_iso() -> String {
    Utc::now().to_rfc3339()
}

pub fn is_constraint_err(err: &rusqlite::Error) -> bool {
    matches!(
        err,
        rusqlite::Error::SqliteFailure(e, _) if e.code == ErrorCode::ConstraintViolation
    )
}

pub fn open_connection(path: &Path) -> Result<Connection, CoreError> {
    let conn = Connection::open(path)?;
    conn.execute_batch("PRAGMA foreign_keys=ON; PRAGMA busy_timeout=5000;")?;
    Ok(conn)
}

pub fn row_to_source(row: &Row<'_>) -> rusqlite::Result<Source> {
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

pub fn fetch_source_conn(conn: &Connection, source_id: &str) -> Result<Option<Source>, CoreError> {
    let mut stmt = conn.prepare("SELECT * FROM sources WHERE id = ?1")?;
    let res = stmt
        .query_row(params![source_id], row_to_source)
        .optional()?;
    Ok(res)
}

fn fetch_slot_sources(conn: &Connection, slot_id: &str) -> Result<Vec<String>, CoreError> {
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

pub fn normalize_program_sources(source_ids: &[String]) -> Result<Vec<String>, CoreError> {
    let mut seen = HashSet::new();
    let mut out = Vec::new();
    for raw in source_ids {
        let trimmed = raw.trim();
        if !trimmed.is_empty() && seen.insert(trimmed.to_string()) {
            out.push(trimmed.to_string());
        }
    }
    if out.is_empty() {
        return Err(CoreError::validation(
            "empty_program_sources",
            "Program must reference at least one source",
        ));
    }
    Ok(out)
}

pub fn fetch_program_sources(
    conn: &Connection,
    program_id: &str,
    default_id: &str,
    fallback_id: &str,
) -> Result<Vec<String>, CoreError> {
    let mut stmt = conn.prepare(
        "SELECT source_id FROM program_sources \
         WHERE program_id = ?1 ORDER BY position ASC, id ASC",
    )?;
    let rows = stmt.query_map(params![program_id], |r| r.get::<_, String>(0))?;
    let mut out = Vec::new();
    for item in rows {
        out.push(item?);
    }
    if out.is_empty() {
        if !default_id.is_empty() {
            out.push(default_id.to_string());
        }
        if !fallback_id.is_empty() && fallback_id != default_id {
            out.push(fallback_id.to_string());
        }
    }
    Ok(out)
}

pub fn replace_program_sources(
    conn: &Connection,
    program_id: &str,
    source_ids: &[String],
) -> Result<(), CoreError> {
    conn.execute(
        "DELETE FROM program_sources WHERE program_id = ?1",
        params![program_id],
    )?;
    for (pos, src_id) in source_ids.iter().enumerate() {
        conn.execute(
            "INSERT INTO program_sources (program_id, source_id, position) \
             VALUES (?1, ?2, ?3)",
            params![program_id, src_id, pos as i32],
        )?;
    }
    Ok(())
}

pub fn backfill_program_sources(conn: &Connection) -> Result<(), CoreError> {
    let mut stmt = conn.prepare(
        "SELECT id, default_source_id, fallback_source_id FROM programs \
         WHERE NOT EXISTS (SELECT 1 FROM program_sources ps WHERE ps.program_id = programs.id)",
    )?;
    let rows = stmt.query_map([], |r| {
        Ok((
            r.get::<_, String>(0)?,
            r.get::<_, String>(1)?,
            r.get::<_, String>(2)?,
        ))
    })?;
    let mut legacy = Vec::new();
    for item in rows {
        legacy.push(item?);
    }
    for (pid, def_id, fb_id) in legacy {
        let mut ids = vec![def_id.clone()];
        if fb_id != def_id && !fb_id.is_empty() {
            ids.push(fb_id);
        }
        replace_program_sources(conn, &pid, &ids)?;
    }
    Ok(())
}

pub fn fetch_program_detail_conn(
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
    let Some((
        id,
        name,
        default_source_id,
        fallback_source_id,
        crossfade_ms,
        created_at,
        updated_at,
    )) = base
    else {
        return Ok(None);
    };

    let source_ids = fetch_program_sources(conn, &id, &default_source_id, &fallback_source_id)?;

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
            start_minute,
            end_minute,
            repeat_hourly,
            weekdays_raw,
            end_on_ep,
            sort_order,
        ) = row?;
        let weekdays: Vec<i32> =
            serde_json::from_str(&weekdays_raw).unwrap_or_else(|_| vec![0, 1, 2, 3, 4, 5, 6]);
        let slot_source_ids = fetch_slot_sources(conn, &slot_id)?;
        slots.push(ProgramSlot {
            id: slot_id,
            name: slot_name,
            enabled: enabled != 0,
            selection_mode: SelectionMode::parse(&sel_mode),
            start_minute,
            end_minute,
            repeat_hourly: repeat_hourly != 0,
            weekdays,
            end_on_episode_conclude: end_on_ep != 0,
            sort_order,
            source_ids: slot_source_ids,
        });
    }
    Ok(Some(ProgramDetail {
        id,
        name,
        default_source_id,
        fallback_source_id,
        source_ids,
        crossfade_ms,
        created_at,
        updated_at,
        slots,
    }))
}

pub fn ensure_sources_exist(conn: &Connection, source_ids: &[String]) -> Result<(), CoreError> {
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
    let count: i64 = conn.query_row(&sql, rusqlite::params_from_iter(unique.iter()), |r| {
        r.get(0)
    })?;
    if count as usize != unique.len() {
        return Err(CoreError::validation(
            "source_not_found",
            "One or more referenced source IDs do not exist",
        ));
    }
    Ok(())
}

pub fn validate_source_input(input: &SourceInput) -> Result<(), CoreError> {
    if input.name.trim().is_empty() {
        return Err(CoreError::validation(
            "invalid_name",
            "Source name required",
        ));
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

pub fn validate_slot_input(slot: &ProgramSlotInput) -> Result<(), CoreError> {
    if slot.name.trim().is_empty() {
        return Err(CoreError::validation(
            "invalid_slot_name",
            "Slot name required",
        ));
    }
    if !(0..1440).contains(&slot.start_minute) {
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
    if slot.weekdays.is_empty() || slot.weekdays.iter().any(|&d| !(0..=6).contains(&d)) {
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

pub fn seed_if_empty(conn: &Connection, now: &str) -> Result<(), CoreError> {
    let count: i64 = conn.query_row("SELECT COUNT(*) FROM sources", [], |r| r.get(0))?;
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
    replace_program_sources(
        conn,
        DEFAULT_PROGRAM_ID,
        &[
            DEFAULT_SOURCE_ID.to_string(),
            FALLBACK_SOURCE_ID.to_string(),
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

pub fn backfill_seed_urls(conn: &Connection, now: &str) -> Result<(), CoreError> {
    conn.execute(
        "UPDATE sources SET url = ?1, updated_at = ?2 \
         WHERE id = 'ard_0630' AND (url IS NULL OR TRIM(url) = '')",
        params![ARD_0630_URL, now],
    )?;
    Ok(())
}
