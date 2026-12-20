use std::collections::HashMap;

use serde::{Deserialize, Serialize};

#[derive(Clone, Debug, PartialEq, Eq, Hash, uniffi::Enum)]
pub enum SourceType {
    Radio,
    File,
    Podcast,
}

impl SourceType {
    pub fn as_str(&self) -> &'static str {
        match self {
            Self::Radio => "radio",
            Self::File => "file",
            Self::Podcast => "podcast",
        }
    }

    pub fn parse(raw: &str) -> Self {
        match raw {
            "file" => Self::File,
            "podcast" => Self::Podcast,
            _ => Self::Radio,
        }
    }
}

#[derive(Clone, Debug, PartialEq, Eq, Hash, uniffi::Enum)]
pub enum PodcastOrder {
    OldestFirst,
    NewestFirst,
}

impl PodcastOrder {
    pub fn as_str(&self) -> &'static str {
        match self {
            Self::OldestFirst => "oldest_first",
            Self::NewestFirst => "newest_first",
        }
    }

    pub fn parse(raw: &str) -> Self {
        match raw {
            "oldest_first" => Self::OldestFirst,
            _ => Self::NewestFirst,
        }
    }
}

#[derive(Clone, Debug, PartialEq, Eq, Hash, uniffi::Enum)]
pub enum PodcastAgeFilter {
    All,
    Today,
    ThisWeek,
    ThisMonth,
    ThisYear,
}

impl PodcastAgeFilter {
    pub fn as_str(&self) -> &'static str {
        match self {
            Self::All => "all",
            Self::Today => "today",
            Self::ThisWeek => "this_week",
            Self::ThisMonth => "this_month",
            Self::ThisYear => "this_year",
        }
    }

    pub fn parse(raw: &str) -> Self {
        match raw {
            "today" => Self::Today,
            "this_week" => Self::ThisWeek,
            "this_month" => Self::ThisMonth,
            "this_year" => Self::ThisYear,
            _ => Self::All,
        }
    }
}

#[derive(Clone, Debug, PartialEq, Eq, Hash, uniffi::Enum)]
pub enum SelectionMode {
    Queue,
    Random,
}

impl SelectionMode {
    pub fn as_str(&self) -> &'static str {
        match self {
            Self::Queue => "queue",
            Self::Random => "random",
        }
    }

    pub fn parse(raw: &str) -> Self {
        match raw {
            "random" => Self::Random,
            _ => Self::Queue,
        }
    }
}

#[derive(Clone, Debug, PartialEq, Eq, Hash, Serialize, Deserialize, uniffi::Enum)]
#[serde(rename_all = "snake_case")]
pub enum PodcastContentMode {
    Filter,
    Episodes,
}

#[derive(Clone, Debug, PartialEq, Eq, Serialize, Deserialize, uniffi::Record)]
pub struct RadioTimeWindow {
    pub start_minute: i32,
    pub end_minute: i32,
    #[serde(default)]
    pub repeat_hourly: bool,
    #[serde(default)]
    pub repeat_until_minute: Option<i32>,
    #[serde(default = "default_weekdays")]
    pub weekdays: Vec<i32>,
}

fn default_weekdays() -> Vec<i32> {
    vec![0, 1, 2, 3, 4, 5, 6]
}

#[derive(Clone, Debug, Default, PartialEq, Eq, Serialize, Deserialize, uniffi::Record)]
pub struct ContentConfig {
    #[serde(default)]
    pub radio_window: Option<RadioTimeWindow>,
    #[serde(default)]
    pub podcast_mode: Option<PodcastContentMode>,
    #[serde(default)]
    pub episode_guids: Vec<String>,
    #[serde(default)]
    pub selected_dirs: Vec<String>,
    #[serde(default)]
    pub selected_files: Vec<String>,
    #[serde(default)]
    pub excluded_files: Vec<String>,
    #[serde(default)]
    pub precache_episodes: bool,
}

#[derive(Clone, Debug, PartialEq, uniffi::Record)]
pub struct Source {
    pub id: String,
    pub name: String,
    pub source_type: SourceType,
    pub url: Option<String>,
    pub path: Option<String>,
    pub podcast_order: PodcastOrder,
    pub podcast_age_filter: PodcastAgeFilter,
    pub parent_source_id: Option<String>,
    pub content_config: Option<ContentConfig>,
    pub created_at: String,
    pub updated_at: String,
}

