use rusqlite::{params, Connection, OptionalExtension, Row};

use crate::db_queries::utc_now_iso;
use crate::error::CoreError;
use crate::models::{CachedPodcastEpisode, PodcastCacheKey};

const CACHE_SELECT_SQL: &str = "SELECT c.source_id, COALESCE(s.name, c.source_id) AS source_name, \
     c.episode_guid, c.file_name, c.episode_title, c.episode_url, \
     c.published_at, c.duration_sec, c.file_size_bytes, c.downloaded_at, \
     EXISTS(SELECT 1 FROM podcast_played_episodes p \
            WHERE p.source_id = c.source_id AND p.episode_guid = c.episode_guid) AS is_played \
     FROM podcast_episode_cache c LEFT JOIN sources s ON s.id = c.source_id";

fn row_to_cached_episode(row: &Row<'_>) -> rusqlite::Result<CachedPodcastEpisode> {
    Ok(CachedPodcastEpisode {
        source_id: row.get("source_id")?,
        source_name: row.get("source_name")?,
        episode_guid: row.get("episode_guid")?,
        file_name: row.get("file_name")?,
        episode_title: row.get("episode_title")?,
        episode_url: row.get("episode_url")?,
        published_at: row.get("published_at")?,
        duration_sec: row.get("duration_sec")?,
        file_size_bytes: row.get("file_size_bytes")?,
        downloaded_at: row.get("downloaded_at")?,
        is_played: row.get::<_, i64>("is_played")? != 0,
    })
}

pub fn get_cached_podcast_episode(
    conn: &Connection,
    source_id: &str,
    episode_guid: &str,
) -> Result<Option<CachedPodcastEpisode>, CoreError> {
    let sql = format!("{CACHE_SELECT_SQL} WHERE c.source_id = ?1 AND c.episode_guid = ?2");
    let mut stmt = conn.prepare(&sql)?;
    let row = stmt
        .query_row(params![source_id, episode_guid], row_to_cached_episode)
        .optional()?;
    Ok(row)
}

#[allow(clippy::too_many_arguments)]
pub fn upsert_cached_podcast_episode(
    conn: &Connection,
    source_id: &str,
    episode_guid: &str,
    file_name: &str,
    episode_title: &str,
    episode_url: &str,
    published_at: Option<&str>,
    duration_sec: Option<f64>,
    file_size_bytes: i64,
) -> Result<CachedPodcastEpisode, CoreError> {
    let now = utc_now_iso();
    conn.execute(
        "INSERT INTO podcast_episode_cache \
         (source_id, episode_guid, file_name, episode_title, episode_url, \
          published_at, duration_sec, file_size_bytes, downloaded_at) \
         VALUES (?1, ?2, ?3, ?4, ?5, ?6, ?7, ?8, ?9) \
         ON CONFLICT(source_id, episode_guid) DO UPDATE SET \
         file_name = excluded.file_name, \
         episode_title = excluded.episode_title, \
         episode_url = excluded.episode_url, \
         published_at = excluded.published_at, \
         duration_sec = COALESCE(excluded.duration_sec, podcast_episode_cache.duration_sec), \
         file_size_bytes = excluded.file_size_bytes, \
         downloaded_at = excluded.downloaded_at",
        params![
            source_id,
            episode_guid,
            file_name,
            episode_title,
            episode_url,
            published_at,
            duration_sec,
            file_size_bytes.max(0),
            now
        ],
    )?;
    get_cached_podcast_episode(conn, source_id, episode_guid)?.ok_or_else(|| CoreError::Db {
        detail: "Failed to reload cached podcast episode".into(),
    })
}

pub fn list_cached_podcast_episodes(
    conn: &Connection,
) -> Result<Vec<CachedPodcastEpisode>, CoreError> {
    let sql = format!("{CACHE_SELECT_SQL} ORDER BY c.downloaded_at DESC, c.episode_title ASC");
    let mut stmt = conn.prepare(&sql)?;
    let rows = stmt.query_map([], row_to_cached_episode)?;
    let mut out = Vec::new();
    for row in rows {
        out.push(row?);
    }
    Ok(out)
}

pub fn delete_cached_podcast_episodes(
    conn: &mut Connection,
    keys: &[PodcastCacheKey],
) -> Result<Vec<String>, CoreError> {
    if keys.is_empty() {
        return Ok(Vec::new());
    }
    let tx = conn.transaction()?;
    let mut deleted_files = Vec::new();
    for key in keys {
        let existing: Option<String> = tx
            .query_row(
                "SELECT file_name FROM podcast_episode_cache \
                 WHERE source_id = ?1 AND episode_guid = ?2",
                params![key.source_id, key.episode_guid],
                |r| r.get(0),
            )
            .optional()?;
        if let Some(fname) = existing {
            tx.execute(
                "DELETE FROM podcast_episode_cache \
                 WHERE source_id = ?1 AND episode_guid = ?2",
                params![key.source_id, key.episode_guid],
            )?;
            deleted_files.push(fname);
        }
    }
    tx.commit()?;
    Ok(deleted_files)
}
