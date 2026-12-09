use std::collections::{HashMap, HashSet};

use serde::{Deserialize, Serialize};

use crate::db::RadioDb;
use crate::db_queries::utc_now_iso;
use crate::error::CoreError;
use crate::models::{
    ContentConfig, FadeSettings, ImportSummary, PodcastAgeFilter, PodcastOrder,
    ProgramCreateInput, ProgramDetail, ProgramSlotInput, ProgramUpdateInput, SelectionMode,
    Source, SourceInput, SourceType,
};

const SCHEMA_VERSION: u32 = 2;

#[derive(Debug, Clone, Serialize, Deserialize)]
struct ExportSettings {
    #[serde(default = "default_crossfade")]
    crossfade_ms: i32,
    #[serde(default = "default_crossfade")]
    same_source_crossfade_ms: i32,
}

#[derive(Debug, Clone, Serialize, Deserialize)]
struct ExportBundle {
    #[serde(default = "default_schema_version")]
    schema_version: u32,
    #[serde(default)]
    exported_at: Option<String>,
    #[serde(default)]
    active_program_name: Option<String>,
    #[serde(default, skip_serializing_if = "Option::is_none")]
    settings: Option<ExportSettings>,
    #[serde(default)]
    sources: Vec<ExportSource>,
    #[serde(default)]
    contents: Vec<ExportContent>,
    #[serde(default)]
    programs: Vec<ExportProgram>,
}

fn default_schema_version() -> u32 {
    SCHEMA_VERSION
}

#[derive(Debug, Clone, Serialize, Deserialize)]
struct ExportSource {
    #[serde(default)]
    id: Option<String>,
    name: String,
    #[serde(rename = "type")]
    source_type: String,
    #[serde(default)]
    url: Option<String>,
    #[serde(default)]
    path: Option<String>,
    #[serde(default)]
    podcast_order: Option<String>,
    #[serde(default)]
    podcast_age_filter: Option<String>,
}

#[derive(Debug, Clone, Serialize, Deserialize)]
struct ExportContent {
    #[serde(default)]
    id: Option<String>,
    name: String,
    parent_source_id: String,
    #[serde(default)]
    podcast_order: Option<String>,
    #[serde(default)]
    podcast_age_filter: Option<String>,
    #[serde(default)]
    content_config: Option<ContentConfig>,
}

#[derive(Debug, Clone, Serialize, Deserialize)]
struct ExportProgram {
    name: String,
    #[serde(default)]
    default_source_id: Option<String>,
    #[serde(default)]
    fallback_source_id: Option<String>,
    #[serde(default)]
    source_ids: Vec<String>,
    #[serde(default = "default_crossfade")]
    crossfade_ms: i32,
    #[serde(default)]
    slots: Vec<ExportSlot>,
}

fn default_crossfade() -> i32 {
    500
}

#[derive(Debug, Clone, Serialize, Deserialize)]
struct ExportSlot {
    name: String,
    #[serde(default = "default_true")]
    enabled: bool,
    #[serde(default)]
    selection_mode: Option<String>,
    start_minute: i32,
    end_minute: i32,
    #[serde(default)]
    repeat_hourly: bool,
    #[serde(default)]
    weekdays: Vec<i32>,
    #[serde(default = "default_true")]
    end_on_episode_conclude: bool,
    #[serde(default)]
    sort_order: i32,
    #[serde(default)]
    source_ids: Vec<String>,
}

fn default_true() -> bool {
    true
}

pub fn is_device_local_folder(source_type: &SourceType) -> bool {
    matches!(source_type, SourceType::File)
}

pub fn normalize_url(raw: &str) -> String {
    let trimmed = raw.trim();
    if let Some(scheme_end) = trimmed.find("://") {
        let scheme = trimmed[..scheme_end].to_ascii_lowercase();
        let rest = &trimmed[scheme_end + 3..];
        let (host, path) = match rest.find('/') {
            Some(idx) => (&rest[..idx], &rest[idx..]),
            None => (rest, ""),
        };
        let norm_path = if path.len() > 1 {
            path.trim_end_matches('/')
        } else {
            path
        };
        format!("{scheme}://{}{norm_path}", host.to_ascii_lowercase())
    } else {
        trimmed.trim_end_matches('/').to_string()
    }
}

