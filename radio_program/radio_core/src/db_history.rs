use std::collections::HashMap;

use rusqlite::{params, Connection, OptionalExtension};

use crate::db_queries::{is_constraint_err, utc_now_iso};
use crate::error::CoreError;
use crate::models::{
    FileMetadataRow, MusicPlayCountEntry, PodcastPlayedEntry, ProgramHistory, RadioHistoryEntry,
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

pub fn upsert_vote(
    conn: &Connection,
    program_id: &str,
    file_path: &str,
    source_id: Option<&str>,
    vote: i32,
) -> Result<(), CoreError> {
    let clamped = vote.signum();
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

pub fn get_vote(conn: &Connection, program_id: &str, file_path: &str) -> Result<i32, CoreError> {
    let val: Option<i32> = conn
        .query_row(
            "SELECT vote FROM song_votes WHERE program_id = ?1 AND file_path = ?2",
            params![program_id, file_path],
            |r| r.get(0),
        )
        .optional()?;
    Ok(val.map(i32::signum).unwrap_or(0))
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
