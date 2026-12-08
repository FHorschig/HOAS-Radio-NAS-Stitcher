use std::collections::{HashMap, HashSet};
use std::path::Path;

use chrono::{DateTime, FixedOffset};

use crate::db::RadioDb;
use crate::models::{
    EpisodeInfo, NextPlayDecision, PlaybackItem, ProgramDetail, SlotCandidate, SlotMatch, Source,
    SourceType,
};
use crate::scheduler::filter_episodes_at;
use crate::selector::TrackQueueManager;

pub struct ResolveEnv<'a> {
    pub sources: &'a HashMap<String, Source>,
    pub files_by_source: &'a HashMap<String, Vec<String>>,
    pub episodes_by_source: &'a HashMap<String, Vec<EpisodeInfo>>,
    pub durations: &'a HashMap<String, f64>,
    pub source_errors: &'a HashMap<String, String>,
}

fn file_stem(file_path: &str) -> String {
    Path::new(file_path)
        .file_stem()
        .and_then(|s| s.to_str())
        .unwrap_or(file_path)
        .to_string()
}

pub fn build_item_for_candidate(
    db: &RadioDb,
    picker: &TrackQueueManager,
    program_id: &str,
    cand: &SlotCandidate,
    slot_match: Option<SlotMatch>,
    on_fallback: bool,
    env: &ResolveEnv<'_>,
) -> Result<PlaybackItem, (&'static str, String)> {
    match cand.source.source_type {
        SourceType::File => {
            let files = env
                .files_by_source
                .get(&cand.source.id)
                .cloned()
                .unwrap_or_default();
            let Some(chosen) = picker.pick_next(program_id.into(), cand.source.id.clone(), files)
            else {
                return Err(("nas_empty", cand.source.name.clone()));
            };
            let duration_sec = env.durations.get(&chosen).copied();
            Ok(PlaybackItem {
                source: cand.source.clone(),
                media_target: chosen.clone(),
                is_http: false,
                title: file_stem(&chosen),
                file_path: Some(chosen),
                episode: None,
                slot_match,
                on_fallback,
                duration_sec,
                resume_position_sec: 0.0,
            })
        }
        SourceType::Podcast => {
            let Some(ep) = cand.episode.clone() else {
                return Err(("no_eligible_episodes", cand.source.name.clone()));
            };
            let mut resume = db
                .get_podcast_progress(program_id.into(), cand.source.id.clone(), ep.guid.clone())
                .ok()
                .flatten()
                .unwrap_or(0.0);
            if let Some(d) = ep.duration_sec {
                if d > 5.0 && resume >= d - 5.0 {
                    resume = 0.0;
                }
            }
            Ok(PlaybackItem {
                source: cand.source.clone(),
                media_target: ep.url.clone(),
                is_http: true,
                title: format!("{} - {}", cand.source.name, ep.title),
                file_path: None,
                duration_sec: ep.duration_sec,
                episode: Some(ep),
                slot_match,
                on_fallback,
                resume_position_sec: resume,
            })
        }
        SourceType::Radio => {
            let url = cand.source.url.as_deref().unwrap_or("").trim().to_string();
            if url.is_empty() {
                return Err(("source_no_url", cand.source.name.clone()));
            }
            Ok(PlaybackItem {
                source: cand.source.clone(),
                media_target: url,
                is_http: true,
                title: cand.source.name.clone(),
                file_path: None,
                episode: None,
                slot_match,
                on_fallback,
                duration_sec: None,
                resume_position_sec: 0.0,
            })
        }
    }
}

pub fn resolve_standalone_source(
    db: &RadioDb,
    picker: &TrackQueueManager,
    program_id: &str,
    source_id: &str,
    on_fallback: bool,
    slot_match: Option<SlotMatch>,
    now_dt: DateTime<FixedOffset>,
    env: &ResolveEnv<'_>,
) -> NextPlayDecision {
    let Some(source) = env.sources.get(source_id) else {
        return NextPlayDecision {
            item: None,
            completed_slot_key: None,
            status_note_code: None,
            error_code: Some("source_not_found".into()),
            error_detail: Some(source_id.into()),
        };
    };
    if let Some(err_detail) = env.source_errors.get(source_id) {
        return NextPlayDecision {
            item: None,
            completed_slot_key: None,
            status_note_code: None,
            error_code: Some("rss_fetch_failed".into()),
            error_detail: Some(err_detail.clone()),
        };
    }
    let cand = match source.source_type {
        SourceType::Podcast => {
            let played: HashSet<String> = db
                .get_played_guids(program_id.into(), source.id.clone())
                .unwrap_or_default()
                .into_iter()
                .collect();
            let raw_eps = env
                .episodes_by_source
                .get(&source.id)
                .map(Vec::as_slice)
                .unwrap_or(&[]);
            let eligible = filter_episodes_at(
                raw_eps,
                &source.podcast_age_filter,
                &source.podcast_order,
                &played,
                now_dt,
            );
            let Some(top) = eligible.into_iter().next() else {
                return NextPlayDecision {
                    item: None,
                    completed_slot_key: None,
                    status_note_code: Some("no_eligible_episodes".into()),
                    error_code: None,
                    error_detail: None,
                };
            };
            SlotCandidate {
                source: source.clone(),
                playable: true,
                episode: Some(top),
            }
        }
        _ => SlotCandidate {
            source: source.clone(),
            playable: true,
            episode: None,
        },
    };
    match build_item_for_candidate(db, picker, program_id, &cand, slot_match, on_fallback, env) {
        Ok(item) => NextPlayDecision {
            item: Some(item),
            completed_slot_key: None,
            status_note_code: None,
            error_code: None,
            error_detail: None,
        },
        Err((code, detail)) => NextPlayDecision {
            item: None,
            completed_slot_key: None,
            status_note_code: None,
            error_code: Some(code.into()),
            error_detail: Some(detail),
        },
    }
}

pub fn resolve_default_or_fallback(
    db: &RadioDb,
    picker: &TrackQueueManager,
    program: &ProgramDetail,
    failed: &HashSet<String>,
    now_dt: DateTime<FixedOffset>,
    env: &ResolveEnv<'_>,
) -> NextPlayDecision {
    if !failed.contains(&program.default_source_id) {
        let def_out = resolve_standalone_source(
            db,
            picker,
            &program.id,
            &program.default_source_id,
            false,
            None,
            now_dt,
            env,
        );
        if def_out.item.is_some() {
            return def_out;
        }
        let fb_out = resolve_standalone_source(
            db,
            picker,
            &program.id,
            &program.fallback_source_id,
            true,
            None,
            now_dt,
            env,
        );
        return NextPlayDecision {
            item: fb_out.item,
            completed_slot_key: None,
            status_note_code: def_out.status_note_code.or(fb_out.status_note_code),
            error_code: def_out.error_code.or(fb_out.error_code),
            error_detail: def_out.error_detail.or(fb_out.error_detail),
        };
    }
    resolve_standalone_source(
        db,
        picker,
        &program.id,
        &program.fallback_source_id,
        true,
        None,
        now_dt,
        env,
    )
}