pub fn normalize_path(raw: &str) -> String {
    raw.trim().replace('\\', "/").trim_matches('/').to_string()
}

fn source_dedup_key(
    source_type: &SourceType,
    url: Option<&str>,
    path: Option<&str>,
) -> Option<(String, String)> {
    match source_type {
        SourceType::Radio | SourceType::Podcast => {
            let u = url.map(normalize_url).unwrap_or_default();
            if u.is_empty() {
                None
            } else {
                Some((source_type.as_str().to_string(), u))
            }
        }
        SourceType::File => {
            let p = path.map(normalize_path).unwrap_or_default();
            Some((source_type.as_str().to_string(), p))
        }
    }
}

fn to_export_source(src: &Source) -> ExportSource {
    ExportSource {
        id: Some(src.id.clone()),
        name: src.name.clone(),
        source_type: src.source_type.as_str().to_string(),
        url: src.url.clone(),
        path: src.path.clone(),
        podcast_order: Some(src.podcast_order.as_str().to_string()),
        podcast_age_filter: Some(src.podcast_age_filter.as_str().to_string()),
    }
}

fn to_export_content(src: &Source) -> ExportContent {
    ExportContent {
        id: Some(src.id.clone()),
        name: src.name.clone(),
        parent_source_id: src.parent_source_id.clone().unwrap_or_default(),
        podcast_order: Some(src.podcast_order.as_str().to_string()),
        podcast_age_filter: Some(src.podcast_age_filter.as_str().to_string()),
        content_config: src.content_config.clone(),
    }
}

fn to_export_program(prog: &ProgramDetail, exported_ids: &HashSet<String>) -> ExportProgram {
    let slots = prog
        .slots
        .iter()
        .filter_map(|slot| {
            let portable_ids: Vec<String> = slot
                .source_ids
                .iter()
                .filter(|sid| exported_ids.contains(*sid))
                .cloned()
                .collect();
            if portable_ids.is_empty() {
                return None;
            }
            Some(ExportSlot {
                name: slot.name.clone(),
                enabled: slot.enabled,
                selection_mode: Some(slot.selection_mode.as_str().to_string()),
                start_minute: slot.start_minute,
                end_minute: slot.end_minute,
                repeat_hourly: slot.repeat_hourly,
                weekdays: slot.weekdays.clone(),
                end_on_episode_conclude: slot.end_on_episode_conclude,
                sort_order: slot.sort_order,
                source_ids: portable_ids,
            })
        })
        .collect();
    let portable_prog_sources: Vec<String> = prog
        .effective_source_ids()
        .into_iter()
        .filter(|sid| exported_ids.contains(sid))
        .collect();
    ExportProgram {
        name: prog.name.clone(),
        default_source_id: exported_ids
            .contains(&prog.default_source_id)
            .then(|| prog.default_source_id.clone()),
        fallback_source_id: exported_ids
            .contains(&prog.fallback_source_id)
            .then(|| prog.fallback_source_id.clone()),
        source_ids: portable_prog_sources,
        crossfade_ms: prog.crossfade_ms,
        slots,
    }
}

