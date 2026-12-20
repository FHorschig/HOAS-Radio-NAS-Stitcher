use std::collections::{HashMap, HashSet};
use std::path::Path;

use chrono::Utc;
use rusqlite::{params, Connection, ErrorCode, OptionalExtension, Row};

use crate::content_rules::validate_and_normalize_content_config;
use crate::db::MAX_CROSSFADE_MS;
use crate::db_schema::{
    ARD_0630_URL, DEFAULT_PROGRAM_ID, DEFAULT_PROGRAM_NAME, DEFAULT_SOURCE_ID, FALLBACK_SOURCE_ID,
    SEED_SOURCES,
};
use crate::error::CoreError;
use crate::models::{
    ContentConfig, PodcastAgeFilter, PodcastFillMode, PodcastOrder, ProgramDetail, ProgramSlot,
    ProgramSlotInput, SelectionMode, Source, SourceInput, SourceType,
};

pub const SOURCE_SELECT_SQL: &str = "SELECT s.id, s.name, \
     COALESCE(p.type, s.type) AS type, \
     COALESCE(p.url, s.url) AS url, \
     COALESCE(p.path, s.path) AS path, \
     s.podcast_order, s.podcast_age_filter, \
     s.parent_source_id, s.content_config, \
     s.created_at, s.updated_at \
     FROM sources s LEFT JOIN sources p ON s.parent_source_id = p.id";

pub struct NormalizedSourceWrite {
    pub name: String,
    pub source_type: SourceType,
    pub url: Option<String>,
    pub path: Option<String>,
    pub podcast_order: PodcastOrder,
    pub podcast_age_filter: PodcastAgeFilter,
    pub parent_source_id: Option<String>,
    pub content_config_json: Option<String>,
}

pub fn utc_now_iso() -> String {
    Utc::now().to_rfc3339()
}

pub fn is_constraint_err(err: &rusqlite::Error) -> bool {
    matches!(
        err,
        rusqlite::Error::SqliteFailure(e, _) if e.code == ErrorCode::ConstraintViolation
    )
}

pub(crate) fn sync_pragma_for(env_val: Option<&std::ffi::OsStr>, force_off: bool) -> &'static str {
    if force_off || env_val == Some(std::ffi::OsStr::new("1")) {
        "PRAGMA synchronous=OFF;"
    } else {
        "PRAGMA synchronous=NORMAL;"
    }
}

pub fn open_connection(path: &Path) -> Result<Connection, CoreError> {
    let conn = Connection::open(path)?;
    let sync_pragma = sync_pragma_for(std::env::var_os("RADIO_DB_SYNC_OFF").as_deref(), cfg!(test));
    conn.execute_batch(&format!(
        "PRAGMA foreign_keys=ON; PRAGMA busy_timeout=5000; {sync_pragma}"
    ))?;
    Ok(conn)
}

pub fn migrate_source_content_columns(conn: &Connection) -> Result<(), CoreError> {
    let mut stmt = conn.prepare("PRAGMA table_info(sources)")?;
    let cols: HashSet<String> = stmt
        .query_map([], |r| r.get::<_, String>(1))?
        .collect::<Result<_, _>>()?;
    if !cols.contains("parent_source_id") {
        conn.execute(
            "ALTER TABLE sources ADD COLUMN parent_source_id \
             TEXT REFERENCES sources(id) ON DELETE RESTRICT",
            [],
        )?;
    }
    if !cols.contains("content_config") {
        conn.execute("ALTER TABLE sources ADD COLUMN content_config TEXT", [])?;
    }
    Ok(())
}

pub fn migrate_slot_repeat_until(conn: &Connection) -> Result<(), CoreError> {
    let mut stmt = conn.prepare("PRAGMA table_info(program_slots)")?;
    let cols: HashSet<String> = stmt
        .query_map([], |r| r.get::<_, String>(1))?
        .collect::<Result<_, _>>()?;
    if !cols.contains("repeat_until_minute") {
        conn.execute(
            "ALTER TABLE program_slots ADD COLUMN repeat_until_minute INTEGER",
            [],
        )?;
    }
    Ok(())
}

fn table_columns(conn: &Connection, table: &str) -> Result<HashSet<String>, CoreError> {
    let mut stmt = conn.prepare(&format!("PRAGMA table_info({table})"))?;
    let cols: HashSet<String> = stmt
        .query_map([], |r| r.get::<_, String>(1))?
        .collect::<Result<_, _>>()?;
    Ok(cols)
}

