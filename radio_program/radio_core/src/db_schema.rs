pub const SCHEMA_SQL: &str = r#"
CREATE TABLE IF NOT EXISTS settings (
    key   TEXT PRIMARY KEY,
    value TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS sources (
    id                 TEXT PRIMARY KEY,
    name               TEXT NOT NULL,
    type               TEXT NOT NULL
                           CHECK (type IN ('radio', 'file', 'podcast')),
    url                TEXT,
    path               TEXT,
    podcast_order      TEXT NOT NULL DEFAULT 'newest_first'
                           CHECK (podcast_order IN (
                               'oldest_first', 'newest_first'
                           )),
    podcast_age_filter TEXT NOT NULL DEFAULT 'all'
                           CHECK (podcast_age_filter IN (
                               'all', 'today', 'this_week',
                               'this_month', 'this_year'
                           )),
    parent_source_id   TEXT REFERENCES sources(id) ON DELETE RESTRICT,
    content_config     TEXT,
    created_at         TEXT NOT NULL,
    updated_at         TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS programs (
    id                 TEXT PRIMARY KEY,
    name               TEXT NOT NULL,
    default_source_id  TEXT NOT NULL REFERENCES sources(id) ON DELETE RESTRICT,
    fallback_source_id TEXT NOT NULL REFERENCES sources(id) ON DELETE RESTRICT,
    crossfade_ms       INTEGER NOT NULL DEFAULT 500,
    created_at         TEXT NOT NULL,
    updated_at         TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS program_sources (
    id         INTEGER PRIMARY KEY AUTOINCREMENT,
    program_id TEXT NOT NULL REFERENCES programs(id) ON DELETE CASCADE,
    source_id  TEXT NOT NULL REFERENCES sources(id) ON DELETE RESTRICT,
    position   INTEGER NOT NULL DEFAULT 0,
    UNIQUE (program_id, source_id)
);

CREATE TABLE IF NOT EXISTS program_slots (
    id                      TEXT PRIMARY KEY,
    program_id              TEXT NOT NULL
                                REFERENCES programs(id) ON DELETE CASCADE,
    name                    TEXT NOT NULL,
    enabled                 INTEGER NOT NULL DEFAULT 1,
    selection_mode          TEXT NOT NULL DEFAULT 'queue'
                                CHECK (selection_mode IN ('queue', 'random')),
    start_minute            INTEGER NOT NULL
                                CHECK (start_minute >= 0
                                       AND start_minute < 1440),
    end_minute              INTEGER NOT NULL
                                CHECK (end_minute > start_minute
                                       AND end_minute <= 1440),
    repeat_hourly           INTEGER NOT NULL DEFAULT 0,
    repeat_until_minute     INTEGER,
    weekdays                TEXT NOT NULL DEFAULT '[0,1,2,3,4,5,6]',
    end_on_episode_conclude INTEGER NOT NULL DEFAULT 1,
    soft_end                INTEGER NOT NULL DEFAULT 1,
    sort_order              INTEGER NOT NULL DEFAULT 0
);

CREATE TABLE IF NOT EXISTS program_slot_sources (
    id                INTEGER PRIMARY KEY AUTOINCREMENT,
    slot_id           TEXT NOT NULL REFERENCES program_slots(id) ON DELETE CASCADE,
    source_id         TEXT NOT NULL REFERENCES sources(id) ON DELETE RESTRICT,
    position          INTEGER NOT NULL DEFAULT 0,
    podcast_fill_mode TEXT NOT NULL DEFAULT 'next_source'
                          CHECK (podcast_fill_mode IN ('next_source', 'play_another', 'end_early')),
    UNIQUE (slot_id, source_id)
);

CREATE TABLE IF NOT EXISTS radio_history (
    id          INTEGER PRIMARY KEY AUTOINCREMENT,
    program_id  TEXT NOT NULL REFERENCES programs(id) ON DELETE CASCADE,
    source_id   TEXT NOT NULL REFERENCES sources(id) ON DELETE CASCADE,
    started_at  TEXT NOT NULL,
    ended_at    TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS music_play_counts (
    program_id     TEXT NOT NULL REFERENCES programs(id) ON DELETE CASCADE,
    source_id      TEXT REFERENCES sources(id) ON DELETE SET NULL,
    file_path      TEXT NOT NULL,
    play_count     INTEGER NOT NULL DEFAULT 0,
    last_played_at TEXT NOT NULL,
    PRIMARY KEY (program_id, file_path)
);

CREATE TABLE IF NOT EXISTS podcast_played_episodes (
    program_id    TEXT NOT NULL REFERENCES programs(id) ON DELETE CASCADE,
    source_id     TEXT NOT NULL REFERENCES sources(id) ON DELETE CASCADE,
    episode_guid  TEXT NOT NULL,
    episode_title TEXT,
    episode_url   TEXT,
    published_at  TEXT,
    played_at     TEXT NOT NULL,
    PRIMARY KEY (program_id, source_id, episode_guid)
);

CREATE TABLE IF NOT EXISTS podcast_episode_progress (
    program_id    TEXT NOT NULL REFERENCES programs(id) ON DELETE CASCADE,
    source_id     TEXT NOT NULL REFERENCES sources(id) ON DELETE CASCADE,
    episode_guid  TEXT NOT NULL,
    position_sec  REAL NOT NULL DEFAULT 0.0,
    duration_sec  REAL,
    updated_at    TEXT NOT NULL,
    PRIMARY KEY (program_id, source_id, episode_guid)
);

CREATE TABLE IF NOT EXISTS podcast_episode_cache (
    source_id       TEXT NOT NULL REFERENCES sources(id) ON DELETE CASCADE,
    episode_guid    TEXT NOT NULL,
    file_name       TEXT NOT NULL,
    episode_title   TEXT NOT NULL,
    episode_url     TEXT NOT NULL,
    published_at    TEXT,
    duration_sec    REAL,
    file_size_bytes INTEGER NOT NULL DEFAULT 0,
    downloaded_at   TEXT NOT NULL,
    PRIMARY KEY (source_id, episode_guid)
);

CREATE TABLE IF NOT EXISTS song_votes (
    file_path          TEXT PRIMARY KEY,
    source_id          TEXT REFERENCES sources(id) ON DELETE SET NULL,
    vote               INTEGER NOT NULL DEFAULT 0 CHECK (vote IN (-1, 0, 1)),
    like_count         INTEGER NOT NULL DEFAULT 0,
    hotness            REAL NOT NULL DEFAULT 0.0,
    hotness_updated_at TEXT,
    updated_at         TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS file_metadata (
    file_path    TEXT PRIMARY KEY,
    mtime_ns     INTEGER NOT NULL,
    file_size    INTEGER NOT NULL,
    duration_sec REAL,
    updated_at   TEXT NOT NULL
);
"#;

pub const TAGESSCHAU_URL: &str =
    "https://tagesschau.akamaized.net/hls/live/2020115/tagesschau/tagesschau_1/master.m3u8";

pub const ARD_0630_URL: &str =
    "https://www1.wdr.de/mediathek/audio/wdr/0630bywdraktuell/0630bywdraktuell-100.podcast";

pub struct SeedSource {
    pub id: &'static str,
    pub name: &'static str,
    pub source_type: &'static str,
    pub url: Option<&'static str>,
    pub path: Option<&'static str>,
    pub podcast_order: &'static str,
    pub podcast_age_filter: &'static str,
}

pub const SEED_SOURCES: &[SeedSource] = &[
    SeedSource {
        id: "nas_default",
        name: "Router-NAS Musik",
        source_type: "file",
        url: None,
        path: Some(""),
        podcast_order: "newest_first",
        podcast_age_filter: "all",
    },
    SeedSource {
        id: "antenne_bayern",
        name: "Antenne Bayern",
        source_type: "radio",
        url: Some("https://stream.antenne.de/antenne/stream/mp3"),
        path: None,
        podcast_order: "newest_first",
        podcast_age_filter: "all",
    },
    SeedSource {
        id: "br3_live",
        name: "Bayern 3",
        source_type: "radio",
        url: Some("https://dispatcher.rndfnk.com/br/br3/live/mp3/mid"),
        path: None,
        podcast_order: "newest_first",
        podcast_age_filter: "all",
    },
    SeedSource {
        id: "br24_live",
        name: "BR24",
        source_type: "radio",
        url: Some("https://streams.br.de/br24_2.m3u"),
        path: None,
        podcast_order: "newest_first",
        podcast_age_filter: "all",
    },
    SeedSource {
        id: "tagesschau24",
        name: "Tagesschau24",
        source_type: "radio",
        url: Some(TAGESSCHAU_URL),
        path: None,
        podcast_order: "newest_first",
        podcast_age_filter: "all",
    },
    SeedSource {
        id: "ard_0630",
        name: "0630 (ARD Audiothek)",
        source_type: "podcast",
        url: Some(ARD_0630_URL),
        path: None,
        podcast_order: "newest_first",
        podcast_age_filter: "today",
    },
];

pub const DEFAULT_PROGRAM_ID: &str = "standardprogramm";
pub const DEFAULT_PROGRAM_NAME: &str = "Standardprogramm";
pub const DEFAULT_SOURCE_ID: &str = "nas_default";
pub const FALLBACK_SOURCE_ID: &str = "br3_live";
