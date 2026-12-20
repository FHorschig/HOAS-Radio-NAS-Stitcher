use std::collections::{HashMap, HashSet};

use rusqlite::{params, Connection, OptionalExtension};

use crate::db_queries::utc_now_iso;
use crate::error::CoreError;
use crate::models::{
    BulkRatingResult, FileMetadataRow, MusicPlayCountEntry, MusicPlayStats, PodcastPlayedEntry,
    ProgramHistory, RadioHistoryEntry, TrackVoteState,
};
use crate::weights::{
    apply_vote_level, apply_vote_transition, hydrate_vote_state, is_vote_unrated, parse_utc,
    HOTNESS_MAX,
};

const CHUNK_SIZE: usize = 500;

pub fn start_radio(conn: &Connection, program_id: &str, source_id: &str) -> Result<i64, CoreError> {
    let now = utc_now_iso();
    conn.execute(
        "INSERT INTO radio_history (program_id, source_id, started_at, ended_at) \
         VALUES (?1, ?2, ?3, ?4)",
        params![program_id, source_id, now, now],
    )?;
    Ok(conn.last_insert_rowid())
}

pub fn update_radio(conn: &Connection, row_id: i64) -> Result<(), CoreError> {
    let now = utc_now_iso();
    conn.execute(
        "UPDATE radio_history SET ended_at = ?1 WHERE id = ?2",
        params![now, row_id],
    )?;
    Ok(())
}

