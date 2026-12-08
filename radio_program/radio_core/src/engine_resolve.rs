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

fn resolve_cascade(
    db: &RadioDb,
    picker: &TrackQueueManager,
    program_id: &str,
    candidates: Vec<(String, bool)>,
    failed: &HashSet<String>,
    slot_match: Option<SlotMatch>,
    now_dt: DateTime<FixedOffset>,
    env: &ResolveEnv<'_>,
) -> NextPlayDecision {
    let mut note: Option<String> = None;
    let mut err_code: Option<String> = None;
    let mut err_detail: Option<String> = None;
    let mut skipped_any = false;

    for (sid, on_fb) in candidates {
        if failed.contains(&sid) {
            skipped_any = true;
            continue;
        }
        let out = resolve_standalone_source(
            db,
            picker,
            program_id,
            &sid,
            on_fb,
            slot_match.clone(),
            now_dt,
            env,
        );
        if out.item.is_some() {
            return NextPlayDecision {
                item: out.item,
                completed_slot_key: None,
                status_note_code: note.or(out.status_note_code),
                error_code: err_code.or(out.error_code),
                error_detail: err_detail.or(out.error_detail),
            };
        }
        if note.is_none() {
            note = out.status_note_code;
        }
        if err_code.is_none() {
            err_code = out.error_code;
            err_detail = out.error_detail;
        } else if err_detail.is_none() {
            err_detail = out.error_detail;
        }
    }

    let final_err = if err_code.is_none() && note.is_none() && skipped_any {
        Some("all_sources_failed".into())
    } else {
        err_code
    };
    NextPlayDecision {
        item: None,
        completed_slot_key: None,
        status_note_code: note,
        error_code: final_err,
        error_detail: err_detail,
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
    let candidates: Vec<(String, bool)> = program
        .effective_source_ids()
        .into_iter()
        .enumerate()
        .map(|(idx, sid)| (sid, idx > 0))
        .collect();
    resolve_cascade(
        db,
        picker,
        &program.id,
        candidates,
        failed,
        None,
        now_dt,
        env,
    )
}

pub fn resolve_slot_fallback(
    db: &RadioDb,
    picker: &TrackQueueManager,
    program: &ProgramDetail,
    failed: &HashSet<String>,
    slot_match: &SlotMatch,
    now_dt: DateTime<FixedOffset>,
    env: &ResolveEnv<'_>,
) -> NextPlayDecision {
    let candidates: Vec<(String, bool)> = program
        .fallback_source_ids()
        .into_iter()
        .map(|sid| (sid, true))
        .collect();
    resolve_cascade(
        db,
        picker,
        &program.id,
        candidates,
        failed,
        Some(slot_match.clone()),
        now_dt,
        env,
    )
}