pub fn migrate_slot_fill_and_soft_end(conn: &Connection) -> Result<(), CoreError> {
    let slot_cols = table_columns(conn, "program_slots")?;
    if !slot_cols.contains("soft_end") {
        conn.execute(
            "ALTER TABLE program_slots ADD COLUMN soft_end INTEGER NOT NULL DEFAULT 1",
            [],
        )?;
        conn.execute(
            "UPDATE program_slots SET soft_end = CASE \
             WHEN end_on_episode_conclude = 1 AND EXISTS (\
                 SELECT 1 FROM program_slot_sources pss \
                 JOIN sources s ON s.id = pss.source_id \
                 LEFT JOIN sources p ON s.parent_source_id = p.id \
                 WHERE pss.slot_id = program_slots.id \
                   AND COALESCE(p.type, s.type) = 'podcast'\
             ) THEN 1 ELSE 0 END",
            [],
        )?;
    }
    let src_cols = table_columns(conn, "program_slot_sources")?;
    if !src_cols.contains("podcast_fill_mode") {
        conn.execute(
            "ALTER TABLE program_slot_sources ADD COLUMN podcast_fill_mode TEXT \
             NOT NULL DEFAULT 'next_source' \
             CHECK (podcast_fill_mode IN ('next_source', 'play_another', 'end_early'))",
            [],
        )?;
        conn.execute(
            "UPDATE program_slot_sources SET podcast_fill_mode = CASE \
             WHEN COALESCE((\
                 SELECT ps.end_on_episode_conclude FROM program_slots ps \
                 WHERE ps.id = program_slot_sources.slot_id\
             ), 1) = 1 THEN 'end_early' ELSE 'play_another' END",
            [],
        )?;
    }
    Ok(())
}

pub fn row_to_source(row: &Row<'_>) -> rusqlite::Result<Source> {
    let raw_type: String = row.get("type")?;
    let raw_order: String = row.get("podcast_order")?;
    let raw_age: String = row.get("podcast_age_filter")?;
    let parent_source_id: Option<String> = row.get("parent_source_id")?;
    let raw_cfg: Option<String> = row.get("content_config")?;
    let content_config: Option<ContentConfig> = raw_cfg
        .as_deref()
        .and_then(|s| serde_json::from_str::<ContentConfig>(s).ok());
    Ok(Source {
        id: row.get("id")?,
        name: row.get("name")?,
        source_type: SourceType::parse(&raw_type),
        url: row.get("url")?,
        path: row.get("path")?,
        podcast_order: PodcastOrder::parse(&raw_order),
        podcast_age_filter: PodcastAgeFilter::parse(&raw_age),
        parent_source_id,
        content_config,
        created_at: row.get("created_at")?,
        updated_at: row.get("updated_at")?,
    })
}

pub fn fetch_source_conn(conn: &Connection, source_id: &str) -> Result<Option<Source>, CoreError> {
    let sql = format!("{SOURCE_SELECT_SQL} WHERE s.id = ?1");
    let mut stmt = conn.prepare(&sql)?;
    let res = stmt
        .query_row(params![source_id], row_to_source)
        .optional()?;
    Ok(res)
}