pub fn export_config_json(db: &RadioDb, program_id: Option<String>) -> Result<String, CoreError> {
    let all_sources = db.list_sources()?;
    let portable_sources: Vec<&Source> = all_sources
        .iter()
        .filter(|s| s.parent_source_id.is_none() && !is_device_local_folder(&s.source_type))
        .collect();
    let exported_root_ids: HashSet<String> =
        portable_sources.iter().map(|s| s.id.clone()).collect();
    let portable_contents: Vec<&Source> = all_sources
        .iter()
        .filter(|s| {
            s.parent_source_id
                .as_deref()
                .map(|pid| exported_root_ids.contains(pid))
                .unwrap_or(false)
                && !is_device_local_folder(&s.source_type)
        })
        .collect();
    let mut exported_ids = exported_root_ids;
    for c in &portable_contents {
        exported_ids.insert(c.id.clone());
    }

    let list = db.list_programs()?;
    let target_ids: Vec<String> = match program_id {
        Some(pid) => vec![pid],
        None => list.programs.into_iter().map(|p| p.id).collect(),
    };
    let mut programs = Vec::with_capacity(target_ids.len());
    let mut active_name = None;
    for pid in target_ids {
        let detail = db.get_program(pid)?;
        if detail.id == list.active_program_id {
            active_name = Some(detail.name.clone());
        }
        programs.push(to_export_program(&detail, &exported_ids));
    }

    let fade = db.get_fade_settings()?;
    let bundle = ExportBundle {
        schema_version: SCHEMA_VERSION,
        exported_at: Some(utc_now_iso()),
        active_program_name: active_name,
        settings: Some(ExportSettings {
            crossfade_ms: fade.crossfade_ms,
            same_source_crossfade_ms: fade.same_source_crossfade_ms,
        }),
        sources: portable_sources.into_iter().map(to_export_source).collect(),
        contents: portable_contents
            .into_iter()
            .map(to_export_content)
            .collect(),
        programs,
    };
    serde_json::to_string_pretty(&bundle).map_err(|e| {
        CoreError::validation(
            "serialize_error",
            format!("Failed to serialize export JSON: {e}"),
        )
    })
}

fn parse_export_source_type(raw: &str) -> Result<SourceType, CoreError> {
    match raw.trim().to_ascii_lowercase().as_str() {
        "radio" => Ok(SourceType::Radio),
        "file" => Ok(SourceType::File),
        "podcast" => Ok(SourceType::Podcast),
        other => Err(CoreError::validation(
            "invalid_source_type",
            format!("Unsupported source type: {other}"),
        )),
    }
}

fn default_local_source_id(sources: &[Source]) -> Option<String> {
    let roots: Vec<&Source> = sources
        .iter()
        .filter(|s| s.parent_source_id.is_none())
        .collect();
    roots
        .iter()
        .find(|s| s.id == "nas_default")
        .or_else(|| roots.iter().find(|s| s.source_type == SourceType::File))
        .or_else(|| roots.first())
        .map(|s| s.id.clone())
}

fn default_fallback_source_id(sources: &[Source]) -> Option<String> {
    let roots: Vec<&Source> = sources
        .iter()
        .filter(|s| s.parent_source_id.is_none())
        .collect();
    roots
        .iter()
        .find(|s| s.id == "br3_live")
        .or_else(|| roots.iter().find(|s| s.source_type == SourceType::Radio))
        .or_else(|| roots.first())
        .map(|s| s.id.clone())
}