#[derive(Clone, Debug, PartialEq, uniffi::Record)]
pub struct SourceInput {
    pub name: String,
    pub source_type: SourceType,
    pub url: Option<String>,
    pub path: Option<String>,
    pub podcast_order: PodcastOrder,
    pub podcast_age_filter: PodcastAgeFilter,
    pub parent_source_id: Option<String>,
    pub content_config: Option<ContentConfig>,
}

#[derive(Clone, Copy, Debug, PartialEq, Eq, Hash, Serialize, Deserialize, uniffi::Enum)]
#[serde(rename_all = "snake_case")]
pub enum PodcastFillMode {
    NextSource,
    PlayAnother,
    EndEarly,
}

impl PodcastFillMode {
    pub fn as_str(&self) -> &'static str {
        match self {
            Self::NextSource => "next_source",
            Self::PlayAnother => "play_another",
            Self::EndEarly => "end_early",
        }
    }

    pub fn parse(raw: &str) -> Self {
        match raw {
            "play_another" => Self::PlayAnother,
            "end_early" => Self::EndEarly,
            _ => Self::NextSource,
        }
    }
}

#[derive(Clone, Debug, PartialEq, uniffi::Record)]
pub struct ProgramSlot {
    pub id: String,
    pub name: String,
    pub enabled: bool,
    pub selection_mode: SelectionMode,
    pub start_minute: i32,
    pub end_minute: i32,
    pub repeat_hourly: bool,
    pub repeat_until_minute: Option<i32>,
    pub weekdays: Vec<i32>,
    pub soft_end: bool,
    pub source_fill_modes: HashMap<String, PodcastFillMode>,
    pub sort_order: i32,
    pub source_ids: Vec<String>,
}

impl ProgramSlot {
    pub fn fill_mode_for(&self, source_id: &str) -> PodcastFillMode {
        self.source_fill_modes
            .get(source_id)
            .copied()
            .unwrap_or(PodcastFillMode::NextSource)
    }
}

#[derive(Clone, Debug, PartialEq, uniffi::Record)]
pub struct ProgramSlotInput {
    pub id: Option<String>,
    pub name: String,
    pub enabled: bool,
    pub selection_mode: SelectionMode,
    pub start_minute: i32,
    pub end_minute: i32,
    pub repeat_hourly: bool,
    pub repeat_until_minute: Option<i32>,
    pub weekdays: Vec<i32>,
    pub soft_end: bool,
    pub source_fill_modes: HashMap<String, PodcastFillMode>,
    pub sort_order: i32,
    pub source_ids: Vec<String>,
}

#[derive(Clone, Debug, PartialEq, uniffi::Record)]
pub struct ProgramSummary {
    pub id: String,
    pub name: String,
    pub default_source_id: String,
    pub fallback_source_id: String,
    pub source_ids: Vec<String>,
    pub crossfade_ms: i32,
    pub slot_count: i32,
}

#[derive(Clone, Debug, PartialEq, uniffi::Record)]
pub struct ProgramDetail {
    pub id: String,
    pub name: String,
    pub default_source_id: String,
    pub fallback_source_id: String,
    pub source_ids: Vec<String>,
    pub crossfade_ms: i32,
    pub created_at: String,
    pub updated_at: String,
    pub slots: Vec<ProgramSlot>,
}

impl ProgramDetail {
    pub fn effective_source_ids(&self) -> Vec<String> {
        if !self.source_ids.is_empty() && self.source_ids[0] == self.default_source_id {
            return self.source_ids.clone();
        }
        let mut out = Vec::new();
        if !self.default_source_id.is_empty() {
            out.push(self.default_source_id.clone());
        }
        if self.source_ids.is_empty() {
            if !self.fallback_source_id.is_empty()
                && !out.iter().any(|s| s == &self.fallback_source_id)
            {
                out.push(self.fallback_source_id.clone());
            }
        } else {
            for sid in &self.source_ids {
                if !sid.is_empty() && !out.iter().any(|s| s == sid) {
                    out.push(sid.clone());
                }
            }
        }
        out
    }

    pub fn fallback_source_ids(&self) -> Vec<String> {
        let all = self.effective_source_ids();
        if all.len() <= 1 {
            return all;
        }
        let mut out = all[1..].to_vec();
        out.push(all[0].clone());
        out
    }
}

