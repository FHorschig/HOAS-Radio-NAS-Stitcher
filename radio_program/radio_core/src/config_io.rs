use std::collections::{HashMap, HashSet};

use serde::{Deserialize, Serialize};

use crate::db::{RadioDb, DEFAULT_CROSSFADE_MS, MAX_CROSSFADE_MS};
use crate::db_queries::utc_now_iso;
use crate::error::CoreError;
use crate::models::{
    ContentConfig, FadeSettings, ImportSummary, PodcastAgeFilter, PodcastFillMode, PodcastOrder,
    ProgramCreateInput, ProgramDetail, ProgramSlotInput, ProgramUpdateInput, SelectionMode, Source,
    SourceInput, SourceType,
};

const SCHEMA_VERSION: u32 = 2;

#[derive(Debug, Clone, Serialize, Deserialize)]
struct ExportSettings {
    #[serde(default = "default_crossfade")]
    crossfade_ms: i32,
    #[serde(default = "default_crossfade")]
    same_source_crossfade_ms: i32,
    #[serde(default, skip_serializing_if = "Option::is_none")]
    auto_delete_played_episodes: Option<bool>,
}

#[derive(Debug, Clone, Serialize, Deserialize)]
struct ExportBundle {
    #[serde(default = "default_schema_version")]
    schema_version: u32,
    #[serde(default)]
    exported_at: Option<String>,
    #[serde(default, skip_serializing_if = "Option::is_none")]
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
    DEFAULT_CROSSFADE_MS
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
    repeat_until_minute: Option<i32>,
    #[serde(default)]
    weekdays: Vec<i32>,
    #[serde(default, skip_serializing_if = "Option::is_none")]
    soft_end: Option<bool>,
    #[serde(default, skip_serializing_if = "HashMap::is_empty")]
    source_fill_modes: HashMap<String, PodcastFillMode>,
    #[serde(default, skip_serializing_if = "Option::is_none")]
    end_on_episode_conclude: Option<bool>,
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

fn has_unsafe_path_prefix(trimmed: &str) -> bool {
    if trimmed.is_empty()
        || trimmed.contains("://")
        || trimmed.contains('\0')
        || trimmed.starts_with('/')
        || trimmed.starts_with('\\')
    {
        return true;
    }
    let bytes = trimmed.as_bytes();
    bytes.len() >= 2 && bytes[0].is_ascii_alphabetic() && bytes[1] == b':'
}

pub fn sanitize_portable_file_path(raw: Option<&str>) -> String {
    let Some(raw) = raw else {
        return String::new();
    };
    let trimmed = raw.trim();
    if has_unsafe_path_prefix(trimmed) {
        return String::new();
    }
    let norm = normalize_path(trimmed);
    if norm.is_empty()
        || norm
            .split('/')
            .any(|seg| seg.is_empty() || seg == "." || seg == "..")
    {
        return String::new();
    }
    norm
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
    let path = if is_device_local_folder(&src.source_type) {
        Some(sanitize_portable_file_path(src.path.as_deref()))
    } else {
        src.path.clone()
    };
    ExportSource {
        id: Some(src.id.clone()),
        name: src.name.clone(),
        source_type: src.source_type.as_str().to_string(),
        url: src.url.clone(),
        path,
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
            let exported_slot_ids: Vec<String> = slot
                .source_ids
                .iter()
                .filter(|sid| exported_ids.contains(*sid))
                .cloned()
                .collect();
            if exported_slot_ids.is_empty() {
                return None;
            }
            let source_fill_modes: HashMap<String, PodcastFillMode> = slot
                .source_fill_modes
                .iter()
                .filter(|(sid, _)| exported_slot_ids.contains(*sid))
                .map(|(sid, mode)| (sid.clone(), *mode))
                .collect();
            Some(ExportSlot {
                name: slot.name.clone(),
                enabled: slot.enabled,
                selection_mode: Some(slot.selection_mode.as_str().to_string()),
                start_minute: slot.start_minute,
                end_minute: slot.end_minute,
                repeat_hourly: slot.repeat_hourly,
                repeat_until_minute: if slot.repeat_hourly {
                    slot.repeat_until_minute
                } else {
                    None
                },
                weekdays: slot.weekdays.clone(),
                soft_end: Some(slot.soft_end),
                source_fill_modes,
                end_on_episode_conclude: None,
                sort_order: slot.sort_order,
                source_ids: exported_slot_ids,
            })
        })
        .collect();
    let exported_prog_sources: Vec<String> = prog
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
        source_ids: exported_prog_sources,
        crossfade_ms: prog.crossfade_ms,
        slots,
    }
}

fn collect_export_catalog(all_sources: &[Source]) -> (Vec<&Source>, Vec<&Source>) {
    let roots: Vec<&Source> = all_sources
        .iter()
        .filter(|s| s.parent_source_id.is_none())
        .collect();
    let root_ids: HashSet<&str> = roots.iter().map(|s| s.id.as_str()).collect();
    let contents: Vec<&Source> = all_sources
        .iter()
        .filter(|s| {
            s.parent_source_id
                .as_deref()
                .is_some_and(|pid| root_ids.contains(pid))
        })
        .collect();
    (roots, contents)
}

fn collect_program_referenced_ids(prog: &ProgramDetail) -> HashSet<String> {
    let mut referenced = HashSet::new();
    if !prog.default_source_id.is_empty() {
        referenced.insert(prog.default_source_id.clone());
    }
    if !prog.fallback_source_id.is_empty() {
        referenced.insert(prog.fallback_source_id.clone());
    }
    for sid in &prog.source_ids {
        if !sid.is_empty() {
            referenced.insert(sid.clone());
        }
    }
    for slot in &prog.slots {
        for sid in &slot.source_ids {
            if !sid.is_empty() {
                referenced.insert(sid.clone());
            }
        }
    }
    referenced
}

fn serialize_export_bundle(bundle: &ExportBundle) -> Result<String, CoreError> {
    serde_json::to_string_pretty(bundle).map_err(|e| {
        CoreError::validation(
            "serialize_error",
            format!("Failed to serialize export JSON: {e}"),
        )
    })
}

fn export_single_program_bundle(
    db: &RadioDb,
    program_id: String,
    roots: Vec<&Source>,
    contents: Vec<&Source>,
) -> Result<ExportBundle, CoreError> {
    let detail = db.get_program(program_id)?;
    let referenced = collect_program_referenced_ids(&detail);
    let scoped_contents: Vec<&Source> = contents
        .into_iter()
        .filter(|c| referenced.contains(&c.id))
        .collect();
    let mut required_roots: HashSet<&str> = referenced.iter().map(String::as_str).collect();
    for content in &scoped_contents {
        if let Some(pid) = content.parent_source_id.as_deref() {
            required_roots.insert(pid);
        }
    }
    let scoped_sources: Vec<&Source> = roots
        .into_iter()
        .filter(|s| required_roots.contains(s.id.as_str()))
        .collect();
    let mut exported_ids: HashSet<String> = scoped_sources.iter().map(|s| s.id.clone()).collect();
    exported_ids.extend(scoped_contents.iter().map(|c| c.id.clone()));

    Ok(ExportBundle {
        schema_version: SCHEMA_VERSION,
        exported_at: Some(utc_now_iso()),
        active_program_name: None,
        settings: None,
        sources: scoped_sources.into_iter().map(to_export_source).collect(),
        contents: scoped_contents.into_iter().map(to_export_content).collect(),
        programs: vec![to_export_program(&detail, &exported_ids)],
    })
}

fn export_full_bundle(
    db: &RadioDb,
    roots: Vec<&Source>,
    contents: Vec<&Source>,
) -> Result<ExportBundle, CoreError> {
    let mut exported_ids: HashSet<String> = roots.iter().map(|s| s.id.clone()).collect();
    exported_ids.extend(contents.iter().map(|c| c.id.clone()));

    let list = db.list_programs()?;
    let mut programs = Vec::with_capacity(list.programs.len());
    let mut active_name = None;
    for summary in list.programs {
        let detail = db.get_program(summary.id)?;
        if detail.id == list.active_program_id {
            active_name = Some(detail.name.clone());
        }
        programs.push(to_export_program(&detail, &exported_ids));
    }

    let fade = db.get_fade_settings()?;
    let auto_del = db.get_auto_delete_played_episodes()?;
    Ok(ExportBundle {
        schema_version: SCHEMA_VERSION,
        exported_at: Some(utc_now_iso()),
        active_program_name: active_name,
        settings: Some(ExportSettings {
            crossfade_ms: fade.crossfade_ms,
            same_source_crossfade_ms: fade.same_source_crossfade_ms,
            auto_delete_played_episodes: Some(auto_del),
        }),
        sources: roots.into_iter().map(to_export_source).collect(),
        contents: contents.into_iter().map(to_export_content).collect(),
        programs,
    })
}