pub fn import_config_json(db: &RadioDb, json_text: &str) -> Result<ImportSummary, CoreError> {
    let bundle: ExportBundle = serde_json::from_str(json_text)
        .map_err(|e| CoreError::validation("invalid_json", format!("Invalid JSON: {e}")))?;
    if bundle.schema_version != 1 && bundle.schema_version != SCHEMA_VERSION {
        return Err(CoreError::validation(
            "unsupported_schema_version",
            format!(
                "Unsupported export schema version: {}",
                bundle.schema_version
            ),
        ));
    }

    let mut summary = ImportSummary::default();
    let existing_sources = db.list_sources()?;
    let mut dedup_index: HashMap<(String, String), String> = HashMap::new();
    let mut content_dedup_index: HashMap<(String, String), String> = HashMap::new();
    let mut non_local_ids: HashSet<String> = HashSet::new();
    let mut root_type_by_id: HashMap<String, SourceType> = HashMap::new();

    for src in &existing_sources {
        if !is_device_local_folder(&src.source_type) {
            non_local_ids.insert(src.id.clone());
        }
        if let Some(pid) = src.parent_source_id.as_ref() {
            let key = (pid.clone(), src.name.trim().to_lowercase());
            content_dedup_index
                .entry(key)
                .or_insert_with(|| src.id.clone());
        } else {
            root_type_by_id.insert(src.id.clone(), src.source_type.clone());
            if let Some(key) =
                source_dedup_key(&src.source_type, src.url.as_deref(), src.path.as_deref())
            {
                dedup_index.entry(key).or_insert_with(|| src.id.clone());
            }
        }
    }

    let mut id_map: HashMap<String, String> = HashMap::new();
    for src in &bundle.sources {
        let source_type = parse_export_source_type(&src.source_type)?;
        if is_device_local_folder(&source_type) {
            summary.sources_skipped_local += 1;
            continue;
        }
        let key = source_dedup_key(&source_type, src.url.as_deref(), src.path.as_deref())
            .ok_or_else(|| {
                CoreError::validation(
                    "invalid_source_url",
                    format!("Source '{}' is missing a valid URL", src.name),
                )
            })?;
        let target_id = if let Some(existing_id) = dedup_index.get(&key) {
            summary.sources_deduplicated += 1;
            existing_id.clone()
        } else {
            let input = SourceInput {
                name: src.name.clone(),
                source_type: source_type.clone(),
                url: src.url.clone(),
                path: None,
                podcast_order: PodcastOrder::parse(
                    src.podcast_order.as_deref().unwrap_or("newest_first"),
                ),
                podcast_age_filter: PodcastAgeFilter::parse(
                    src.podcast_age_filter.as_deref().unwrap_or("all"),
                ),
                parent_source_id: None,
                content_config: None,
            };
            let created = db.create_source(input)?;
            summary.sources_created += 1;
            dedup_index.insert(key, created.id.clone());
            non_local_ids.insert(created.id.clone());
            root_type_by_id.insert(created.id.clone(), source_type);
            created.id
        };
        if let Some(old_id) = src.id.as_deref() {
            id_map.insert(old_id.to_string(), target_id);
        }
    }

    for item in &bundle.contents {
        let mapped_parent = id_map.get(&item.parent_source_id).cloned().or_else(|| {
            non_local_ids
                .contains(&item.parent_source_id)
                .then(|| item.parent_source_id.clone())
        });
        let Some(parent_id) = mapped_parent else {
            summary.sources_skipped_local += 1;
            continue;
        };
        let Some(parent_type) = root_type_by_id.get(&parent_id).cloned() else {
            summary.sources_skipped_local += 1;
            continue;
        };
        if is_device_local_folder(&parent_type) {
            summary.sources_skipped_local += 1;
            continue;
        }
        let ckey = (parent_id.clone(), item.name.trim().to_lowercase());
        let target_id = if let Some(existing_id) = content_dedup_index.get(&ckey) {
            summary.contents_deduplicated += 1;
            existing_id.clone()
        } else {
            let created = db.create_source(SourceInput {
                name: item.name.clone(),
                source_type: parent_type,
                url: None,
                path: None,
                podcast_order: PodcastOrder::parse(
                    item.podcast_order.as_deref().unwrap_or("newest_first"),
                ),
                podcast_age_filter: PodcastAgeFilter::parse(
                    item.podcast_age_filter.as_deref().unwrap_or("all"),
                ),
                parent_source_id: Some(parent_id),
                content_config: item.content_config.clone(),
            })?;
            summary.contents_created += 1;
            content_dedup_index.insert(ckey, created.id.clone());
            non_local_ids.insert(created.id.clone());
            created.id
        };
        if let Some(old_id) = item.id.as_deref() {
            id_map.insert(old_id.to_string(), target_id);
        }
    }

    let all_sources_after = db.list_sources()?;
    let fallback_local = default_local_source_id(&all_sources_after).ok_or_else(|| {
        CoreError::validation("no_sources_available", "No sources available for import")
    })?;
    let fallback_radio =
        default_fallback_source_id(&all_sources_after).unwrap_or_else(|| fallback_local.clone());

    let existing_progs = db.list_programs()?.programs;
    let mut existing_by_name: HashMap<String, String> = existing_progs
        .into_iter()
        .map(|p| (p.name.trim().to_lowercase(), p.id))
        .collect();

    for prog in &bundle.programs {
        let name = prog.name.trim();
        if name.is_empty() {
            continue;
        }
        let source_ids = resolve_program_sources(
            prog,
            &id_map,
            &non_local_ids,
            &fallback_local,
            &fallback_radio,
        );
        let mut slots = Vec::new();
        for (idx, slot) in prog.slots.iter().enumerate() {
            let mut mapped_sids = Vec::new();
            let mut seen = HashSet::new();
            for sid in &slot.source_ids {
                let resolved = id_map
                    .get(sid)
                    .cloned()
                    .or_else(|| non_local_ids.contains(sid).then(|| sid.clone()));
                if let Some(target_sid) = resolved {
                    if seen.insert(target_sid.clone()) {
                        mapped_sids.push(target_sid);
                    }
                }
            }
            if mapped_sids.is_empty() {
                summary.slots_skipped += 1;
                continue;
            }
            let weekdays = if slot.weekdays.is_empty() {
                vec![0, 1, 2, 3, 4, 5, 6]
            } else {
                slot.weekdays.clone()
            };
            slots.push(ProgramSlotInput {
                id: None,
                name: slot.name.clone(),
                enabled: slot.enabled,
                selection_mode: SelectionMode::parse(
                    slot.selection_mode.as_deref().unwrap_or("queue"),
                ),
                start_minute: slot.start_minute,
                end_minute: slot.end_minute,
                repeat_hourly: slot.repeat_hourly,
                weekdays,
                end_on_episode_conclude: slot.end_on_episode_conclude,
                sort_order: if slot.sort_order >= 0 {
                    slot.sort_order
                } else {
                    idx as i32
                },
                source_ids: mapped_sids,
            });
        }
        let crossfade = prog.crossfade_ms.clamp(0, 10_000);
        let name_key = name.to_lowercase();
        if let Some(existing_id) = existing_by_name.get(&name_key).cloned() {
            db.update_program(
                existing_id,
                ProgramUpdateInput {
                    name: name.to_string(),
                    source_ids,
                    crossfade_ms: crossfade,
                    slots,
                },
            )?;
            summary.programs_updated += 1;
        } else {
            let created = db.create_program(ProgramCreateInput {
                name: name.to_string(),
                source_ids: source_ids.clone(),
                crossfade_ms: crossfade,
            })?;
            if !slots.is_empty() {
                db.update_program(
                    created.id.clone(),
                    ProgramUpdateInput {
                        name: name.to_string(),
                        source_ids,
                        crossfade_ms: crossfade,
                        slots,
                    },
                )?;
            }
            existing_by_name.insert(name_key, created.id);
            summary.programs_created += 1;
        }
    }

    if let Some(ext) = &bundle.settings {
        db.set_fade_settings(FadeSettings {
            crossfade_ms: ext.crossfade_ms.clamp(0, 5000),
            same_source_crossfade_ms: ext.same_source_crossfade_ms.clamp(0, 5000),
        })?;
    }

    Ok(summary)
}