#[derive(Clone, Debug, PartialEq, uniffi::Record)]
pub struct ProgramCreateInput {
    pub name: String,
    pub source_ids: Vec<String>,
    pub crossfade_ms: i32,
}

#[derive(Clone, Debug, PartialEq, uniffi::Record)]
pub struct ProgramUpdateInput {
    pub name: String,
    pub source_ids: Vec<String>,
    pub crossfade_ms: i32,
    pub slots: Vec<ProgramSlotInput>,
}

#[derive(Clone, Debug, PartialEq, uniffi::Record)]
pub struct ProgramsList {
    pub active_program_id: String,
    pub programs: Vec<ProgramSummary>,
}

#[derive(Clone, Debug, PartialEq, Eq, Hash, uniffi::Record)]
pub struct SlotInstanceKey {
    pub slot_id: String,
    pub window_start: String,
}

#[derive(Clone, Debug, PartialEq, uniffi::Record)]
pub struct EpisodeInfo {
    pub guid: String,
    pub title: String,
    pub url: String,
    pub published_at: Option<String>,
    pub duration_sec: Option<f64>,
}

#[derive(Clone, Debug, PartialEq, uniffi::Record)]
pub struct SlotMatch {
    pub slot: ProgramSlot,
    pub window_start: String,
    pub window_end: String,
    pub is_hourly: bool,
}

#[derive(Clone, Debug, PartialEq, uniffi::Record)]
pub struct SlotCandidate {
    pub source: Source,
    pub playable: bool,
    pub episode: Option<EpisodeInfo>,
}

#[derive(Clone, Debug, PartialEq, uniffi::Record)]
pub struct FileMetadataRow {
    pub file_path: String,
    pub mtime_ns: i64,
    pub file_size: i64,
    pub duration_sec: Option<f64>,
}

#[derive(Clone, Debug, PartialEq, uniffi::Record)]
pub struct RadioHistoryEntry {
    pub source_id: String,
    pub started_at: String,
    pub ended_at: String,
}

#[derive(Clone, Debug, PartialEq, uniffi::Record)]
pub struct MusicPlayCountEntry {
    pub file_path: String,
    pub source_id: Option<String>,
    pub play_count: i32,
    pub last_played_at: String,
}

#[derive(Clone, Debug, PartialEq, uniffi::Record)]
pub struct PodcastPlayedEntry {
    pub source_id: String,
    pub episode_guid: String,
    pub episode_title: Option<String>,
    pub episode_url: Option<String>,
    pub published_at: Option<String>,
    pub played_at: String,
}

#[derive(Clone, Debug, PartialEq, uniffi::Record)]
pub struct ProgramHistory {
    pub radio: Vec<RadioHistoryEntry>,
    pub music: Vec<MusicPlayCountEntry>,
    pub podcasts: Vec<PodcastPlayedEntry>,
}

pub const MAX_MANUAL_QUEUE: usize = 5;

#[derive(Clone, Debug, PartialEq, uniffi::Record)]
pub struct ManualQueueEntry {
    pub id: String,
    pub source_id: String,
    pub source_name: String,
    pub source_type: SourceType,
    pub title: String,
    pub file_path: Option<String>,
    pub episode: Option<EpisodeInfo>,
    pub duration_sec: Option<f64>,
}

#[derive(Clone, Debug, PartialEq, uniffi::Record)]
pub struct ManualQueueInput {
    pub source_id: String,
    pub file_path: Option<String>,
    pub episode: Option<EpisodeInfo>,
    pub duration_sec: Option<f64>,
}

#[derive(Clone, Debug, PartialEq, uniffi::Record)]
pub struct ActiveSnapshot {
    pub source: Source,
    pub title: String,
    pub file_path: Option<String>,
    pub episode: Option<EpisodeInfo>,
    pub slot_match: Option<SlotMatch>,
    pub on_fallback: bool,
    pub is_manual: bool,
    pub elapsed_sec: f64,
    pub duration_sec: Option<f64>,
    pub overrun_elapsed_sec: f64,
}

#[derive(Clone, Debug, PartialEq, uniffi::Record)]
pub struct UpcomingEntry {
    pub index: i32,
    pub is_current: bool,
    pub is_manual: bool,
    pub manual_id: Option<String>,
    pub starts_at: String,
    pub ends_at: Option<String>,
    pub duration_sec: Option<f64>,
    pub duration_estimated: bool,
    pub truncated: bool,
    pub title: String,
    pub source_id: String,
    pub source_name: String,
    pub source_type: SourceType,
    pub file_path: Option<String>,
    pub episode_guid: Option<String>,
    pub slot_id: Option<String>,
    pub slot_name: Option<String>,
    pub slot_window_start: Option<String>,
    pub slot_selection_mode: Option<SelectionMode>,
    pub on_fallback: bool,
    pub deck_index: Option<i32>,
    pub can_reorder: bool,
    pub can_remove: bool,
    pub can_skip_slot: bool,
}