pub fn export_config_json(db: &RadioDb, program_id: Option<String>) -> Result<String, CoreError> {
    let all_sources = db.list_sources()?;
    let (roots, contents) = collect_export_catalog(&all_sources);
    let bundle = match program_id {
        Some(pid) => export_single_program_bundle(db, pid, roots, contents)?,
        None => export_full_bundle(db, roots, contents)?,
    };
    serialize_export_bundle(&bundle)
}

pub fn export_sources_json(db: &RadioDb) -> Result<String, CoreError> {
    let roots = db.list_root_sources()?;
    let sources = roots.iter().map(to_export_source).collect();
    let bundle = ExportBundle {
        schema_version: SCHEMA_VERSION,
        exported_at: Some(utc_now_iso()),
        active_program_name: None,
        settings: None,
        sources,
        contents: Vec::new(),
        programs: Vec::new(),
    };
    serialize_export_bundle(&bundle)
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

struct ImportIndexes {
    url_dedup: HashMap<(String, String), String>,
    file_by_id: HashSet<String>,
    file_by_rel_path: HashMap<String, String>,
    file_by_name: HashMap<String, String>,
    content_dedup: HashMap<(String, String), String>,
    known_ids: HashSet<String>,
    root_type_by_id: HashMap<String, SourceType>,
    source_type_by_id: HashMap<String, SourceType>,
}

impl ImportIndexes {
    fn from_sources(existing_sources: &[Source]) -> Self {
        let mut indexes = Self {
            url_dedup: HashMap::new(),
            file_by_id: HashSet::new(),
            file_by_rel_path: HashMap::new(),
            file_by_name: HashMap::new(),
            content_dedup: HashMap::new(),
            known_ids: HashSet::new(),
            root_type_by_id: HashMap::new(),
            source_type_by_id: HashMap::new(),
        };
        for src in existing_sources {
            indexes.known_ids.insert(src.id.clone());
            indexes
                .source_type_by_id
                .insert(src.id.clone(), src.source_type.clone());
            if let Some(pid) = src.parent_source_id.as_ref() {
                let key = (pid.clone(), src.name.trim().to_lowercase());
                indexes
                    .content_dedup
                    .entry(key)
                    .or_insert_with(|| src.id.clone());
            } else {
                indexes.register_root(src);
            }
        }
        indexes
    }

    fn register_root(&mut self, src: &Source) {
        self.root_type_by_id
            .insert(src.id.clone(), src.source_type.clone());
        self.source_type_by_id
            .insert(src.id.clone(), src.source_type.clone());
        if src.source_type == SourceType::File {
            self.file_by_id.insert(src.id.clone());
            let safe_path = sanitize_portable_file_path(src.path.as_deref());
            if !safe_path.is_empty() {
                self.file_by_rel_path
                    .entry(safe_path)
                    .or_insert_with(|| src.id.clone());
            }
            self.file_by_name
                .entry(src.name.trim().to_lowercase())
                .or_insert_with(|| src.id.clone());
        } else if let Some(key) =
            source_dedup_key(&src.source_type, src.url.as_deref(), src.path.as_deref())
        {
            self.url_dedup.entry(key).or_insert_with(|| src.id.clone());
        }
    }

    fn match_file_source(&self, src: &ExportSource, safe_path: &str) -> Option<String> {
        if let Some(id) = src.id.as_deref().filter(|id| self.file_by_id.contains(*id)) {
            return Some(id.to_string());
        }
        if !safe_path.is_empty() {
            if let Some(id) = self.file_by_rel_path.get(safe_path) {
                return Some(id.clone());
            }
        }
        self.file_by_name
            .get(&src.name.trim().to_lowercase())
            .cloned()
    }

    fn resolve_ref(&self, sid: &str, id_map: &HashMap<String, String>) -> Option<String> {
        id_map
            .get(sid)
            .cloned()
            .or_else(|| self.known_ids.contains(sid).then(|| sid.to_string()))
    }
}

fn import_file_source(
    db: &RadioDb,
    src: &ExportSource,
    indexes: &mut ImportIndexes,
    summary: &mut ImportSummary,
) -> Result<String, CoreError> {
    let safe_path = sanitize_portable_file_path(src.path.as_deref());
    if let Some(existing_id) = indexes.match_file_source(src, &safe_path) {
        summary.sources_deduplicated += 1;
        return Ok(existing_id);
    }
    let created = db.create_source(SourceInput {
        name: src.name.clone(),
        source_type: SourceType::File,
        url: None,
        path: Some(safe_path),
        podcast_order: PodcastOrder::parse(src.podcast_order.as_deref().unwrap_or("newest_first")),
        podcast_age_filter: PodcastAgeFilter::parse(
            src.podcast_age_filter.as_deref().unwrap_or("all"),
        ),
        parent_source_id: None,
        content_config: None,
    })?;
    summary.sources_created += 1;
    indexes.known_ids.insert(created.id.clone());
    indexes.register_root(&created);
    Ok(created.id)
}

fn import_network_source(
    db: &RadioDb,
    src: &ExportSource,
    source_type: SourceType,
    indexes: &mut ImportIndexes,
    summary: &mut ImportSummary,
) -> Result<String, CoreError> {
    let key = source_dedup_key(&source_type, src.url.as_deref(), src.path.as_deref()).ok_or_else(
        || {
            CoreError::validation(
                "invalid_source_url",
                format!("Source '{}' is missing a valid URL", src.name),
            )
        },
    )?;
    if let Some(existing_id) = indexes.url_dedup.get(&key) {
        summary.sources_deduplicated += 1;
        return Ok(existing_id.clone());
    }
    let created = db.create_source(SourceInput {
        name: src.name.clone(),
        source_type: source_type.clone(),
        url: src.url.clone(),
        path: None,
        podcast_order: PodcastOrder::parse(src.podcast_order.as_deref().unwrap_or("newest_first")),
        podcast_age_filter: PodcastAgeFilter::parse(
            src.podcast_age_filter.as_deref().unwrap_or("all"),
        ),
        parent_source_id: None,
        content_config: None,
    })?;
    summary.sources_created += 1;
    indexes.url_dedup.insert(key, created.id.clone());
    indexes.known_ids.insert(created.id.clone());
    indexes
        .root_type_by_id
        .insert(created.id.clone(), source_type.clone());
    indexes
        .source_type_by_id
        .insert(created.id.clone(), source_type);
    Ok(created.id)
}

fn import_root_sources(
    db: &RadioDb,
    bundle_sources: &[ExportSource],
    indexes: &mut ImportIndexes,
    summary: &mut ImportSummary,
) -> Result<HashMap<String, String>, CoreError> {
    let mut id_map: HashMap<String, String> = HashMap::new();
    for src in bundle_sources {
        let source_type = parse_export_source_type(&src.source_type)?;
        let target_id = if source_type == SourceType::File {
            import_file_source(db, src, indexes, summary)?
        } else {
            import_network_source(db, src, source_type, indexes, summary)?
        };
        if let Some(old_id) = src.id.as_deref() {
            id_map.insert(old_id.to_string(), target_id);
        }
    }
    Ok(id_map)
}

fn import_content_items(
    db: &RadioDb,
    bundle_contents: &[ExportContent],
    indexes: &mut ImportIndexes,
    id_map: &mut HashMap<String, String>,
    summary: &mut ImportSummary,
) -> Result<(), CoreError> {
    for item in bundle_contents {
        let Some(parent_id) = indexes.resolve_ref(&item.parent_source_id, id_map) else {
            summary.sources_skipped_local += 1;
            continue;
        };
        let Some(parent_type) = indexes.root_type_by_id.get(&parent_id).cloned() else {
            summary.sources_skipped_local += 1;
            continue;
        };
        let ckey = (parent_id.clone(), item.name.trim().to_lowercase());
        let target_id = if let Some(existing_id) = indexes.content_dedup.get(&ckey) {
            summary.contents_deduplicated += 1;
            existing_id.clone()
        } else {
            let created = db.create_source(SourceInput {
                name: item.name.clone(),
                source_type: parent_type.clone(),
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
            indexes.content_dedup.insert(ckey, created.id.clone());
            indexes.known_ids.insert(created.id.clone());
            indexes
                .source_type_by_id
                .insert(created.id.clone(), parent_type);
            created.id
        };
        if let Some(old_id) = item.id.as_deref() {
            id_map.insert(old_id.to_string(), target_id);
        }
    }
    Ok(())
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
    let mut indexes = ImportIndexes::from_sources(&existing_sources);
    let mut id_map = import_root_sources(db, &bundle.sources, &mut indexes, &mut summary)?;
    import_content_items(
        db,
        &bundle.contents,
        &mut indexes,
        &mut id_map,
        &mut summary,
    )?;
    import_programs(db, &bundle.programs, &id_map, &indexes, &mut summary)?;
    apply_imported_fade_settings(db, &bundle)?;

    Ok(summary)
}

fn map_export_slots(
    slots: &[ExportSlot],
    id_map: &HashMap<String, String>,
    indexes: &ImportIndexes,
    summary: &mut ImportSummary,
) -> Vec<ProgramSlotInput> {
    let mut out = Vec::new();
    for (idx, slot) in slots.iter().enumerate() {
        let mut mapped_sids = Vec::new();
        let mut mapped_fills = HashMap::new();
        let mut seen = HashSet::new();
        for sid in &slot.source_ids {
            let resolved = id_map
                .get(sid)
                .cloned()
                .or_else(|| indexes.known_ids.contains(sid).then(|| sid.clone()));
            if let Some(target_sid) = resolved {
                if seen.insert(target_sid.clone()) {
                    if let Some(mode) = slot.source_fill_modes.get(sid) {
                        mapped_fills.insert(target_sid.clone(), *mode);
                    }
                    mapped_sids.push(target_sid);
                }
            }
        }
        if mapped_sids.is_empty() {
            summary.slots_skipped += 1;
            continue;
        }
        let is_legacy = slot.soft_end.is_none()
            && slot.source_fill_modes.is_empty()
            && slot.end_on_episode_conclude.is_some();
        let (soft_end, source_fill_modes) = if is_legacy {
            let legacy_end = slot.end_on_episode_conclude.unwrap_or(true);
            let has_podcast = mapped_sids
                .iter()
                .any(|sid| indexes.source_type_by_id.get(sid) == Some(&SourceType::Podcast));
            let fill = if legacy_end {
                PodcastFillMode::EndEarly
            } else {
                PodcastFillMode::PlayAnother
            };
            let fills = mapped_sids.iter().map(|sid| (sid.clone(), fill)).collect();
            (legacy_end && has_podcast, fills)
        } else {
            (slot.soft_end.unwrap_or(true), mapped_fills)
        };
        let weekdays = if slot.weekdays.is_empty() {
            vec![0, 1, 2, 3, 4, 5, 6]
        } else {
            slot.weekdays.clone()
        };
        out.push(ProgramSlotInput {
            id: None,
            name: slot.name.clone(),
            enabled: slot.enabled,
            selection_mode: SelectionMode::parse(slot.selection_mode.as_deref().unwrap_or("queue")),
            start_minute: slot.start_minute,
            end_minute: slot.end_minute,
            repeat_hourly: slot.repeat_hourly,
            repeat_until_minute: if slot.repeat_hourly {
                slot.repeat_until_minute
            } else {
                None
            },
            weekdays,
            soft_end,
            source_fill_modes,
            sort_order: if slot.sort_order >= 0 {
                slot.sort_order
            } else {
                idx as i32
            },
            source_ids: mapped_sids,
        });
    }
    out
}

fn import_programs(
    db: &RadioDb,
    programs: &[ExportProgram],
    id_map: &HashMap<String, String>,
    indexes: &ImportIndexes,
    summary: &mut ImportSummary,
) -> Result<(), CoreError> {
    if !programs.iter().any(|p| !p.name.trim().is_empty()) {
        return Ok(());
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

    for prog in programs {
        let name = prog.name.trim();
        if name.is_empty() {
            continue;
        }
        let source_ids = resolve_program_sources(
            prog,
            id_map,
            &indexes.known_ids,
            &fallback_local,
            &fallback_radio,
        );
        let slots = map_export_slots(&prog.slots, id_map, indexes, summary);
        let crossfade = prog.crossfade_ms.clamp(0, MAX_CROSSFADE_MS);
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
    Ok(())
}

fn select_v1_fade_crossfade_ms(bundle: &ExportBundle) -> Option<i32> {
    if bundle.schema_version != 1 {
        return None;
    }
    let valid: Vec<&ExportProgram> = bundle
        .programs
        .iter()
        .filter(|p| !p.name.trim().is_empty())
        .collect();
    if valid.is_empty() {
        return None;
    }
    let active_key = bundle
        .active_program_name
        .as_deref()
        .map(|n| n.trim().to_lowercase())
        .filter(|n| !n.is_empty());
    let chosen = active_key
        .as_deref()
        .and_then(|key| {
            valid
                .iter()
                .copied()
                .find(|p| p.name.trim().to_lowercase() == key)
        })
        .unwrap_or(valid[0]);
    Some(chosen.crossfade_ms.clamp(0, MAX_CROSSFADE_MS))
}

fn apply_imported_fade_settings(db: &RadioDb, bundle: &ExportBundle) -> Result<(), CoreError> {
    if let Some(ext) = &bundle.settings {
        db.set_fade_settings(FadeSettings {
            crossfade_ms: ext.crossfade_ms.clamp(0, MAX_CROSSFADE_MS),
            same_source_crossfade_ms: ext.same_source_crossfade_ms.clamp(0, MAX_CROSSFADE_MS),
        })?;
        if let Some(auto_del) = ext.auto_delete_played_episodes {
            db.set_auto_delete_played_episodes(auto_del)?;
        }
    } else if let Some(ms) = select_v1_fade_crossfade_ms(bundle) {
        db.set_fade_settings(FadeSettings {
            crossfade_ms: ms,
            same_source_crossfade_ms: ms,
        })?;
    }
    Ok(())
}

fn resolve_mapped_source(
    raw_id: Option<&str>,
    id_map: &HashMap<String, String>,
    known_ids: &HashSet<String>,
    default_id: &str,
) -> String {
    let Some(sid) = raw_id else {
        return default_id.to_string();
    };
    if let Some(mapped) = id_map.get(sid) {
        return mapped.clone();
    }
    if known_ids.contains(sid) {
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
    known_ids: &HashSet<String>,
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
                .or_else(|| known_ids.contains(sid).then(|| sid.clone()));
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
                known_ids,
                fallback_local,
            ),
        );
        push_unique_source(
            &mut out,
            &mut seen,
            resolve_mapped_source(
                prog.fallback_source_id.as_deref(),
                id_map,
                known_ids,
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
pub fn export_sources_json_from_db(db_path: String) -> Result<String, CoreError> {
    let db = RadioDb::open_internal(&db_path)?;
    export_sources_json(&db)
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
    fn export_sanitizes_device_paths_and_preserves_local_contents_and_slots() {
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
                        repeat_until_minute: None,
                        weekdays: vec![0, 1, 2, 3, 4],
                        soft_end: true,
                        source_fill_modes: HashMap::new(),
                        sort_order: 0,
                        source_ids: vec![_local_playlist.id.clone()],
                    },
                    ProgramSlotInput {
                        id: None,
                        name: "Tech Briefing".into(),
                        enabled: true,
                        selection_mode: SelectionMode::Queue,
                        start_minute: 480,
                        end_minute: 510,
                        repeat_hourly: false,
                        repeat_until_minute: None,
                        weekdays: vec![0, 1, 2, 3, 4],
                        soft_end: true,
                        source_fill_modes: HashMap::new(),
                        sort_order: 1,
                        source_ids: vec![custom_pod.id, jazz_news.id],
                    },
                ],
            },
        )
        .unwrap();

        // Export only Workday + referenced sources & contents (device SAF URI sanitized to "")
        let exported = export_config_json(&db_a, Some(prog.id)).unwrap();
        assert!(!exported.contains("content://com.android.externalstorage"));
        assert!(exported.contains("Phone Music"));
        assert!(exported.contains("Phone Jazz"));
        assert!(exported.contains("Local Only Slot"));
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
        // Phone Music + Tech Daily created; Phone Jazz + Jazz News Window created; br3_live + Jazz FM deduplicated
        assert_eq!(summary.sources_created, 2);
        assert!(summary.sources_deduplicated >= 2);
        assert_eq!(summary.contents_created, 2);
        assert_eq!(summary.contents_deduplicated, 0);
        assert_eq!(summary.sources_skipped_local, 0);
        assert_eq!(summary.slots_skipped, 0);
        assert_eq!(summary.programs_created, 1);
        assert_eq!(summary.programs_updated, 0);

        // User picks a device B SAF URI for the imported Phone Music folder, then re-imports:
        let imported_phone = db_b
            .list_root_sources()
            .unwrap()
            .into_iter()
            .find(|s| s.name == "Phone Music")
            .unwrap();
        assert_eq!(imported_phone.path.as_deref(), Some(""));
        db_b.update_source(
            imported_phone.id.clone(),
            SourceInput {
                name: imported_phone.name.clone(),
                source_type: SourceType::File,
                url: None,
                path: Some("content://device_b/tree/Music".into()),
                podcast_order: PodcastOrder::NewestFirst,
                podcast_age_filter: PodcastAgeFilter::All,
                parent_source_id: None,
                content_config: None,
            },
        )
        .unwrap();

        // Re-importing the exact same JSON deduplicates Phone Music + Phone Jazz and keeps Device B SAF URI intact
        let second = import_config_json(&db_b, &exported).unwrap();
        assert_eq!(second.sources_created, 0);
        assert_eq!(second.contents_created, 0);
        assert_eq!(second.contents_deduplicated, 2);
        assert_eq!(second.programs_created, 0);
        assert_eq!(second.programs_updated, 1);
        assert_eq!(
            db_b.get_source(imported_phone.id.clone())
                .unwrap()
                .unwrap()
                .path
                .as_deref(),
            Some("content://device_b/tree/Music")
        );

        let contents_b = db_b.list_contents(None).unwrap();
        assert_eq!(contents_b.len(), 2);
        let imported_jazz_news = contents_b
            .iter()
            .find(|c| c.name == "Jazz News Window")
            .unwrap();
        let imported_phone_jazz = contents_b.iter().find(|c| c.name == "Phone Jazz").unwrap();
        assert_eq!(
            imported_jazz_news.parent_source_id.as_deref(),
            Some(existing_jazz.id.as_str())
        );
        assert_eq!(
            imported_phone_jazz.parent_source_id.as_deref(),
            Some(imported_phone.id.as_str())
        );
        assert_eq!(
            imported_phone_jazz
                .content_config
                .as_ref()
                .unwrap()
                .selected_dirs,
            vec!["Jazz"]
        );

        // Verify Workday retains Phone Music + both slots intact
        let progs_b = db_b.list_programs().unwrap().programs;
        let workday = progs_b.iter().find(|p| p.name == "Workday").unwrap();
        let detail = db_b.get_program(workday.id.clone()).unwrap();
        assert_eq!(detail.default_source_id, imported_phone.id);
        assert_eq!(detail.fallback_source_id, existing_jazz.id);
        assert_eq!(
            detail.source_ids,
            vec![
                imported_phone.id.as_str(),
                existing_jazz.id.as_str(),
                "br3_live"
            ]
        );
        assert_eq!(detail.slots.len(), 2);
        assert_eq!(detail.slots[0].name, "Local Only Slot");
        assert!(detail.slots[0].source_ids.contains(&imported_phone_jazz.id));
        assert_eq!(detail.slots[1].name, "Tech Briefing");
        assert!(detail.slots[1].source_ids.contains(&imported_jazz_news.id));

        // Legacy schema_version=1 JSON with /mnt/usb sanitizes path to "" and imports cleanly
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
        assert_eq!(legacy_sum.sources_skipped_local, 0);
        assert_eq!(legacy_sum.sources_created, 1);
        let usb = db_b
            .list_root_sources()
            .unwrap()
            .into_iter()
            .find(|s| s.name == "USB")
            .unwrap();
        assert_eq!(usb.path.as_deref(), Some(""));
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

    #[test]
    fn v1_import_seeds_fade_settings_from_active_or_first_program_and_clamps() {
        let (path, db) = temp_db("v1_fade_fallback");
        db.set_fade_settings(FadeSettings {
            crossfade_ms: 900,
            same_source_crossfade_ms: 300,
        })
        .unwrap();

        // Case-insensitive Unicode match on active_program_name
        let v1_active_match = r#"{
            "schema_version": 1,
            "active_program_name": "  frühstück  ",
            "sources": [],
            "programs": [
                {"name": "First", "default_source_id": "br3_live", "crossfade_ms": 1200},
                {"name": "Frühstück", "default_source_id": "br3_live", "crossfade_ms": 2750}
            ]
        }"#;
        import_config_json(&db, v1_active_match).unwrap();
        assert_eq!(
            db.get_fade_settings().unwrap(),
            FadeSettings {
                crossfade_ms: 2750,
                same_source_crossfade_ms: 2750,
            }
        );

        // Unmatched or whitespace-only active_program_name falls back to first valid program
        let v1_fallback_first = r#"{
            "schema_version": 1,
            "active_program_name": "   ",
            "sources": [],
            "programs": [
                {"name": "   ", "default_source_id": "br3_live", "crossfade_ms": 4000},
                {"name": "FallbackFirst", "default_source_id": "br3_live", "crossfade_ms": 1400},
                {"name": "Second", "default_source_id": "br3_live", "crossfade_ms": 2200}
            ]
        }"#;
        import_config_json(&db, v1_fallback_first).unwrap();
        assert_eq!(
            db.get_fade_settings().unwrap(),
            FadeSettings {
                crossfade_ms: 1400,
                same_source_crossfade_ms: 1400,
            }
        );

        // Legacy v1 crossfade_ms > 5000 is clamped to 5000 (never rejected)
        let v1_over_max = r#"{
            "schema_version": 1,
            "sources": [],
            "programs": [
                {"name": "LegacyHigh", "default_source_id": "br3_live", "crossfade_ms": 8000}
            ]
        }"#;
        import_config_json(&db, v1_over_max).unwrap();
        let legacy_high = db
            .list_programs()
            .unwrap()
            .programs
            .into_iter()
            .find(|p| p.name == "LegacyHigh")
            .unwrap();
        assert_eq!(legacy_high.crossfade_ms, 5000);
        assert_eq!(
            db.get_fade_settings().unwrap(),
            FadeSettings {
                crossfade_ms: 5000,
                same_source_crossfade_ms: 5000,
            }
        );

        // Explicit 0 preserved (not replaced with 500); negative clamped to 0
        let v1_zero = r#"{
            "schema_version": 1,
            "sources": [],
            "programs": [
                {"name": "ZeroV1", "default_source_id": "br3_live", "crossfade_ms": 0}
            ]
        }"#;
        import_config_json(&db, v1_zero).unwrap();
        assert_eq!(
            db.get_fade_settings().unwrap(),
            FadeSettings {
                crossfade_ms: 0,
                same_source_crossfade_ms: 0,
            }
        );

        let v1_neg = r#"{
            "schema_version": 1,
            "sources": [],
            "programs": [
                {"name": "NegV1", "default_source_id": "br3_live", "crossfade_ms": -200}
            ]
        }"#;
        import_config_json(&db, v1_neg).unwrap();
        let neg_prog = db
            .list_programs()
            .unwrap()
            .programs
            .into_iter()
            .find(|p| p.name == "NegV1")
            .unwrap();
        assert_eq!(neg_prog.crossfade_ms, 0);
        assert_eq!(
            db.get_fade_settings().unwrap(),
            FadeSettings {
                crossfade_ms: 0,
                same_source_crossfade_ms: 0,
            }
        );

        // Explicit settings in v1 take precedence over program crossfade and are clamped
        let v1_with_settings = r#"{
            "schema_version": 1,
            "settings": {"crossfade_ms": 6000, "same_source_crossfade_ms": -5},
            "sources": [],
            "programs": [
                {"name": "WithSettings", "default_source_id": "br3_live", "crossfade_ms": 1000}
            ]
        }"#;
        import_config_json(&db, v1_with_settings).unwrap();
        assert_eq!(
            db.get_fade_settings().unwrap(),
            FadeSettings {
                crossfade_ms: 5000,
                same_source_crossfade_ms: 0,
            }
        );

        // v1 without settings and no valid programs leaves existing fade settings untouched
        let v1_empty = r#"{"schema_version": 1, "sources": [], "programs": []}"#;
        import_config_json(&db, v1_empty).unwrap();
        assert_eq!(
            db.get_fade_settings().unwrap(),
            FadeSettings {
                crossfade_ms: 5000,
                same_source_crossfade_ms: 0,
            }
        );

        let _ = std::fs::remove_file(path);
    }

    #[test]
    fn v2_import_without_settings_leaves_fade_settings_untouched() {
        let (path, db) = temp_db("v2_no_settings");
        db.set_fade_settings(FadeSettings {
            crossfade_ms: 1600,
            same_source_crossfade_ms: 400,
        })
        .unwrap();

        let v2_prog_only = r#"{
            "schema_version": 2,
            "sources": [],
            "programs": [
                {
                    "name": "ScopedImport",
                    "default_source_id": "br3_live",
                    "source_ids": ["br3_live"],
                    "crossfade_ms": 3000,
                    "slots": []
                }
            ]
        }"#;
        let summary = import_config_json(&db, v2_prog_only).unwrap();
        assert_eq!(summary.programs_created, 1);
        let imported_prog = db
            .list_programs()
            .unwrap()
            .programs
            .into_iter()
            .find(|p| p.name == "ScopedImport")
            .unwrap();
        assert_eq!(imported_prog.crossfade_ms, 3000);
        assert_eq!(
            db.get_fade_settings().unwrap(),
            FadeSettings {
                crossfade_ms: 1600,
                same_source_crossfade_ms: 400,
            }
        );
        let _ = std::fs::remove_file(path);
    }

    #[test]
    fn scoped_program_export_includes_only_referenced_portable_items_and_parent_roots() {
        let (path_a, db_a) = temp_db("scoped_a");
        let (path_b, db_b) = temp_db("scoped_b");

        db_a.set_fade_settings(FadeSettings {
            crossfade_ms: 2100,
            same_source_crossfade_ms: 350,
        })
        .unwrap();

        let radio_used = db_a
            .create_source(SourceInput {
                name: "Radio Used".into(),
                source_type: SourceType::Radio,
                url: Some("https://used.example.com/live.mp3".into()),
                path: None,
                podcast_order: PodcastOrder::NewestFirst,
                podcast_age_filter: PodcastAgeFilter::All,
                parent_source_id: None,
                content_config: None,
            })
            .unwrap();
        let _radio_unused = db_a
            .create_source(SourceInput {
                name: "Radio Unused".into(),
                source_type: SourceType::Radio,
                url: Some("https://unused.example.com/live.mp3".into()),
                path: None,
                podcast_order: PodcastOrder::NewestFirst,
                podcast_age_filter: PodcastAgeFilter::All,
                parent_source_id: None,
                content_config: None,
            })
            .unwrap();
        let radio_parent_only = db_a
            .create_source(SourceInput {
                name: "Parent Only Radio".into(),
                source_type: SourceType::Radio,
                url: Some("https://parent-only.example.com/live.mp3".into()),
                path: None,
                podcast_order: PodcastOrder::NewestFirst,
                podcast_age_filter: PodcastAgeFilter::All,
                parent_source_id: None,
                content_config: None,
            })
            .unwrap();
        let content_used = db_a
            .create_source(SourceInput {
                name: "Used Window".into(),
                source_type: SourceType::Radio,
                url: None,
                path: None,
                podcast_order: PodcastOrder::NewestFirst,
                podcast_age_filter: PodcastAgeFilter::All,
                parent_source_id: Some(radio_parent_only.id.clone()),
                content_config: Some(ContentConfig {
                    radio_window: Some(crate::models::RadioTimeWindow {
                        start_minute: 480,
                        end_minute: 495,
                        repeat_hourly: false,
                        repeat_until_minute: None,
                        weekdays: vec![0, 1, 2, 3, 4],
                    }),
                    ..ContentConfig::default()
                }),
            })
            .unwrap();
        let _content_unused = db_a
            .create_source(SourceInput {
                name: "Unused Sibling Window".into(),
                source_type: SourceType::Radio,
                url: None,
                path: None,
                podcast_order: PodcastOrder::NewestFirst,
                podcast_age_filter: PodcastAgeFilter::All,
                parent_source_id: Some(radio_parent_only.id.clone()),
                content_config: Some(ContentConfig {
                    radio_window: Some(crate::models::RadioTimeWindow {
                        start_minute: 600,
                        end_minute: 615,
                        repeat_hourly: false,
                        repeat_until_minute: None,
                        weekdays: vec![0, 1, 2, 3, 4],
                    }),
                    ..ContentConfig::default()
                }),
            })
            .unwrap();
        let pod_disabled_slot = db_a
            .create_source(SourceInput {
                name: "Disabled Slot Pod".into(),
                source_type: SourceType::Podcast,
                url: Some("https://feeds.example.com/disabled.xml".into()),
                path: None,
                podcast_order: PodcastOrder::NewestFirst,
                podcast_age_filter: PodcastAgeFilter::All,
                parent_source_id: None,
                content_config: None,
            })
            .unwrap();
        let file_root = db_a
            .create_source(SourceInput {
                name: "Local Folder".into(),
                source_type: SourceType::File,
                url: None,
                path: Some("/music/local".into()),
                podcast_order: PodcastOrder::NewestFirst,
                podcast_age_filter: PodcastAgeFilter::All,
                parent_source_id: None,
                content_config: None,
            })
            .unwrap();
        let file_content = db_a
            .create_source(SourceInput {
                name: "Local Playlist".into(),
                source_type: SourceType::File,
                url: None,
                path: None,
                podcast_order: PodcastOrder::NewestFirst,
                podcast_age_filter: PodcastAgeFilter::All,
                parent_source_id: Some(file_root.id.clone()),
                content_config: Some(ContentConfig {
                    selected_dirs: vec!["Ambient".into()],
                    ..ContentConfig::default()
                }),
            })
            .unwrap();

        let prog_a = db_a
            .create_program(ProgramCreateInput {
                name: "ProgA".into(),
                source_ids: vec![file_root.id.clone(), radio_used.id.clone()],
                crossfade_ms: 900,
            })
            .unwrap();
        db_a.update_program(
            prog_a.id.clone(),
            ProgramUpdateInput {
                name: "ProgA".into(),
                source_ids: vec![file_root.id.clone(), radio_used.id.clone()],
                crossfade_ms: 900,
                slots: vec![
                    ProgramSlotInput {
                        id: None,
                        name: "Enabled Content Slot".into(),
                        enabled: true,
                        selection_mode: SelectionMode::Queue,
                        start_minute: 480,
                        end_minute: 495,
                        repeat_hourly: false,
                        repeat_until_minute: None,
                        weekdays: vec![0, 1, 2, 3, 4],
                        soft_end: true,
                        source_fill_modes: HashMap::new(),
                        sort_order: 0,
                        source_ids: vec![content_used.id.clone(), file_content.id.clone()],
                    },
                    ProgramSlotInput {
                        id: None,
                        name: "Disabled Pod Slot".into(),
                        enabled: false,
                        selection_mode: SelectionMode::Queue,
                        start_minute: 540,
                        end_minute: 570,
                        repeat_hourly: false,
                        repeat_until_minute: None,
                        weekdays: vec![0, 1, 2, 3, 4],
                        soft_end: true,
                        source_fill_modes: HashMap::new(),
                        sort_order: 1,
                        source_ids: vec![pod_disabled_slot.id.clone()],
                    },
                ],
            },
        )
        .unwrap();
        let _prog_b = db_a
            .create_program(ProgramCreateInput {
                name: "ProgB".into(),
                source_ids: vec!["br3_live".into()],
                crossfade_ms: 500,
            })
            .unwrap();
        db_a.set_active_program_id(prog_a.id.clone()).unwrap();

        // Missing program ID returns NotFound
        let missing_err = export_config_json(&db_a, Some("nonexistent".into())).unwrap_err();
        assert!(matches!(
            missing_err,
            CoreError::NotFound { ref code, .. } if code == "program_not_found"
        ));

        // Scoped export of ProgA (even while active) omits settings, active_program_name, unreferenced catalog items
        let exported = export_config_json(&db_a, Some(prog_a.id)).unwrap();
        let val: serde_json::Value = serde_json::from_str(&exported).unwrap();
        assert_eq!(val["schema_version"], 2);
        assert!(val["exported_at"].is_string());
        assert!(val.get("settings").is_none());
        assert!(val.get("active_program_name").is_none());

        let prog_names: Vec<&str> = val["programs"]
            .as_array()
            .unwrap()
            .iter()
            .map(|p| p["name"].as_str().unwrap())
            .collect();
        assert_eq!(prog_names, vec!["ProgA"]);

        let source_ids: Vec<&str> = val["sources"]
            .as_array()
            .unwrap()
            .iter()
            .map(|s| s["id"].as_str().unwrap())
            .collect();
        assert_eq!(
            source_ids,
            vec![
                radio_used.id.as_str(),
                radio_parent_only.id.as_str(),
                pod_disabled_slot.id.as_str(),
                file_root.id.as_str(),
            ]
        );

        let content_ids: Vec<&str> = val["contents"]
            .as_array()
            .unwrap()
            .iter()
            .map(|c| c["id"].as_str().unwrap())
            .collect();
        assert_eq!(
            content_ids,
            vec![content_used.id.as_str(), file_content.id.as_str()]
        );

        // Importing scoped export into db_b preserves db_b fade settings, active program, and existing programs
        db_b.set_fade_settings(FadeSettings {
            crossfade_ms: 1300,
            same_source_crossfade_ms: 200,
        })
        .unwrap();
        let _keep = db_b
            .create_program(ProgramCreateInput {
                name: "KeepMe".into(),
                source_ids: vec!["nas_default".into(), "br3_live".into()],
                crossfade_ms: 600,
            })
            .unwrap();

        let summary = import_config_json(&db_b, &exported).unwrap();
        assert_eq!(summary.sources_created, 4);
        assert_eq!(summary.contents_created, 2);
        assert_eq!(summary.programs_created, 1);
        assert_eq!(
            db_b.get_fade_settings().unwrap(),
            FadeSettings {
                crossfade_ms: 1300,
                same_source_crossfade_ms: 200,
            }
        );
        assert_eq!(db_b.get_active_program_id().unwrap(), "standardprogramm");

        let progs_b = db_b.list_programs().unwrap().programs;
        assert!(progs_b.iter().any(|p| p.name == "KeepMe"));
        assert!(progs_b.iter().any(|p| p.name == "Standardprogramm"));
        let imported_a = progs_b.iter().find(|p| p.name == "ProgA").unwrap();
        let detail_a = db_b.get_program(imported_a.id.clone()).unwrap();
        assert_eq!(detail_a.slots.len(), 2);
        assert!(detail_a.slots[0].enabled);
        assert!(!detail_a.slots[1].enabled);
        let imported_contents = db_b.list_contents(None).unwrap();
        assert_eq!(imported_contents.len(), 2);
        let used_win = imported_contents
            .iter()
            .find(|c| c.name == "Used Window")
            .unwrap();
        let file_win = imported_contents
            .iter()
            .find(|c| c.name == "Local Playlist")
            .unwrap();
        assert!(detail_a.slots[0].source_ids.contains(&used_win.id));
        assert!(detail_a.slots[0].source_ids.contains(&file_win.id));
        let parent_b = db_b
            .get_source(used_win.parent_source_id.clone().unwrap())
            .unwrap()
            .unwrap();
        assert_eq!(parent_b.name, "Parent Only Radio");

        // Program referencing only File sources exports sanitized file root & imports cleanly
        let local_only = db_a
            .create_program(ProgramCreateInput {
                name: "LocalOnly".into(),
                source_ids: vec![file_root.id],
                crossfade_ms: 500,
            })
            .unwrap();
        let local_json = export_config_json(&db_a, Some(local_only.id)).unwrap();
        let local_val: serde_json::Value = serde_json::from_str(&local_json).unwrap();
        assert_eq!(local_val["sources"].as_array().unwrap().len(), 1);
        assert_eq!(local_val["sources"][0]["path"], "");
        assert!(local_val["contents"].as_array().unwrap().is_empty());
        let local_sum = import_config_json(&db_b, &local_json).unwrap();
        assert_eq!(local_sum.sources_deduplicated, 1);
        assert_eq!(local_sum.programs_created, 1);

        let _ = std::fs::remove_file(path_a);
        let _ = std::fs::remove_file(path_b);
    }

    #[test]
    fn export_sources_json_exports_sanitized_roots_and_imports_cleanly() {
        let (path_a, db_a) = temp_db("sources_only_a");
        let (path_b, db_b) = temp_db("sources_only_b");

        db_a.set_fade_settings(FadeSettings {
            crossfade_ms: 2200,
            same_source_crossfade_ms: 450,
        })
        .unwrap();
        let custom_radio = db_a
            .create_source(SourceInput {
                name: "Smooth Radio".into(),
                source_type: SourceType::Radio,
                url: Some("https://smooth.example.com/stream.mp3".into()),
                path: None,
                podcast_order: PodcastOrder::NewestFirst,
                podcast_age_filter: PodcastAgeFilter::All,
                parent_source_id: None,
                content_config: None,
            })
            .unwrap();
        let _custom_pod = db_a
            .create_source(SourceInput {
                name: "Science Weekly".into(),
                source_type: SourceType::Podcast,
                url: Some("https://feeds.example.com/science.xml".into()),
                path: None,
                podcast_order: PodcastOrder::OldestFirst,
                podcast_age_filter: PodcastAgeFilter::ThisMonth,
                parent_source_id: None,
                content_config: None,
            })
            .unwrap();
        let _portable_content = db_a
            .create_source(SourceInput {
                name: "Smooth News".into(),
                source_type: SourceType::Radio,
                url: None,
                path: None,
                podcast_order: PodcastOrder::NewestFirst,
                podcast_age_filter: PodcastAgeFilter::All,
                parent_source_id: Some(custom_radio.id),
                content_config: Some(ContentConfig {
                    radio_window: Some(crate::models::RadioTimeWindow {
                        start_minute: 420,
                        end_minute: 430,
                        repeat_hourly: false,
                        repeat_until_minute: None,
                        weekdays: vec![0, 1, 2, 3, 4],
                    }),
                    ..ContentConfig::default()
                }),
            })
            .unwrap();
        let _local_file = db_a
            .create_source(SourceInput {
                name: "USB Drive".into(),
                source_type: SourceType::File,
                url: None,
                path: Some("/mnt/usb".into()),
                podcast_order: PodcastOrder::NewestFirst,
                podcast_age_filter: PodcastAgeFilter::All,
                parent_source_id: None,
                content_config: None,
            })
            .unwrap();
        let _custom_prog = db_a
            .create_program(ProgramCreateInput {
                name: "UnexportedProg".into(),
                source_ids: vec!["nas_default".into(), "br3_live".into()],
                crossfade_ms: 800,
            })
            .unwrap();

        let json_direct = export_sources_json(&db_a).unwrap();
        let json_from_db =
            export_sources_json_from_db(path_a.to_string_lossy().to_string()).unwrap();

        for raw in [&json_direct, &json_from_db] {
            let val: serde_json::Value = serde_json::from_str(raw).unwrap();
            assert_eq!(val["schema_version"], 2);
            assert!(val["exported_at"].is_string());
            assert!(val.get("settings").is_none());
            assert!(val.get("active_program_name").is_none());
            assert!(val["contents"].as_array().unwrap().is_empty());
            assert!(val["programs"].as_array().unwrap().is_empty());

            let sources = val["sources"].as_array().unwrap();
            // 6 seeded roots (incl. nas_default) + Smooth Radio + Science Weekly + USB Drive = 9
            assert_eq!(sources.len(), 9);
            assert!(sources.iter().any(|s| s["id"] == "nas_default"));
            assert!(sources.iter().any(|s| s["name"] == "Smooth Radio"));
            assert!(sources.iter().any(|s| s["name"] == "Science Weekly"));
            let usb = sources.iter().find(|s| s["name"] == "USB Drive").unwrap();
            assert_eq!(usb["type"], "file");
            assert_eq!(usb["path"], "");
            assert!(!sources.iter().any(|s| s["name"] == "Smooth News"));
            assert!(!raw.contains("/mnt/usb"));
        }

        // Import into db_b leaves existing fade settings, active program, and programs untouched
        db_b.set_fade_settings(FadeSettings {
            crossfade_ms: 1100,
            same_source_crossfade_ms: 250,
        })
        .unwrap();
        let first = import_config_json(&db_b, &json_direct).unwrap();
        assert_eq!(first.sources_created, 3);
        assert_eq!(first.sources_deduplicated, 6);
        assert_eq!(first.contents_created, 0);
        assert_eq!(first.programs_created, 0);
        assert_eq!(first.programs_updated, 0);
        assert_eq!(
            db_b.get_fade_settings().unwrap(),
            FadeSettings {
                crossfade_ms: 1100,
                same_source_crossfade_ms: 250,
            }
        );
        assert_eq!(db_b.get_active_program_id().unwrap(), "standardprogramm");
        assert_eq!(db_b.list_programs().unwrap().programs.len(), 1);

        // Re-importing deduplicates all 9 root sources cleanly
        let second = import_config_json(&db_b, &json_direct).unwrap();
        assert_eq!(second.sources_created, 0);
        assert_eq!(second.sources_deduplicated, 9);

        // Sources-only / empty-programs bundle imports cleanly even when DB has 0 sources & 0 programs
        let (path_empty, db_empty) = temp_db("sources_only_empty");
        let conn = crate::db_queries::open_connection(&path_empty).unwrap();
        conn.execute("DELETE FROM programs", []).unwrap();
        conn.execute("DELETE FROM sources", []).unwrap();
        drop(conn);
        let empty_sum = import_config_json(
            &db_empty,
            r#"{"schema_version":2,"sources":[],"programs":[]}"#,
        )
        .unwrap();
        assert_eq!(empty_sum.sources_created, 0);
        assert_eq!(empty_sum.programs_created, 0);
        let seeded_from_sources = import_config_json(&db_empty, &json_direct).unwrap();
        assert_eq!(seeded_from_sources.sources_created, 9);
        assert_eq!(seeded_from_sources.programs_created, 0);

        let _ = std::fs::remove_file(path_a);
        let _ = std::fs::remove_file(path_b);
        let _ = std::fs::remove_file(path_empty);
    }

    #[test]
    fn four_slots_with_shared_music_contents_and_distinct_folders_round_trip() {
        let (path_a, db_a) = temp_db("four_slots_a");
        let (path_b, db_b) = temp_db("four_slots_b");

        // Rename built-in nas_default and give it a SAF URI on device A + recipient SAF URI on device B
        db_a.update_source(
            "nas_default".into(),
            SourceInput {
                name: "Device A Music".into(),
                source_type: SourceType::File,
                url: None,
                path: Some("content://dev-a/tree/root".into()),
                podcast_order: PodcastOrder::NewestFirst,
                podcast_age_filter: PodcastAgeFilter::All,
                parent_source_id: None,
                content_config: None,
            },
        )
        .unwrap();
        db_b.update_source(
            "nas_default".into(),
            SourceInput {
                name: "Device B Music".into(),
                source_type: SourceType::File,
                url: None,
                path: Some("content://dev-b/tree/root".into()),
                podcast_order: PodcastOrder::NewestFirst,
                podcast_age_filter: PodcastAgeFilter::All,
                parent_source_id: None,
                content_config: None,
            },
        )
        .unwrap();

        // Two distinct custom Android folders (both sanitize to "") plus a HAOS relative path
        let adult_folder = db_a
            .create_source(SourceInput {
                name: "Adult Music".into(),
                source_type: SourceType::File,
                url: None,
                path: Some("content://dev-a/tree/adult".into()),
                podcast_order: PodcastOrder::NewestFirst,
                podcast_age_filter: PodcastAgeFilter::All,
                parent_source_id: None,
                content_config: None,
            })
            .unwrap();
        let kids_folder = db_a
            .create_source(SourceInput {
                name: "Kids Music".into(),
                source_type: SourceType::File,
                url: None,
                path: Some("content://dev-a/tree/kids".into()),
                podcast_order: PodcastOrder::NewestFirst,
                podcast_age_filter: PodcastAgeFilter::All,
                parent_source_id: None,
                content_config: None,
            })
            .unwrap();
        let haos_rel = db_a
            .create_source(SourceInput {
                name: "NAS Jazz".into(),
                source_type: SourceType::File,
                url: None,
                path: Some("Music/Jazz".into()),
                podcast_order: PodcastOrder::NewestFirst,
                podcast_age_filter: PodcastAgeFilter::All,
                parent_source_id: None,
                content_config: None,
            })
            .unwrap();

        let adult_content = db_a
            .create_source(SourceInput {
                name: "Morning Mix".into(),
                source_type: SourceType::File,
                url: None,
                path: None,
                podcast_order: PodcastOrder::NewestFirst,
                podcast_age_filter: PodcastAgeFilter::All,
                parent_source_id: Some(adult_folder.id.clone()),
                content_config: Some(ContentConfig {
                    selected_dirs: vec!["Ambient".into()],
                    selected_files: vec!["Ambient/dawn.mp3".into()],
                    excluded_files: vec!["Ambient/loud.mp3".into()],
                    ..ContentConfig::default()
                }),
            })
            .unwrap();
        let news_content = db_a
            .create_source(SourceInput {
                name: "630 Heute".into(),
                source_type: SourceType::Podcast,
                url: None,
                path: None,
                podcast_order: PodcastOrder::NewestFirst,
                podcast_age_filter: PodcastAgeFilter::Today,
                parent_source_id: Some("ard_0630".into()),
                content_config: Some(ContentConfig {
                    precache_episodes: true,
                    ..ContentConfig::default()
                }),
            })
            .unwrap();

        let prog = db_a.get_active_program().unwrap();
        db_a.update_program(
            prog.id.clone(),
            ProgramUpdateInput {
                name: prog.name.clone(),
                source_ids: vec!["br3_live".into(), "nas_default".into()],
                crossfade_ms: 500,
                slots: vec![
                    ProgramSlotInput {
                        id: None,
                        name: "Early Ambient".into(),
                        enabled: true,
                        selection_mode: SelectionMode::Queue,
                        start_minute: 360,
                        end_minute: 420,
                        repeat_hourly: false,
                        repeat_until_minute: None,
                        weekdays: vec![0, 1, 2, 3, 4],
                        soft_end: true,
                        source_fill_modes: HashMap::new(),
                        sort_order: 0,
                        source_ids: vec![adult_content.id.clone()],
                    },
                    ProgramSlotInput {
                        id: None,
                        name: "Evening Ambient".into(),
                        enabled: true,
                        selection_mode: SelectionMode::Queue,
                        start_minute: 1080,
                        end_minute: 1140,
                        repeat_hourly: false,
                        repeat_until_minute: None,
                        weekdays: vec![0, 1, 2, 3, 4],
                        soft_end: true,
                        source_fill_modes: HashMap::new(),
                        sort_order: 1,
                        source_ids: vec![adult_content.id.clone(), haos_rel.id.clone()],
                    },
                    ProgramSlotInput {
                        id: None,
                        name: "630 news".into(),
                        enabled: true,
                        selection_mode: SelectionMode::Queue,
                        start_minute: 480,
                        end_minute: 495,
                        repeat_hourly: true,
                        repeat_until_minute: Some(1080),
                        weekdays: vec![0, 1, 2, 3, 4, 5, 6],
                        soft_end: true,
                        source_fill_modes: HashMap::new(),
                        sort_order: 2,
                        source_ids: vec![news_content.id.clone()],
                    },
                    ProgramSlotInput {
                        id: None,
                        name: "Kids Bedtime".into(),
                        enabled: true,
                        selection_mode: SelectionMode::Random,
                        start_minute: 1140,
                        end_minute: 1200,
                        repeat_hourly: false,
                        repeat_until_minute: None,
                        weekdays: vec![0, 1, 2, 3, 4, 5, 6],
                        soft_end: true,
                        source_fill_modes: HashMap::new(),
                        sort_order: 3,
                        source_ids: vec![kids_folder.id.clone()],
                    },
                ],
            },
        )
        .unwrap();

        let exported = export_config_json(&db_a, Some(prog.id.clone())).unwrap();
        assert!(!exported.contains("content://"));
        assert!(exported.contains("\"Music/Jazz\""));

        // Pre-create a differently named relative-path NAS folder on device B to verify path dedup
        let existing_haos = db_b
            .create_source(SourceInput {
                name: "Living Room Jazz".into(),
                source_type: SourceType::File,
                url: None,
                path: Some("Music/Jazz".into()),
                podcast_order: PodcastOrder::NewestFirst,
                podcast_age_filter: PodcastAgeFilter::All,
                parent_source_id: None,
                content_config: None,
            })
            .unwrap();

        let summary = import_config_json(&db_b, &exported).unwrap();
        // Adult Music & Kids Music created separately; nas_default, NAS Jazz (by path), br3_live, ard_0630 deduplicated
        assert_eq!(summary.sources_created, 2);
        assert_eq!(summary.sources_deduplicated, 4);
        assert_eq!(summary.contents_created, 2);
        assert_eq!(summary.slots_skipped, 0);
        assert_eq!(summary.programs_updated, 1);

        // Device B's nas_default SAF URI is preserved intact
        assert_eq!(
            db_b.get_source("nas_default".into())
                .unwrap()
                .unwrap()
                .path
                .as_deref(),
            Some("content://dev-b/tree/root")
        );

        let roots_b = db_b.list_root_sources().unwrap();
        let adult_b = roots_b.iter().find(|s| s.name == "Adult Music").unwrap();
        let kids_b = roots_b.iter().find(|s| s.name == "Kids Music").unwrap();
        assert_ne!(adult_b.id, kids_b.id);

        let detail_b = db_b.get_program(prog.id).unwrap();
        assert_eq!(detail_b.slots.len(), 4);
        let slot_names: Vec<&str> = detail_b.slots.iter().map(|s| s.name.as_str()).collect();
        assert_eq!(
            slot_names,
            vec![
                "Early Ambient",
                "Evening Ambient",
                "630 news",
                "Kids Bedtime",
            ]
        );
        let evening = &detail_b.slots[1];
        assert!(evening.source_ids.contains(&existing_haos.id));
        let imported_morning = db_b
            .list_contents(None)
            .unwrap()
            .into_iter()
            .find(|c| c.name == "Morning Mix")
            .unwrap();
        assert_eq!(
            detail_b.slots[0].source_ids,
            vec![imported_morning.id.clone()]
        );
        assert_eq!(
            imported_morning
                .content_config
                .as_ref()
                .unwrap()
                .selected_files,
            vec!["Ambient/dawn.mp3"]
        );
        assert_eq!(
            imported_morning
                .content_config
                .as_ref()
                .unwrap()
                .excluded_files,
            vec!["Ambient/loud.mp3"]
        );

        assert_eq!(sanitize_portable_file_path(Some("C:\\Music")), "");
        assert_eq!(sanitize_portable_file_path(Some("../secret")), "");
        assert_eq!(
            sanitize_portable_file_path(Some("Music\\Rock/")),
            "Music/Rock"
        );

        let _ = std::fs::remove_file(path_a);
        let _ = std::fs::remove_file(path_b);
    }

    #[test]
    fn export_import_round_trip_slot_repeat_until() {
        let (path_a, db_a) = temp_db("slot_until_a");
        let (path_b, db_b) = temp_db("slot_until_b");

        let prog = db_a
            .create_program(ProgramCreateInput {
                name: "HourlyUntil".into(),
                source_ids: vec!["br3_live".into()],
                crossfade_ms: 500,
            })
            .unwrap();
        db_a.update_program(
            prog.id.clone(),
            ProgramUpdateInput {
                name: "HourlyUntil".into(),
                source_ids: vec!["br3_live".into()],
                crossfade_ms: 500,
                slots: vec![ProgramSlotInput {
                    id: None,
                    name: "Hourly Bounded".into(),
                    enabled: true,
                    selection_mode: SelectionMode::Queue,
                    start_minute: 8 * 60,
                    end_minute: 8 * 60 + 10,
                    repeat_hourly: true,
                    repeat_until_minute: Some(19 * 60),
                    weekdays: vec![0, 1, 2, 3, 4],
                    soft_end: true,
                    source_fill_modes: HashMap::new(),
                    sort_order: 0,
                    source_ids: vec!["br24_live".into()],
                }],
            },
        )
        .unwrap();

        let json_out = export_config_json(&db_a, Some(prog.id)).unwrap();
        import_config_json(&db_b, &json_out).unwrap();
        let imported = db_b
            .list_programs()
            .unwrap()
            .programs
            .into_iter()
            .find(|p| p.name == "HourlyUntil")
            .unwrap();
        let detail = db_b.get_program(imported.id).unwrap();
        assert_eq!(detail.slots.len(), 1);
        assert!(detail.slots[0].repeat_hourly);
        assert_eq!(detail.slots[0].repeat_until_minute, Some(19 * 60));

        let _ = std::fs::remove_file(path_a);
        let _ = std::fs::remove_file(path_b);
    }

    #[test]
    fn round_trips_soft_end_and_migrates_legacy_export_json() {
        let (path_a, db_a) = temp_db("fill_exp_a");
        let (path_b, db_b) = temp_db("fill_exp_b");

        let prog = db_a
            .create_program(ProgramCreateInput {
                name: "FillModes".into(),
                source_ids: vec!["br3_live".into()],
                crossfade_ms: 500,
            })
            .unwrap();
        db_a.update_program(
            prog.id.clone(),
            ProgramUpdateInput {
                name: "FillModes".into(),
                source_ids: vec!["br3_live".into()],
                crossfade_ms: 500,
                slots: vec![ProgramSlotInput {
                    id: None,
                    name: "Chained".into(),
                    enabled: true,
                    selection_mode: SelectionMode::Queue,
                    start_minute: 8 * 60,
                    end_minute: 8 * 60 + 15,
                    repeat_hourly: false,
                    repeat_until_minute: None,
                    weekdays: vec![0, 1, 2, 3, 4],
                    soft_end: true,
                    source_fill_modes: HashMap::from([(
                        "ard_0630".into(),
                        PodcastFillMode::PlayAnother,
                    )]),
                    sort_order: 0,
                    source_ids: vec!["ard_0630".into(), "nas_default".into()],
                }],
            },
        )
        .unwrap();

        let json_out = export_config_json(&db_a, Some(prog.id)).unwrap();
        assert!(json_out.contains("\"soft_end\": true"));
        assert!(json_out.contains("\"play_another\""));
        assert!(!json_out.contains("end_on_episode_conclude"));
        import_config_json(&db_b, &json_out).unwrap();
        let imported = db_b
            .list_programs()
            .unwrap()
            .programs
            .into_iter()
            .find(|p| p.name == "FillModes")
            .unwrap();
        let detail = db_b.get_program(imported.id).unwrap();
        assert!(detail.slots[0].soft_end);
        assert_eq!(
            detail.slots[0].fill_mode_for("ard_0630"),
            PodcastFillMode::PlayAnother
        );

        let legacy_json = r#"{
            "schema_version": 2,
            "sources": [],
            "contents": [],
            "programs": [{
                "name": "LegacyProg",
                "source_ids": ["br3_live"],
                "slots": [
                    {
                        "name": "PodEnd",
                        "start_minute": 480,
                        "end_minute": 495,
                        "weekdays": [0, 1],
                        "end_on_episode_conclude": true,
                        "source_ids": ["ard_0630"]
                    },
                    {
                        "name": "MusicOnly",
                        "start_minute": 500,
                        "end_minute": 515,
                        "weekdays": [0, 1],
                        "end_on_episode_conclude": true,
                        "source_ids": ["nas_default"]
                    },
                    {
                        "name": "PodLoop",
                        "start_minute": 520,
                        "end_minute": 535,
                        "weekdays": [0, 1],
                        "end_on_episode_conclude": false,
                        "source_ids": ["ard_0630"]
                    }
                ]
            }]
        }"#;
        import_config_json(&db_b, legacy_json).unwrap();
        let leg = db_b
            .list_programs()
            .unwrap()
            .programs
            .into_iter()
            .find(|p| p.name == "LegacyProg")
            .unwrap();
        let leg_detail = db_b.get_program(leg.id).unwrap();
        let by_name: HashMap<String, _> = leg_detail
            .slots
            .into_iter()
            .map(|s| (s.name.clone(), s))
            .collect();
        assert!(by_name["PodEnd"].soft_end);
        assert_eq!(
            by_name["PodEnd"].fill_mode_for("ard_0630"),
            PodcastFillMode::EndEarly
        );
        assert!(!by_name["MusicOnly"].soft_end);
        assert!(!by_name["PodLoop"].soft_end);
        assert_eq!(
            by_name["PodLoop"].fill_mode_for("ard_0630"),
            PodcastFillMode::PlayAnother
        );

        let _ = std::fs::remove_file(path_a);
        let _ = std::fs::remove_file(path_b);
    }
}