fn resolve_mapped_source(
    raw_id: Option<&str>,
    id_map: &HashMap<String, String>,
    non_local_ids: &HashSet<String>,
    default_id: &str,
) -> String {
    let Some(sid) = raw_id else {
        return default_id.to_string();
    };
    if let Some(mapped) = id_map.get(sid) {
        return mapped.clone();
    }
    if non_local_ids.contains(sid) {
        return sid.to_string();
    }
    default_id.to_string()
}

fn push_unique_source(out: &mut Vec<String>, seen: &mut HashSet<String>, sid: String) {
    if !sid.is_empty() && seen.insert(sid.clone()) {
        out.push(sid);
    }
}

fn resolve_program_sources(
    prog: &ExportProgram,
    id_map: &HashMap<String, String>,
    non_local_ids: &HashSet<String>,
    fallback_local: &str,
    fallback_radio: &str,
) -> Vec<String> {
    let mut out = Vec::new();
    let mut seen = HashSet::new();

    if !prog.source_ids.is_empty() {
        if prog.default_source_id.is_none() {
            push_unique_source(&mut out, &mut seen, fallback_local.to_string());
        }
        for sid in &prog.source_ids {
            let resolved = id_map
                .get(sid)
                .cloned()
                .or_else(|| non_local_ids.contains(sid).then(|| sid.clone()));
            if let Some(target_sid) = resolved {
                push_unique_source(&mut out, &mut seen, target_sid);
            }
        }
    } else {
        push_unique_source(
            &mut out,
            &mut seen,
            resolve_mapped_source(
                prog.default_source_id.as_deref(),
                id_map,
                non_local_ids,
                fallback_local,
            ),
        );
        push_unique_source(
            &mut out,
            &mut seen,
            resolve_mapped_source(
                prog.fallback_source_id.as_deref(),
                id_map,
                non_local_ids,
                fallback_radio,
            ),
        );
    }

    if out.is_empty() {
        push_unique_source(&mut out, &mut seen, fallback_local.to_string());
        push_unique_source(&mut out, &mut seen, fallback_radio.to_string());
    }
    out
}