#[derive(Clone, Debug, PartialEq, Eq, Hash, uniffi::Record)]
pub struct ConsumedSlotSource {
    pub slot_id: String,
    pub window_start: String,
    pub source_id: String,
}

#[derive(Clone, Debug, PartialEq, uniffi::Record)]
pub struct ProjectionData {
    pub sources: HashMap<String, Source>,
    pub peeked_decks: HashMap<String, Vec<String>>,
    pub durations: HashMap<String, f64>,
    pub episodes_by_source: HashMap<String, Vec<EpisodeInfo>>,
    pub played_guids: HashMap<String, Vec<String>>,
    pub manual_queue: Vec<ManualQueueEntry>,
    pub consumed_slot_sources: Vec<ConsumedSlotSource>,
}

#[derive(Clone, Debug, PartialEq, uniffi::Record)]
pub struct ProjectionResult {
    pub current: Option<UpcomingEntry>,
    pub items: Vec<UpcomingEntry>,
    pub skipped_slot_count: i32,
    pub manual_queue_count: i32,
}

#[derive(Clone, Debug, PartialEq, uniffi::Record)]
pub struct PlaybackItem {
    pub source: Source,
    pub media_target: String,
    pub is_http: bool,
    pub title: String,
    pub file_path: Option<String>,
    pub episode: Option<EpisodeInfo>,
    pub slot_match: Option<SlotMatch>,
    pub on_fallback: bool,
    pub is_manual: bool,
    pub duration_sec: Option<f64>,
    pub resume_position_sec: f64,
}

#[derive(Clone, Debug, PartialEq, uniffi::Record)]
pub struct NextPlayDecision {
    pub item: Option<PlaybackItem>,
    pub completed_slot_key: Option<SlotInstanceKey>,
    pub status_note_code: Option<String>,
    pub error_code: Option<String>,
    pub error_detail: Option<String>,
}

#[derive(Clone, Debug, Default, PartialEq, Eq, uniffi::Record)]
pub struct ImportSummary {
    pub sources_created: u32,
    pub sources_deduplicated: u32,
    pub sources_skipped_local: u32,
    pub contents_created: u32,
    pub contents_deduplicated: u32,
    pub programs_created: u32,
    pub programs_updated: u32,
    pub slots_skipped: u32,
}

#[derive(Clone, Debug, PartialEq, Eq, Serialize, Deserialize, uniffi::Record)]
pub struct FadeSettings {
    pub crossfade_ms: i32,
    pub same_source_crossfade_ms: i32,
}

#[derive(Clone, Debug, Default, PartialEq, uniffi::Record)]
pub struct TrackVoteState {
    pub file_path: String,
    pub vote: i32,
    pub like_count: i32,
    pub hotness: f64,
    pub hotness_updated_at: Option<String>,
    pub effective_hotness: f64,
    pub effective_weight: f64,
}

#[derive(Clone, Debug, PartialEq, Eq, uniffi::Record)]
pub struct PodcastCacheKey {
    pub source_id: String,
    pub episode_guid: String,
}

#[derive(Clone, Debug, PartialEq, uniffi::Record)]
pub struct CachedPodcastEpisode {
    pub source_id: String,
    pub source_name: String,
    pub episode_guid: String,
    pub file_name: String,
    pub episode_title: String,
    pub episode_url: String,
    pub published_at: Option<String>,
    pub duration_sec: Option<f64>,
    pub file_size_bytes: i64,
    pub downloaded_at: String,
    pub is_played: bool,
}

#[derive(Clone, Debug, PartialEq, uniffi::Record)]
pub struct BulkRatingResult {
    pub rated_count: u32,
    pub skipped_count: u32,
    pub updated_votes: Vec<TrackVoteState>,
}

#[derive(Clone, Debug, PartialEq, Eq, uniffi::Record)]
pub struct MusicPlayStats {
    pub file_path: String,
    pub total_play_count: i32,
    pub last_played_at: Option<String>,
}