pub fn increment_music(
    conn: &Connection,
    program_id: &str,
    source_id: Option<&str>,
    file_path: &str,
) -> Result<(), CoreError> {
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

pub fn record_podcast(
    conn: &Connection,
    program_id: &str,
    source_id: &str,
    episode_guid: &str,
    episode_title: Option<&str>,
    episode_url: Option<&str>,
    published_at: Option<&str>,
) -> Result<(), CoreError> {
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
    clear_podcast_progress(conn, program_id, source_id, episode_guid)?;
    Ok(())
}

pub fn upsert_podcast_progress(
    conn: &Connection,
    program_id: &str,
    source_id: &str,
    episode_guid: &str,
    position_sec: f64,
    duration_sec: Option<f64>,
) -> Result<(), CoreError> {
    let pos = position_sec.max(0.0);
    if pos < 2.0 {
        return Ok(());
    }
    let now = utc_now_iso();
    conn.execute(
        "INSERT INTO podcast_episode_progress \
         (program_id, source_id, episode_guid, position_sec, duration_sec, updated_at) \
         VALUES (?1, ?2, ?3, ?4, ?5, ?6) \
         ON CONFLICT(program_id, source_id, episode_guid) DO UPDATE SET \
         position_sec = excluded.position_sec, \
         duration_sec = COALESCE(excluded.duration_sec, podcast_episode_progress.duration_sec), \
         updated_at = excluded.updated_at",
        params![program_id, source_id, episode_guid, pos, duration_sec, now],
    )?;
    Ok(())
}

pub fn get_podcast_progress(
    conn: &Connection,
    program_id: &str,
    source_id: &str,
    episode_guid: &str,
) -> Result<Option<f64>, CoreError> {
    let played: Option<i32> = conn
        .query_row(
            "SELECT 1 FROM podcast_played_episodes \
             WHERE program_id = ?1 AND source_id = ?2 AND episode_guid = ?3",
            params![program_id, source_id, episode_guid],
            |r| r.get(0),
        )
        .optional()?;
    if played.is_some() {
        return Ok(None);
    }
    let row: Option<(f64, Option<f64>)> = conn
        .query_row(
            "SELECT position_sec, duration_sec FROM podcast_episode_progress \
             WHERE program_id = ?1 AND source_id = ?2 AND episode_guid = ?3",
            params![program_id, source_id, episode_guid],
            |r| Ok((r.get(0)?, r.get(1)?)),
        )
        .optional()?;
    let Some((pos, dur)) = row else {
        return Ok(None);
    };
    if pos < 2.0 {
        return Ok(None);
    }
    if let Some(d) = dur {
        if d > 5.0 && pos >= d - 5.0 {
            return Ok(None);
        }
    }
    Ok(Some(pos))
}

pub fn clear_podcast_progress(
    conn: &Connection,
    program_id: &str,
    source_id: &str,
    episode_guid: &str,
) -> Result<(), CoreError> {
    conn.execute(
        "DELETE FROM podcast_episode_progress \
         WHERE program_id = ?1 AND source_id = ?2 AND episode_guid = ?3",
        params![program_id, source_id, episode_guid],
    )?;
    Ok(())
}

pub fn get_played_guids(
    conn: &Connection,
    program_id: &str,
    source_id: &str,
) -> Result<Vec<String>, CoreError> {
    let mut stmt = conn.prepare(
        "SELECT episode_guid FROM podcast_played_episodes \
         WHERE program_id = ?1 AND source_id = ?2",
    )?;
    let rows = stmt.query_map(params![program_id, source_id], |r| r.get::<_, String>(0))?;
    let mut out = Vec::new();
    for item in rows {
        out.push(item?);
    }
    Ok(out)
}

pub fn get_all_played_guids(conn: &Connection, source_id: &str) -> Result<Vec<String>, CoreError> {
    let mut stmt = conn.prepare(
        "SELECT DISTINCT episode_guid FROM podcast_played_episodes \
         WHERE source_id = ?1",
    )?;
    let rows = stmt.query_map(params![source_id], |r| r.get::<_, String>(0))?;
    let mut out = Vec::new();
    for item in rows {
        out.push(item?);
    }
    Ok(out)
}

fn song_vote_columns(conn: &Connection) -> Result<HashSet<String>, CoreError> {
    let mut stmt = conn.prepare("PRAGMA table_info(song_votes)")?;
    let cols: HashSet<String> = stmt
        .query_map([], |r| r.get::<_, String>(1))?
        .collect::<Result<_, _>>()?;
    Ok(cols)
}

fn ensure_global_vote_columns(conn: &Connection, cols: &HashSet<String>) -> Result<(), CoreError> {
    if !cols.contains("like_count") {
        conn.execute(
            "ALTER TABLE song_votes ADD COLUMN like_count INTEGER NOT NULL DEFAULT 0",
            [],
        )?;
    }
    if !cols.contains("hotness") {
        conn.execute(
            "ALTER TABLE song_votes ADD COLUMN hotness REAL NOT NULL DEFAULT 0.0",
            [],
        )?;
    }
    if !cols.contains("hotness_updated_at") {
        conn.execute(
            "ALTER TABLE song_votes ADD COLUMN hotness_updated_at TEXT",
            [],
        )?;
    }
    Ok(())
}

type LegacyVoteRow = (Option<String>, i32, String);

fn collapse_legacy_group(
    file_path: String,
    rows: &[LegacyVoteRow],
) -> (
    String,
    Option<String>,
    i32,
    i32,
    f64,
    Option<String>,
    String,
) {
    let updated_at = rows
        .first()
        .map(|r| r.2.clone())
        .unwrap_or_else(utc_now_iso);
    let source_id = rows.iter().find_map(|r| r.0.clone());
    let latest_nonzero = rows.iter().find(|r| r.1 != 0).map(|r| r.1.signum());
    if latest_nonzero == Some(-1) {
        return (file_path, source_id, -1, 0, 0.0, None, updated_at);
    }
    if latest_nonzero == Some(1) {
        let like_rows: Vec<&LegacyVoteRow> = rows.iter().filter(|r| r.1 > 0).collect();
        let like_count = like_rows.len() as i32;
        let hotness = (like_count as f64).min(HOTNESS_MAX);
        let hotness_at = like_rows.first().map(|r| r.2.clone());
        return (
            file_path, source_id, 1, like_count, hotness, hotness_at, updated_at,
        );
    }
    (file_path, source_id, 0, 0, 0.0, None, updated_at)
}

pub fn migrate_song_votes_global_in_tx(conn: &Connection) -> Result<(), CoreError> {
    let cols = song_vote_columns(conn)?;
    if !cols.contains("program_id") {
        return ensure_global_vote_columns(conn, &cols);
    }
    conn.execute_batch(
        "DROP TABLE IF EXISTS song_votes_new; \
         CREATE TABLE song_votes_new ( \
             file_path          TEXT PRIMARY KEY, \
             source_id          TEXT REFERENCES sources(id) ON DELETE SET NULL, \
             vote               INTEGER NOT NULL DEFAULT 0 CHECK (vote IN (-1, 0, 1)), \
             like_count         INTEGER NOT NULL DEFAULT 0, \
             hotness            REAL NOT NULL DEFAULT 0.0, \
             hotness_updated_at TEXT, \
             updated_at         TEXT NOT NULL \
         );",
    )?;
    let mut grouped: HashMap<String, Vec<LegacyVoteRow>> = HashMap::new();
    let mut order: Vec<String> = Vec::new();
    {
        let mut stmt = conn.prepare(
            "SELECT file_path, source_id, vote, updated_at \
             FROM song_votes ORDER BY updated_at DESC, program_id ASC",
        )?;
        let rows = stmt.query_map([], |r| {
            Ok((
                r.get::<_, String>(0)?,
                r.get::<_, Option<String>>(1)?,
                r.get::<_, i32>(2)?,
                r.get::<_, String>(3)?,
            ))
        })?;
        for item in rows {
            let (fp, sid, v, ts) = item?;
            if !grouped.contains_key(&fp) {
                order.push(fp.clone());
            }
            grouped.entry(fp).or_default().push((sid, v, ts));
        }
    }
    {
        let mut ins = conn.prepare(
            "INSERT INTO song_votes_new \
             (file_path, source_id, vote, like_count, hotness, hotness_updated_at, updated_at) \
             VALUES (?1, ?2, ?3, ?4, ?5, ?6, ?7)",
        )?;
        for fp in order {
            if let Some(rows) = grouped.remove(&fp) {
                let row = collapse_legacy_group(fp, &rows);
                ins.execute(params![row.0, row.1, row.2, row.3, row.4, row.5, row.6])?;
            }
        }
    }
    conn.execute_batch("DROP TABLE song_votes; ALTER TABLE song_votes_new RENAME TO song_votes;")?;
    Ok(())
}

type VoteDbRow = (i32, i32, f64, Option<String>);

fn fetch_raw_vote(conn: &Connection, file_path: &str) -> Result<Option<VoteDbRow>, CoreError> {
    let row = conn
        .query_row(
            "SELECT vote, like_count, hotness, hotness_updated_at \
             FROM song_votes WHERE file_path = ?1",
            params![file_path],
            |r| Ok((r.get(0)?, r.get(1)?, r.get(2)?, r.get(3)?)),
        )
        .optional()?;
    Ok(row)
}

pub fn upsert_vote(
    conn: &mut Connection,
    file_path: &str,
    source_id: Option<&str>,
    vote: i32,
    now_iso: Option<&str>,
) -> Result<TrackVoteState, CoreError> {
    let now = parse_utc(now_iso);
    let now_str = now.to_rfc3339();
    let tx = conn.transaction()?;
    let prev = fetch_raw_vote(&tx, file_path)?
        .map(|(v, lc, h, h_at)| hydrate_vote_state(file_path, v, lc, h, h_at, now));
    let next = apply_vote_transition(prev.as_ref(), file_path, vote, now);
    tx.execute(
        "INSERT INTO song_votes \
         (file_path, source_id, vote, like_count, hotness, hotness_updated_at, updated_at) \
         VALUES (?1, ?2, ?3, ?4, ?5, ?6, ?7) \
         ON CONFLICT(file_path) DO UPDATE SET \
         source_id = COALESCE(excluded.source_id, song_votes.source_id), \
         vote = excluded.vote, \
         like_count = excluded.like_count, \
         hotness = excluded.hotness, \
         hotness_updated_at = excluded.hotness_updated_at, \
         updated_at = excluded.updated_at",
        params![
            next.file_path,
            source_id,
            next.vote,
            next.like_count,
            next.hotness,
            next.hotness_updated_at,
            now_str
        ],
    )?;
    tx.commit()?;
    Ok(next)
}

pub fn get_vote_state(
    conn: &Connection,
    file_path: &str,
    now_iso: Option<&str>,
) -> Result<TrackVoteState, CoreError> {
    let now = parse_utc(now_iso);
    let raw = fetch_raw_vote(conn, file_path)?;
    Ok(match raw {
        Some((v, lc, h, h_at)) => hydrate_vote_state(file_path, v, lc, h, h_at, now),
        None => hydrate_vote_state(file_path, 0, 0, 0.0, None, now),
    })
}

pub fn get_vote(conn: &Connection, file_path: &str) -> Result<i32, CoreError> {
    Ok(get_vote_state(conn, file_path, None)?.vote)
}

pub fn list_votes(
    conn: &Connection,
    now_iso: Option<&str>,
) -> Result<Vec<TrackVoteState>, CoreError> {
    let now = parse_utc(now_iso);
    let mut stmt = conn.prepare(
        "SELECT file_path, vote, like_count, hotness, hotness_updated_at \
         FROM song_votes",
    )?;
    let rows = stmt.query_map([], |r| {
        Ok((
            r.get::<_, String>(0)?,
            r.get::<_, i32>(1)?,
            r.get::<_, i32>(2)?,
            r.get::<_, f64>(3)?,
            r.get::<_, Option<String>>(4)?,
        ))
    })?;
    let mut out = Vec::new();
    for item in rows {
        let (fp, v, lc, h, h_at) = item?;
        out.push(hydrate_vote_state(&fp, v, lc, h, h_at, now));
    }
    Ok(out)
}

pub fn get_program_history(
    conn: &Connection,
    program_id: &str,
) -> Result<ProgramHistory, CoreError> {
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

pub fn get_file_metadata(
    conn: &Connection,
    file_path: &str,
) -> Result<Option<FileMetadataRow>, CoreError> {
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
    conn: &Connection,
    file_paths: &[String],
) -> Result<HashMap<String, FileMetadataRow>, CoreError> {
    if file_paths.is_empty() {
        return Ok(HashMap::new());
    }
    let mut out = HashMap::new();
    for chunk in file_paths.chunks(CHUNK_SIZE) {
        let marks = vec!["?"; chunk.len()].join(",");
        let sql = format!(
            "SELECT file_path, mtime_ns, file_size, duration_sec \
             FROM file_metadata WHERE file_path IN ({marks})"
        );
        let mut stmt = conn.prepare(&sql)?;
        let rows = stmt.query_map(rusqlite::params_from_iter(chunk.iter()), |r| {
            Ok(FileMetadataRow {
                file_path: r.get(0)?,
                mtime_ns: r.get(1)?,
                file_size: r.get(2)?,
                duration_sec: r.get(3)?,
            })
        })?;
        for item in rows {
            let row = item?;
            out.insert(row.file_path.clone(), row);
        }
    }
    Ok(out)
}

pub fn upsert_file_metadata_many(
    conn: &mut Connection,
    rows: &[FileMetadataRow],
) -> Result<(), CoreError> {
    if rows.is_empty() {
        return Ok(());
    }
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

fn validate_rating_level(level: i32, allow_zero: bool) -> Result<(), CoreError> {
    let valid = match level {
        -1 | 1..=4 => true,
        0 => allow_zero,
        _ => false,
    };
    if !valid {
        return Err(CoreError::validation(
            "invalid_rating_level",
            format!("Unsupported rating level: {level}"),
        ));
    }
    Ok(())
}

pub fn set_vote_level(
    conn: &mut Connection,
    file_path: &str,
    source_id: Option<&str>,
    level: i32,
    now_iso: Option<&str>,
) -> Result<TrackVoteState, CoreError> {
    validate_rating_level(level, true)?;
    let now = parse_utc(now_iso);
    let now_str = now.to_rfc3339();
    let tx = conn.transaction()?;
    let next = apply_vote_level(file_path, level, now);
    tx.execute(
        "INSERT INTO song_votes \
         (file_path, source_id, vote, like_count, hotness, hotness_updated_at, updated_at) \
         VALUES (?1, ?2, ?3, ?4, ?5, ?6, ?7) \
         ON CONFLICT(file_path) DO UPDATE SET \
         source_id = COALESCE(excluded.source_id, song_votes.source_id), \
         vote = excluded.vote, \
         like_count = excluded.like_count, \
         hotness = excluded.hotness, \
         hotness_updated_at = excluded.hotness_updated_at, \
         updated_at = excluded.updated_at",
        params![
            next.file_path,
            source_id,
            next.vote,
            next.like_count,
            next.hotness,
            next.hotness_updated_at,
            now_str
        ],
    )?;
    tx.commit()?;
    Ok(next)
}

fn fetch_rated_paths_in_tx(
    conn: &Connection,
    paths: &[String],
) -> Result<HashSet<String>, CoreError> {
    let mut rated = HashSet::new();
    for chunk in paths.chunks(CHUNK_SIZE) {
        let marks = vec!["?"; chunk.len()].join(",");
        let sql = format!(
            "SELECT file_path, vote, like_count FROM song_votes \
             WHERE file_path IN ({marks})"
        );
        let mut stmt = conn.prepare(&sql)?;
        let rows = stmt.query_map(rusqlite::params_from_iter(chunk.iter()), |r| {
            Ok((
                r.get::<_, String>(0)?,
                r.get::<_, i32>(1)?,
                r.get::<_, i32>(2)?,
            ))
        })?;
        for item in rows {
            let (fp, vote, like_count) = item?;
            let probe = TrackVoteState {
                file_path: fp.clone(),
                vote,
                like_count,
                ..Default::default()
            };
            if !is_vote_unrated(Some(&probe)) {
                rated.insert(fp);
            }
        }
    }
    Ok(rated)
}

fn dedup_non_blank_paths(file_paths: &[String]) -> Vec<String> {
    let mut seen = HashSet::new();
    let mut unique = Vec::new();
    for raw in file_paths {
        let trimmed = raw.trim();
        if !trimmed.is_empty() && seen.insert(trimmed.to_string()) {
            unique.push(trimmed.to_string());
        }
    }
    unique
}

pub fn rate_folder_files(
    conn: &mut Connection,
    file_paths: &[String],
    source_id: Option<&str>,
    level: i32,
    overwrite_rated: bool,
    now_iso: Option<&str>,
) -> Result<BulkRatingResult, CoreError> {
    validate_rating_level(level, overwrite_rated)?;
    let unique = dedup_non_blank_paths(file_paths);
    if unique.is_empty() {
        return Ok(BulkRatingResult {
            rated_count: 0,
            skipped_count: 0,
            updated_votes: Vec::new(),
        });
    }
    let now = parse_utc(now_iso);
    let now_str = now.to_rfc3339();
    let tx = conn.transaction()?;
    let rated = if overwrite_rated {
        HashSet::new()
    } else {
        fetch_rated_paths_in_tx(&tx, &unique)?
    };
    let mut updated_votes = Vec::new();
    let mut skipped_count = 0u32;
    {
        let mut stmt = tx.prepare(
            "INSERT INTO song_votes \
             (file_path, source_id, vote, like_count, hotness, hotness_updated_at, updated_at) \
             VALUES (?1, ?2, ?3, ?4, ?5, ?6, ?7) \
             ON CONFLICT(file_path) DO UPDATE SET \
             source_id = COALESCE(excluded.source_id, song_votes.source_id), \
             vote = excluded.vote, \
             like_count = excluded.like_count, \
             hotness = excluded.hotness, \
             hotness_updated_at = excluded.hotness_updated_at, \
             updated_at = excluded.updated_at",
        )?;
        for path in unique {
            if rated.contains(&path) {
                skipped_count += 1;
                continue;
            }
            let next = apply_vote_level(&path, level, now);
            stmt.execute(params![
                next.file_path,
                source_id,
                next.vote,
                next.like_count,
                next.hotness,
                next.hotness_updated_at,
                now_str
            ])?;
            updated_votes.push(next);
        }
    }
    tx.commit()?;
    Ok(BulkRatingResult {
        rated_count: updated_votes.len() as u32,
        skipped_count,
        updated_votes,
    })
}

pub fn rate_unrated_files(
    conn: &mut Connection,
    file_paths: &[String],
    source_id: Option<&str>,
    level: i32,
    now_iso: Option<&str>,
) -> Result<BulkRatingResult, CoreError> {
    rate_folder_files(conn, file_paths, source_id, level, false, now_iso)
}

pub fn list_music_play_stats(conn: &Connection) -> Result<Vec<MusicPlayStats>, CoreError> {
    let mut stmt = conn.prepare(
        "SELECT file_path, SUM(play_count), MAX(last_played_at) \
         FROM music_play_counts GROUP BY file_path",
    )?;
    let rows = stmt
        .query_map([], |r| {
            Ok(MusicPlayStats {
                file_path: r.get(0)?,
                total_play_count: r.get(1)?,
                last_played_at: r.get(2)?,
            })
        })?
        .collect::<Result<Vec<_>, _>>()?;
    Ok(rows)
}

pub fn get_music_play_stats(
    conn: &Connection,
    file_path: &str,
) -> Result<MusicPlayStats, CoreError> {
    let (total_play_count, last_played_at) = conn.query_row(
        "SELECT COALESCE(SUM(play_count), 0), MAX(last_played_at) \
         FROM music_play_counts WHERE file_path = ?1",
        params![file_path],
        |r| Ok((r.get::<_, i32>(0)?, r.get::<_, Option<String>>(1)?)),
    )?;
    Ok(MusicPlayStats {
        file_path: file_path.to_string(),
        total_play_count,
        last_played_at,
    })
}