#[uniffi::export]
pub fn export_config_json_from_db(
    db_path: String,
    program_id: Option<String>,
) -> Result<String, CoreError> {
    let db = RadioDb::open_internal(&db_path)?;
    export_config_json(&db, program_id)
}

#[uniffi::export]
pub fn import_config_json_to_db(
    db_path: String,
    json_text: String,
) -> Result<ImportSummary, CoreError> {
    let db = RadioDb::open_internal(&db_path)?;
    import_config_json(&db, &json_text)
}

#[cfg(test)]
mod tests {
    use super::*;
    use uuid::Uuid;

    fn temp_db(name: &str) -> (std::path::PathBuf, RadioDb) {
        let path = std::env::temp_dir().join(format!("radio_cfg_io_{name}_{}.db", Uuid::new_v4()));
        let db = RadioDb::open_internal(&path.to_string_lossy()).unwrap();
        (path, db)
    }

    #[test]
    fn export_skips_device_local_folders_and_import_deduplicates() {
        let (path_a, db_a) = temp_db("src_a");
        let (path_b, db_b) = temp_db("src_b");

        // Add a device-local Android SAF folder + a new radio + a new podcast + portable & local Contents on device A
        let local_folder = db_a
            .create_source(SourceInput {
                name: "Phone Music".into(),
                source_type: SourceType::File,
                url: None,
                path: Some("content://com.android.externalstorage/tree/primary%3AMusic".into()),
                podcast_order: PodcastOrder::NewestFirst,
                podcast_age_filter: PodcastAgeFilter::All,
                parent_source_id: None,
                content_config: None,
            })
            .unwrap();
        let _local_playlist = db_a
            .create_source(SourceInput {
                name: "Phone Jazz".into(),
                source_type: SourceType::File,
                url: None,
                path: None,
                podcast_order: PodcastOrder::NewestFirst,
                podcast_age_filter: PodcastAgeFilter::All,
                parent_source_id: Some(local_folder.id.clone()),
                content_config: Some(ContentConfig {
                    selected_dirs: vec!["Jazz".into()],
                    ..ContentConfig::default()
                }),
            })
            .unwrap();
        let custom_radio = db_a
            .create_source(SourceInput {
                name: "Jazz FM".into(),
                source_type: SourceType::Radio,
                url: Some("https://Jazz.Example.com/live/".into()),
                path: None,
                podcast_order: PodcastOrder::NewestFirst,
                podcast_age_filter: PodcastAgeFilter::All,
                parent_source_id: None,
                content_config: None,
            })
            .unwrap();
        let jazz_news = db_a
            .create_source(SourceInput {
                name: "Jazz News Window".into(),
                source_type: SourceType::Radio,
                url: None,
                path: None,
                podcast_order: PodcastOrder::NewestFirst,
                podcast_age_filter: PodcastAgeFilter::All,
                parent_source_id: Some(custom_radio.id.clone()),
                content_config: Some(ContentConfig {
                    radio_window: Some(crate::models::RadioTimeWindow {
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
        let custom_pod = db_a
            .create_source(SourceInput {
                name: "Tech Daily".into(),
                source_type: SourceType::Podcast,
                url: Some("https://feeds.example.com/tech.xml".into()),
                path: None,
                podcast_order: PodcastOrder::OldestFirst,
                podcast_age_filter: PodcastAgeFilter::ThisWeek,
                parent_source_id: None,
                content_config: None,
            })
            .unwrap();

        let prog = db_a
            .create_program(ProgramCreateInput {
                name: "Workday".into(),
                source_ids: vec![
                    local_folder.id.clone(),
                    custom_radio.id.clone(),
                    "br3_live".into(),
                ],
                crossfade_ms: 750,
            })
            .unwrap();
        db_a.update_program(
            prog.id.clone(),
            ProgramUpdateInput {
                name: "Workday".into(),
                source_ids: vec![
                    local_folder.id.clone(),
                    custom_radio.id.clone(),
                    "br3_live".into(),
                ],
                crossfade_ms: 750,
                slots: vec![
                    ProgramSlotInput {
                        id: None,
                        name: "Local Only Slot".into(),
                        enabled: true,
                        selection_mode: SelectionMode::Queue,
                        start_minute: 420,
                        end_minute: 450,
                        repeat_hourly: false,
                        weekdays: vec![0, 1, 2, 3, 4],
                        end_on_episode_conclude: true,
                        sort_order: 0,
                        source_ids: vec![local_folder.id],
                    },
                    ProgramSlotInput {
                        id: None,
                        name: "Tech Briefing".into(),
                        enabled: true,
                        selection_mode: SelectionMode::Queue,
                        start_minute: 480,
                        end_minute: 510,
                        repeat_hourly: false,
                        weekdays: vec![0, 1, 2, 3, 4],
                        end_on_episode_conclude: true,
                        sort_order: 1,
                        source_ids: vec![custom_pod.id, jazz_news.id],
                    },
                ],
            },
        )
        .unwrap();

        // Export only Workday + all portable sources & contents
        let exported = export_config_json(&db_a, Some(prog.id)).unwrap();
        assert!(!exported.contains("content://com.android.externalstorage"));
        assert!(!exported.contains("Phone Jazz"));
        assert!(!exported.contains("Local Only Slot"));
        assert!(exported.contains("Jazz FM"));
        assert!(exported.contains("Jazz News Window"));
        assert!(exported.contains("Tech Daily"));

        // Pre-seed Jazz FM on device B with normalized-equivalent URL to verify deduplication
        let existing_jazz = db_b
            .create_source(SourceInput {
                name: "Existing Jazz".into(),
                source_type: SourceType::Radio,
                url: Some("https://jazz.example.com/live".into()),
                path: None,
                podcast_order: PodcastOrder::NewestFirst,
                podcast_age_filter: PodcastAgeFilter::All,
                parent_source_id: None,
                content_config: None,
            })
            .unwrap();

        let summary = import_config_json(&db_b, &exported).unwrap();
        // Tech Daily created; Jazz News Window content created; seeded presets + Jazz FM deduplicated
        assert_eq!(summary.sources_created, 1);
        assert!(summary.sources_deduplicated >= 2);
        assert_eq!(summary.contents_created, 1);
        assert_eq!(summary.contents_deduplicated, 0);
        assert_eq!(summary.sources_skipped_local, 0);
        assert_eq!(summary.programs_created, 1);
        assert_eq!(summary.programs_updated, 0);

        // Re-importing the exact same JSON deduplicates sources + contents and updates Workday in-place
        let second = import_config_json(&db_b, &exported).unwrap();
        assert_eq!(second.sources_created, 0);
        assert_eq!(second.contents_created, 0);
        assert_eq!(second.contents_deduplicated, 1);
        assert_eq!(second.programs_created, 0);
        assert_eq!(second.programs_updated, 1);

        // Verify imported content points to deduplicated existing_jazz parent
        let contents_b = db_b.list_contents(None).unwrap();
        assert_eq!(contents_b.len(), 1);
        assert_eq!(
            contents_b[0].parent_source_id.as_deref(),
            Some(existing_jazz.id.as_str())
        );

        // Verify imported Workday points to nas_default (device B local folder) -> existing_jazz -> br3_live
        let progs_b = db_b.list_programs().unwrap().programs;
        let workday = progs_b.iter().find(|p| p.name == "Workday").unwrap();
        let detail = db_b.get_program(workday.id.clone()).unwrap();
        assert_eq!(detail.default_source_id, "nas_default");
        assert_eq!(detail.fallback_source_id, existing_jazz.id);
        assert_eq!(
            detail.source_ids,
            vec!["nas_default", existing_jazz.id.as_str(), "br3_live"]
        );
        assert_eq!(detail.slots.len(), 1);
        assert_eq!(detail.slots[0].name, "Tech Briefing");
        assert!(detail.slots[0].source_ids.contains(&contents_b[0].id));

        // Legacy schema_version=1 JSON without source_ids array still imports cleanly
        let legacy_json = r#"{
            "schema_version": 1,
            "sources": [
                {"id": "loc1", "name": "USB", "type": "file", "path": "/mnt/usb"}
            ],
            "programs": [
                {
                    "name": "Legacy",
                    "default_source_id": "antenne_bayern",
                    "fallback_source_id": "br3_live",
                    "crossfade_ms": 500,
                    "slots": []
                }
            ]
        }"#;
        let legacy_sum = import_config_json(&db_b, legacy_json).unwrap();
        assert_eq!(legacy_sum.sources_skipped_local, 1);
        assert_eq!(legacy_sum.sources_created, 0);
        let progs_after = db_b.list_programs().unwrap().programs;
        let legacy_prog = progs_after.iter().find(|p| p.name == "Legacy").unwrap();
        assert_eq!(legacy_prog.source_ids, vec!["antenne_bayern", "br3_live"]);

        let _ = std::fs::remove_file(path_a);
        let _ = std::fs::remove_file(path_b);
    }

    #[test]
    fn export_and_import_round_trip_fade_settings_and_omit_backwards_compat() {
        let (path_a, db_a) = temp_db("fade_a");
        let (path_b, db_b) = temp_db("fade_b");

        db_a.set_fade_settings(FadeSettings {
            crossfade_ms: 1750,
            same_source_crossfade_ms: 250,
        })
        .unwrap();
        let exported = export_config_json(&db_a, None).unwrap();
        assert!(exported.contains("\"same_source_crossfade_ms\": 250"));

        import_config_json(&db_b, &exported).unwrap();
        let imported = db_b.get_fade_settings().unwrap();
        assert_eq!(imported.crossfade_ms, 1750);
        assert_eq!(imported.same_source_crossfade_ms, 250);

        // Bundle without `settings` leaves existing settings untouched
        let no_settings = r#"{"schema_version":2,"sources":[],"programs":[]}"#;
        import_config_json(&db_b, no_settings).unwrap();
        assert_eq!(db_b.get_fade_settings().unwrap(), imported);

        let _ = std::fs::remove_file(path_a);
        let _ = std::fs::remove_file(path_b);
    }
}