fn fetch_slot_sources(
    conn: &Connection,
    slot_id: &str,
) -> Result<(Vec<String>, HashMap<String, PodcastFillMode>), CoreError> {
    let mut stmt = conn.prepare(
        "SELECT source_id, podcast_fill_mode FROM program_slot_sources \
         WHERE slot_id = ?1 ORDER BY position ASC, id ASC",
    )?;
    let rows = stmt.query_map(params![slot_id], |r| {
        Ok((r.get::<_, String>(0)?, r.get::<_, String>(1)?))
    })?;
    let mut out = Vec::new();
    let mut fill_modes = HashMap::new();
    for item in rows {
        let (sid, raw_fill) = item?;
        fill_modes.insert(sid.clone(), PodcastFillMode::parse(&raw_fill));
        out.push(sid);
    }
    Ok((out, fill_modes))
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
         repeat_hourly, repeat_until_minute, weekdays, soft_end, sort_order \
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
            r.get::<_, Option<i32>>(7)?,
            r.get::<_, String>(8)?,
            r.get::<_, i32>(9)?,
            r.get::<_, i32>(10)?,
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
            repeat_until_minute,
            weekdays_raw,
            soft_end,
            sort_order,
        ) = row?;
        let weekdays: Vec<i32> =
            serde_json::from_str(&weekdays_raw).unwrap_or_else(|_| vec![0, 1, 2, 3, 4, 5, 6]);
        let (slot_source_ids, source_fill_modes) = fetch_slot_sources(conn, &slot_id)?;
        slots.push(ProgramSlot {
            id: slot_id,
            name: slot_name,
            enabled: enabled != 0,
            selection_mode: SelectionMode::parse(&sel_mode),
            start_minute,
            end_minute,
            repeat_hourly: repeat_hourly != 0,
            repeat_until_minute: if repeat_hourly != 0 {
                repeat_until_minute
            } else {
                None
            },
            weekdays,
            soft_end: soft_end != 0,
            source_fill_modes,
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

pub fn resolve_and_validate_source_input(
    conn: &Connection,
    input: &SourceInput,
    updating_id: Option<&str>,
) -> Result<NormalizedSourceWrite, CoreError> {
    let name = input.name.trim().to_string();
    if name.is_empty() {
        return Err(CoreError::validation(
            "invalid_name",
            "Source name required",
        ));
    }
    let parent_id = input
        .parent_source_id
        .as_deref()
        .map(str::trim)
        .filter(|s| !s.is_empty())
        .map(ToString::to_string);

    if let Some(pid) = parent_id {
        if updating_id == Some(pid.as_str()) {
            return Err(CoreError::validation(
                "invalid_parent_source",
                "Content cannot reference itself as parent",
            ));
        }
        if let Some(uid) = updating_id {
            let child_count: i64 = conn.query_row(
                "SELECT COUNT(*) FROM sources WHERE parent_source_id = ?1",
                params![uid],
                |r| r.get(0),
            )?;
            if child_count > 0 {
                return Err(CoreError::validation(
                    "invalid_parent_source",
                    "Source with child content cannot become content",
                ));
            }
        }
        let parent = fetch_source_conn(conn, &pid)?.ok_or_else(|| {
            CoreError::validation("parent_source_not_found", "Parent source not found")
        })?;
        if parent.parent_source_id.is_some() {
            return Err(CoreError::validation(
                "nested_content_not_allowed",
                "Parent must be a root source, not another content item",
            ));
        }
        let cfg = validate_and_normalize_content_config(
            &parent.source_type,
            input.content_config.clone(),
        )?;
        let cfg_json = serde_json::to_string(&cfg).map_err(|e| {
            CoreError::validation("invalid_content_config", format!("JSON encode error: {e}"))
        })?;
        return Ok(NormalizedSourceWrite {
            name,
            source_type: parent.source_type,
            url: None,
            path: None,
            podcast_order: input.podcast_order.clone(),
            podcast_age_filter: input.podcast_age_filter.clone(),
            parent_source_id: Some(pid),
            content_config_json: Some(cfg_json),
        });
    }

    if let Some(uid) = updating_id {
        let existing_type: Option<String> = conn
            .query_row(
                "SELECT type FROM sources WHERE id = ?1",
                params![uid],
                |r| r.get(0),
            )
            .optional()?;
        if let Some(old_t) = existing_type {
            if old_t != input.source_type.as_str() {
                let child_count: i64 = conn.query_row(
                    "SELECT COUNT(*) FROM sources WHERE parent_source_id = ?1",
                    params![uid],
                    |r| r.get(0),
                )?;
                if child_count > 0 {
                    return Err(CoreError::validation(
                        "parent_type_locked",
                        "Cannot change type of a source that has content items",
                    ));
                }
            }
        }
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
    Ok(NormalizedSourceWrite {
        name,
        source_type: input.source_type.clone(),
        url: input.url.clone(),
        path: input.path.clone(),
        podcast_order: input.podcast_order.clone(),
        podcast_age_filter: input.podcast_age_filter.clone(),
        parent_source_id: None,
        content_config_json: None,
    })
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
    if slot.repeat_hourly {
        if slot.end_minute - slot.start_minute > 60 {
            return Err(CoreError::validation(
                "invalid_hourly_duration",
                "Hourly slot duration cannot exceed 60 minutes",
            ));
        }
        if let Some(until) = slot.repeat_until_minute {
            if until < slot.start_minute || until > 1440 {
                return Err(CoreError::validation(
                    "invalid_repeat_until",
                    "repeat_until_minute must be in [start_minute, 1440]",
                ));
            }
        }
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

fn lookup_active_program_crossfade_ms(conn: &Connection) -> Result<Option<i32>, CoreError> {
    let active_ms: Option<i32> = conn
        .query_row(
            "SELECT p.crossfade_ms \
             FROM settings s \
             JOIN programs p ON p.id = s.value \
             WHERE s.key = 'active_program_id'",
            [],
            |r| r.get(0),
        )
        .optional()?;
    if active_ms.is_some() {
        return Ok(active_ms);
    }
    let fallback_ms: Option<i32> = conn
        .query_row(
            "SELECT crossfade_ms FROM programs \
             ORDER BY created_at ASC, name ASC, id ASC LIMIT 1",
            [],
            |r| r.get(0),
        )
        .optional()?;
    Ok(fallback_ms)
}

pub fn backfill_fade_settings_in_tx(conn: &Connection) -> Result<(), CoreError> {
    conn.execute(
        "UPDATE programs \
         SET crossfade_ms = CASE \
             WHEN crossfade_ms < 0 THEN 0 \
             WHEN crossfade_ms > ?1 THEN ?1 \
             ELSE crossfade_ms \
         END \
         WHERE crossfade_ms < 0 OR crossfade_ms > ?1",
        params![MAX_CROSSFADE_MS],
    )?;
    let existing_keys: i64 = conn.query_row(
        "SELECT COUNT(*) FROM settings \
         WHERE key IN ('crossfade_ms', 'same_source_crossfade_ms')",
        [],
        |r| r.get(0),
    )?;
    let seed_ms = if existing_keys < 2 {
        lookup_active_program_crossfade_ms(conn)?
    } else {
        None
    };
    if let Some(raw_ms) = seed_ms {
        let clamped = raw_ms.clamp(0, MAX_CROSSFADE_MS).to_string();
        conn.execute(
            "INSERT OR IGNORE INTO settings (key, value) VALUES ('crossfade_ms', ?1)",
            params![clamped],
        )?;
        conn.execute(
            "INSERT OR IGNORE INTO settings (key, value) \
             VALUES ('same_source_crossfade_ms', ?1)",
            params![clamped],
        )?;
    }
    Ok(())
}
