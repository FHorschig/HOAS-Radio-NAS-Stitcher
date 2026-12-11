# Backlog

Findings from the 2026-12-09 code review of commits `0086fbc`, `0ddd714`, and `b9ffa6b` on `main`, plus UI/UX navigation and export/import backlog items. All 21 items resolved on 2026-12-09.

## High

- [x] **H1 — Android: Playback can stop silently after an aborted EOF pre-trigger**
  - **Files:** `android/app/src/main/java/com/fhorschig/radioprogram/playback/PlaybackEngine.kt` (L316-321, L478-484, L678-691, L1095-1106, L1184-1188)
  - **Problem:** The tick loop sets `preTriggeredItem = cur` and begins preparing the standby deck. If preparation is aborted via pause / `AUDIOFOCUS_LOSS_TRANSIENT` (`pausePlaybackInternal` bumps `transitionToken`, causing `prepareAndSwapOverlapping` to return early) or `handleIncomingPrepareFailure` exhausts fallbacks while the old deck is still playing (`staleEnded == false`), `preTriggeredItem` is never cleared. The old deck's `STATE_ENDED` is ignored, the tick loop won't re-trigger, and playback goes silent while the UI stays `PLAYING` until the next schedule change.
  - **Fix:** Clear `preTriggeredItem = null` on every abort/failure path in `prepareAndSwapOverlapping` and `handleIncomingPrepareFailure` (or only ignore `STATE_ENDED` when a transition is actively in flight with a matching pre-trigger token). Add a unit test that pauses during the pre-trigger window.

- [x] **H2 — HAOS: Gaps at EOF transitions remain (podcasts and `fade=0`), and naive lead extension cuts track tails**
  - **Files:** `radio_program/app/engine_actions.py` (L62-70, L88-98), `radio_program/app/engine_mixer.py` (L106-119)
  - **Problem:** Early-switch lead is `fade_ms + 100 ms` (`same_source_crossfade_ms` for files, `0` for podcasts/radio). For podcasts or `same_source=0`, the new worker only gets ~100 ms to spawn `ffmpeg` and buffer 100 ms of PCM; HTTP/SMB sources typically need 300 ms–2+ s, so the old worker drains into silence. Simply lengthening lead causes `_activate_crossfade` with `total_frames == 0` (or shorter than remaining tail) to retire the old worker immediately and drop its buffered tail.
  - **Fix:** Separate preroll from fade (`lead = fade + fixed preroll ~1–2 s`), keep playing the EOF outgoing worker at full gain until `buffered_bytes <= fade_bytes` before blending, and for `fade == 0` play the old worker until drained then hard-cut to the buffered incoming worker. Add a test for EOF with `fade=0` and a slow incoming worker verifying zero silent ticks and zero lost tail bytes.

## Medium

- [x] **M1 — HAOS: Fades above ~3 s are silently shortened at song ends**
  - **Files:** `radio_program/app/engine_proc.py` (L13, `FILE_MAX_BUFFER_BYTES = CHUNK_BYTES * 30`), `radio_program/app/engine_mixer.py` (L113-115)
  - **Problem:** A file worker holds at most ~3 s of PCM, and `_activate_crossfade` caps `total_frames` to buffered bytes, so settings of 3000–5000 ms cap around <=3 s on HAOS while Android honors 5000 ms.
  - **Fix:** Raise the file buffer to at least `MAX_CROSSFADE_MS + preroll` (~60–70 chunks, ~1.2 MB) or pre-spawn using duration/position like Android.

- [x] **M2 — HAOS: DB error mid-transition leaks spawned `ffmpeg` worker and kills `_ctrl_loop`**
  - **Files:** `radio_program/app/engine_controller.py` (L203-216), `radio_program/app/engine.py` (L165-171)
  - **Problem:** `_start_plan` spawns the worker before awaiting `db.fade_settings`. If SQLite raises (e.g. busy >5 s), the worker is leaked and the unhandled exception kills `_ctrl_loop` until a new listener triggers `ensure_bg_task`.
  - **Fix:** Read/cache fade settings before `spawn_worker` (or wrap in `try/except` and stop the worker on error), and catch `sqlite3.Error` per tick in `_ctrl_loop`.

- [x] **M3 — HAOS: SQLite queries on the hot path (~20–30 connection opens/sec)**
  - **Files:** `radio_program/app/db.py` (L203-213), `radio_program/app/db_queries.py` (L54-81), `radio_program/app/engine_controller.py` (L94), `radio_program/app/engine_actions.py` (L88-98), `radio_program/app/routes/stream.py` (L39-45)
  - **Problem:** Every 100 ms `step()` calls `get_active_program` (2 connections + 1 query/slot) and `_schedule_due` calls `list_sources` (~20–30 SQLite opens/sec). Additionally `is_eof_ready` queries fade settings during the last <=3 s of a file, and `PUT /api/settings` doesn't notify the engine.
  - **Fix:** Cache active program, sources, and fade settings in memory; invalidate on `on_program_changed`, source/content CRUD, `PUT /api/settings`, and config import.

- [x] **M4 — Upgrade regression: Existing users lose their per-program `crossfade_ms`**
  - **Files:** `radio_program/app/db_programs.py` (L33-37), `radio_program/radio_core/src/db.rs` (L50-61, L377-433), `radio_program/radio_core/src/config_io.rs` (L539), `radio_program/app/static/editor_view.js`
  - **Problem:** Engines no longer read `programs.crossfade_ms` and the editor hides it, but no migration seeds `settings.crossfade_ms` / `same_source_crossfade_ms` from the active program. Existing installs silently revert to 500 ms, and importing v1 JSON (without `settings`) ignores per-program values.
  - **Fix:** Add a one-time bootstrap in both Python and Rust that seeds missing fade setting keys from the active program's `crossfade_ms` (clamped to `0..5000`), and mirror this on v1 config import when `settings` is absent. Mark `ProgramCreate`/`ProgramUpdate.crossfade_ms` deprecated.

- [x] **M5 — HAOS: New network sources start blending after only 100 ms of buffer**
  - **Files:** `radio_program/app/engine_proc.py` (L99-102), `radio_program/app/engine_mixer.py` (L99)
  - **Problem:** `ready_for_tick()` defaults to `CHUNK_BYTES` (100 ms), so HTTP/HLS jitter immediately after a switch falls back to silence padding (`pad_or_trim`).
  - **Fix:** Require ~0.5–1 s of initial buffer (`min_bytes`) for HTTP/network workers before starting the blend.

## Low

- [x] **L1 — Android: Redundant 1 s polling of `fadeSettings`**
  - **Files:** `android/app/src/main/java/com/fhorschig/radioprogram/playback/PlaybackEngine.kt` (L403, L698-702)
  - **Problem:** `fadeSettings` is re-read every 1 s alongside `getActiveProgram`, even though `onFadeSettingsChanged` and `syncActiveProgramMeta` already cover updates.
  - **Fix:** Remove the per-tick read or fetch lazily only when needed.

- [x] **L2 — HAOS: Unresolvable next track on early EOF cuts remaining tail**
  - **Files:** `radio_program/app/engine_controller.py` (L192-197)
  - **Problem:** If `plan` is `None` after an early EOF trigger (e.g. empty folder), `_enter_silent_error` -> `teardown` -> `mixer.clear()` drops the remaining buffered tail.
  - **Fix:** Acceptable edge case, or let the outgoing worker drain before entering error state.

- [x] **L3 — Rust: `set_fade_settings` writes two `INSERT`s outside a transaction**
  - **Files:** `radio_program/radio_core/src/db.rs` (L110-120)
  - **Fix:** Wrap both `INSERT`s in a SQLite transaction.

- [x] **L4 — HAOS: Rapid back-to-back transitions hard-retire outgoing worker mid-fade**
  - **Files:** `radio_program/app/engine_mixer.py` (L71-72)
  - **Problem:** `begin_crossfade` immediately discards an in-flight outgoing worker, which can produce an audible click.
  - **Fix:** Ramp down the superseded outgoing worker over ~50 ms instead of hard-cutting.

- [x] **L5 — HAOS tests: Custom `EngineConfig` timing workaround in fade policy test**
  - **Files:** `radio_program/tests/test_engine.py` (L478-555)
  - **Problem:** `test_fade_settings_global_same_source_and_podcast_zero` uses `tick_sec=0.25, watchdog_sec=2.0` because `_Clock.get_mono` mixes real time with an offset; `_wait_playing` silently times out after ~0.3 s (risking `409` on `skip_song`), and the test takes ~0.4 s against `--timeout=1`.
  - **Fix:** Inject a frozen monotonic clock stepped manually, assert inside `_wait_playing`, and pass `EngineOptions` by keyword.

- [x] **L6 — Test coverage gaps**
  - **Files:** `radio_program/tests/test_engine.py`, Android playback tests
  - **Gaps:** `is_eof_ready` / `eof_ready_for_switch` and tail preservation; fade-policy `old=None->0` and `file->file` across different source IDs (`global_ms`); actual mixer PCM output at `fade=0` (not just spy ms argument); Android pause/failure during EOF pre-trigger (H1).

- [x] **L7 — UI Navigation: Move Settings from top bar to bottom tab switcher**
  - **Files:** `android/app/src/main/java/com/fhorschig/radioprogram/ui/RadioApp.kt` (L303-312, L347-379); review web navigation consistency in `radio_program/app/static/header.js` (L182-199)
  - **Change:** Remove the Settings gear icon from the top app bar and add Settings as a tab in the bottom tab switcher (`NavigationBar`).

- [x] **L8 — UI Navigation: Remove Editor from the bottom tab switcher**
  - **Files:** `android/app/src/main/java/com/fhorschig/radioprogram/ui/RadioApp.kt` (L354-366)
  - **Change:** Remove the Editor item from the bottom tab switcher since entering the editor from a program card / "New Program" in the Programs view suffices. (Combined with L7, the bottom tab bar has 4 tabs: Programs, Content, Sources, Settings.)

- [x] **L9 — Import/Export JSON UI & scoped exports (programs-only and source-list-only)**
  - **Files:** `android/app/src/main/java/com/fhorschig/radioprogram/ui/ProgramsScreen.kt` (L83-124), `android/app/src/main/java/com/fhorschig/radioprogram/ui/SourcesScreen.kt`, `radio_program/app/static/programs_view.js` (L55-79), `radio_program/radio_core/src/config_io.rs`, `radio_program/app/routes/config_io.py`
  - **Change:**
    1. Turn the "Import JSON" button into an icon-only button positioned next to the "New Program" button.
    2. Remove the global "Export JSON" button from the Programs section (per-program export suffices).
    3. Support exporting programs only (per-program export) and separately exporting the source list only (from the Sources view).

## Nit

- [x] **N1 — Split `Database.fade_settings(payload=None)` getter/setter**
  - **Files:** `radio_program/app/db.py` (L99-111)
  - **Note:** Split into `get_fade_settings` and `set_fade_settings` (reorganize or extract methods as needed to stay within pylint `R0904` 20-public-method limit).

- [x] **N2 — Verify and remove dead `PcmMixer.start_crossfade` wrapper**
  - **Files:** `radio_program/app/engine_mixer.py` (L76-82)
  - **Change:** Grep for references across app and tests; delete if unused.

- [x] **N3 — File-size headroom near the 250-line project limit**
  - **Files:** `radio_program/app/engine.py` (248 lines), `radio_program/app/engine_controller.py` (249 lines), `radio_program/app/static/app.js` (250 lines)

- [x] **N4 — Web Settings UI input clamping feedback and load-failure state**
  - **Files:** `radio_program/app/static/settings_view.js` (L104-108)
  - **Change:** Write the clamped value back to `num.value` on blur (e.g. typing `7000` stores `5000` while input still displays `7000`), and render an error message instead of leaving the "starting" placeholder if initial load fails.

- [x] **N5 — Validation range mismatch between deprecated per-program and global crossfade**
  - **Files:** `radio_program/radio_core/src/db.rs`, `radio_program/radio_core/src/config_io.rs`, `radio_program/app/models_api.py`
  - **Note:** Per-program `crossfade_ms` allows `0..10000` while global/same-source fade settings allow `0..5000`.

---

# Review 2026-12-10 — changes since Android v1.3.0 (`481c358..6d4d90a`)

Fresh review of mobile web bottom nav (`76bb7a5`), static `Cache-Control` (`8598e32`), weighted shuffle with global decaying hotness (`fc20ad2`, HAOS 0.3.0 / Android 1.4.0), and podcast pre-caching / selective clear / auto-delete (`6d4d90a`, Android 1.5.0). All 17 items resolved on 2026-12-10.

## High

- [x] **R2-H1 — Web: Clearing the podcast cache throws `ReferenceError: formatMb`**
  - **Files:** `radio_program/app/static/settings_view.js` (L1-5, L110), `radio_program/app/static/clear_cache_modal.js`
  - **Problem:** `formatMb(res.freed_bytes)` is called but never imported (only exported from `clear_cache_modal.js`). Deletion succeeds, then `notify` throws inside `runAction`, so users see an error toast every time.
  - **Fix:** Import `formatMb` (or move it to a shared util). Add a test asserting the import.

- [x] **R2-H2 — Weighted shuffle is O(n²)–O(n³) and HAOS calls it synchronously on the asyncio loop**
  - **Files:** `radio_program/radio_core/src/weights.rs` (L257-279 `best_rotate`/`rotation_conflicts`; L306-348 `pick_spaced_valid_pos`/`min_distance_to_same`; L387-408 `repair_no_adjacent`; L449-488 `insert_boosted_copies`), `radio_program/app/vote_bridge.py` (L104 `on_vote_applied`, ~L110-118 `pick_next`), `radio_program/app/engine.py`
  - **Problem:** Cycle build/rotation and boosted-copy insertion are quadratic (repair can reach cubic). Python invokes `picker.apply_vote` / `pick_next` directly (no `asyncio.to_thread`) while holding the Rust mutex. With 5–20k NAS tracks on a Pi, a single 👍 or cycle rebuild can block the loop beyond the 100 ms pump tick → audio gaps.
  - **Fix:** (a) O(n) rotation (only wrap pair and `last` boundary change); (b) per-item position index for O(1)/O(log n) distance lookups; (c) run picker calls via `asyncio.to_thread`/db executor; (d) perf test (e.g. 10k files: cycle build + one like under a fixed budget).

## Medium

- [x] **R2-M1 — Web clear-cache modal: "Select all" breaks after any deselect; modal can duplicate**
  - **Files:** `radio_program/app/static/clear_cache_modal.js` (L16-18, L40-46), `radio_program/app/static/app.js` (L105-121)
  - **Problem:** `const selected = modal.selected` is captured, then "Select all" assigns a new `Set`, so `redraw`/`submitClear` keep using the stale set (nothing checked, delete disabled). The renderer also never calls `clearEl(root)`, so any `render.all()` while open (e.g. language change in `refreshStatus`) appends a second modal box.
  - **Fix:** Mutate in place (`selected.clear(); episodes.forEach(e => selected.add(episodeKey(e)))`); clear the modal root before rendering.

- [x] **R2-M2 — Android `ClearPodcastCacheActivity` can delete episodes the user deselected; no error handling**
  - **Files:** `android/app/src/main/java/com/fhorschig/radioprogram/ui/ClearPodcastCacheActivity.kt` (L129-142, L137, L190-197)
  - **Problem:** Selection lives in `remember` and `LaunchedEffect` re-preselects all, so after rotation every row is checked again and one tap deletes kept episodes. `onDeleteSelected` / `loadEpisodes` lack try/catch: a `CoreException` crashes the activity or leaves `deleting = true` forever.
  - **Fix:** `rememberSaveable` with `"sid\u0000guid"` string list; wrap calls in `runCatching` and show a snackbar on failure.

- [x] **R2-M3 — Python `song_votes` global migration is not atomic**
  - **Files:** `radio_program/app/db_votes.py` (~L130-146), `radio_program/app/db.py` (L46)
  - **Problem:** Legacy sqlite3 transaction mode autocommits DDL (`CREATE TABLE song_votes_new`, `DROP`, `RENAME`). A crash mid-migration makes every later startup fail with "table song_votes_new already exists". Violates `design.md` (L282); the Rust `migrate_song_votes_global` is transactional.
  - **Fix:** Explicit `BEGIN IMMEDIATE`, `DROP TABLE IF EXISTS song_votes_new` first; test with a pre-existing `song_votes_new`.

- [x] **R2-M4 — Pre-cache scheduling, size limits, and blocking precache endpoint**
  - **Files:** `radio_program/app/main.py` (L180-188), `radio_program/app/podcast_cache.py` (`_download_missing` ~L132-145), `radio_program/app/routes/podcast_cache.py` (L76-89), Android `PlaybackEngine.warmPodcastCaches` / `PodcastEpisodeCache.kt`
  - **Problem:** (a) Sync only on startup and content save, so a daily news window never fetches the next day's episode until restart/edit. (b) No count/byte cap: filter-mode content with age `all` can download a whole feed (GBs). (c) `POST /api/contents/{id}/precache` awaits all downloads under the global lock; can hang for minutes behind a background sync and hit Ingress timeouts.
  - **Fix:** Periodic sync (30–60 min or on RSS refresh); max-episodes/max-bytes cap; return `202` and schedule the work (optionally expose progress).

- [x] **R2-M5 — Auto-delete of played episodes is best-effort and never catches up**
  - **Files:** `android/app/src/main/java/com/fhorschig/radioprogram/playback/PlaybackEngine.kt` (~L293-330 `pendingAutoDeleteKey`), `radio_program/app/engine_history.py` (`_maybe_auto_delete_cache`)
  - **Problem:** Android keeps a single in-memory pending key (lost on process death/service kill); HAOS deletes only in `on_track_end` finalize. Enabling the toggle doesn't purge already-played cached episodes, and since played episodes aren't re-selected, those files persist forever.
  - **Fix:** Sweep on startup and when the toggle is enabled: delete cache entries where `is_played` is true (already exposed by the core list query).

## Low

- [x] **R2-L1 — HAOS: `.part` leaks on cancellation, silent background-sync failures, sync file writes on loop**
  - **Files:** `radio_program/app/podcast_cache.py` (~L60-72 `_download_audio_file`, `_stream_to_tmp`, ~L192-197 `_run_bg_sync`)
  - **Problem:** Only `(httpx.HTTPError, OSError)` handled, so `CancelledError` at shutdown leaves `*.part` files; other exceptions (e.g. `sqlite3.Error`) kill the bg task silently; `handle.write` runs synchronously on the event loop (SD-card stalls).
  - **Fix:** `try/finally` cleanup of temp file; log broader exception classes in `_run_bg_sync`; offload writes via `asyncio.to_thread`.

- [x] **R2-L2 — Played-GUID filtering differs between platforms**
  - **Files:** `android/app/src/main/java/com/fhorschig/radioprogram/playback/PodcastEpisodeCache.kt` (L59-64), `radio_program/app/db_podcast_cache.py` (`list_played_guids`)
  - **Problem:** Android uses the active program's played GUIDs only; HAOS uses all programs. Android re-downloads episodes already played in another program.
  - **Fix:** Add a shared core query (all programs) and use it on both platforms.

- [x] **R2-L3 — Web: Float `current_hotness` compared with `!==` triggers constant refreshes**
  - **Files:** `radio_program/app/static/app_state.js` (~L36 `statusChanged`)
  - **Problem:** Continuous decay makes every poll "changed" while a liked song plays, firing `refreshUpcomingQuiet` (`/api/upcoming`) every 2–3 s with the Upcoming modal open.
  - **Fix:** Round to 2 decimals (or compare vote count / scale bucket) before comparing.

- [x] **R2-L4 — Clearing a like leaves boosted copies in the live queue**
  - **Files:** `radio_program/radio_core/src/weights.rs` (L510-521)
  - **Problem:** Vote updates only insert copies; resetting to 0 keeps the current cycle over-weighted until rebuilt.
  - **Fix:** Remove surplus copies of the track from the remaining queue when its weight drops.

- [x] **R2-L5 — Android `warmPodcastCaches` swallows errors; no network constraints**
  - **Files:** `android/app/src/main/java/com/fhorschig/radioprogram/playback/PlaybackEngine.kt` (`warmPodcastCaches`)
  - **Problem:** `runCatching {}` without logging (AGENTS.md: log errors); background downloads ignore metered/Wi-Fi state.
  - **Fix:** Log failures via `Log.w`; optionally gate downloads on unmetered network (setting or WorkManager constraint).

- [x] **R2-L6 — Like-icon scale differs from spec**
  - **Files:** `radio_program/app/static/header.js` (~L118), Android `VoteVisuals`, `design.md` (L488)
  - **Problem:** Implementations use scale `1` when not voted-up; spec says `1.08 + 0.10·hot`.
  - **Fix:** Align spec or both implementations.

## Nit

- [x] **R2-N1 — Stale test name/docstring:** `radio_program/tests/test_db.py` (L183-184) still says votes isolate per program; votes are global now.
- [x] **R2-N2 — Large Android files keep growing:** `PlaybackEngine.kt` (1677 lines, +117) and `RadioApp.kt` (+102) violate AGENTS.md §3; extract podcast-cache wiring into a dedicated class.
- [x] **R2-N3 — Python fallback picker ignores votes:** `radio_program/app/selector.py` `_py` `set_votes`/`apply_vote` are no-ops without Rust; document or implement.
- [x] **R2-N4 — Test gaps:** no tests for R2-H1/R2-M1 (static tests only grep tokens), migration crash recovery (R2-M3), cancel/`.part` cleanup (R2-L1), or large-library shuffle performance (R2-H2).

---

# Review 2026-12-11 — changes since `481c358` (`481c358..fd6fc66`)

Fresh independent review across all 16 commits after `481c358` (163 files): mobile Web UI, cache headers, weighted shuffling with decaying hotness, podcast pre-caching & selective clear, sorted slots / hourly `repeat_until` / 24:00 pickers, Cast startup & outside-tap dismiss, `stream_url`, UX icon/tree polish, and Queue Now manual queue. (0 Critical, 3 High, 5 Medium, 3 Low, 3 Nit.) All 14 items resolved on 2026-12-11.

## High

- [x] **R3-H1 — Multi-root `MEDIA_DIR` breaks manual track queueing (`_ensure_source_scope` rejects root/alias folders)**
  - **Files:** `radio_program/app/manual_queue.py` (L122-132), `radio_program/app/media_roots.py` (L110-120)
  - **Problem:** `_validate_media_file` calls `_ensure_source_scope`, which invokes `resolver.resolve_file_path(source.path or "")` (`MediaRoots.validate_file_path`). When `MEDIA_DIR` uses multiple/aliased roots (`is_multi == True`), both `""` (default `nas_default` source) and `"alias"` (a whole named root where `_split_alias` gives `sub == ""`) raise `SourceResolveError("invalid_path")`, which turns into HTTP 400 `validation_error` on `POST /api/stream/upcoming/manual`.
  - **Fix:** Check directory scope via `resolver.media_roots.validate_dir_path(source.path or "")` and relative prefix matching against the already-resolved file path `fp`: allow any valid media file when `src_rel == ""`, otherwise require `fp == src_rel` or `fp.startswith(f"{src_rel}/")`.

- [x] **R3-H2 — Android `tickOnce()` opens SQLite connections every 250 ms during live Radio playback and pre-trigger windows**
  - **Files:** `android/app/src/main/java/com/fhorschig/radioprogram/playback/PlaybackEngine.kt` (L717-759), `radio_program/radio_core/src/engine_core.rs` (L724-742), `radio_program/radio_core/src/db.rs` (L384-400)
  - **Problem:** `tickOnce()` runs every 250 ms. While `SourceType.RADIO` is playing it unconditionally calls `core.hasManualQueue()`, and during the `crossfadeMs + 500 ms` tail when `crossfadeMs > sameSourceCrossfadeMs` it calls `core.listManualQueue()`. Both Rust methods invoke `self.db.get_active_program()`, which opens two SQLite connections and runs 6+ queries per call (~8 connection opens and ~24+ queries/s continuously during radio playback).
  - **Fix:** Add pure in-memory `has_manual_queue_for(program_id)` / `peek_manual_head_for(program_id)` in `RadioCore` using cached `activeProgram?.id` in `PlaybackEngine` (avoiding `db.get_active_program()`), or maintain an in-memory manual-queue snapshot updated on enqueue/remove/resolve/schedule ticks.

- [x] **R3-H3 — Web UI "Quick add to schedule" (`quickAddContentSlot`) aborts silently from `#content`**
  - **Files:** `radio_program/app/static/content_actions.js` (L53-68), `radio_program/app/static/app.js` (L189-200)
  - **Problem:** `quickAddContentSlot` runs `await navigateTo("#program/...")` and immediately checks `if (!state.editorProgram) return;`. When navigating from `#content` to `#program/...`, `navigateTo` assigns `window.location.hash` without awaiting `applyHashRoute` (which asynchronously fires on `hashchange` and awaits `api.getProgram(id)`), so `state.editorProgram` is still `null` when `navigateTo` returns.
  - **Fix:** Have `navigateTo(targetHash)` await `applyHashRoute(targetHash)` directly (updating `window.location.hash` while suppressing duplicate `hashchange` handling via `state.currentHash`), so `await navigateTo(...)` guarantees `state.editorProgram` is populated.

## Medium

- [x] **R3-M1 — Podcast cache deletions (`delete_selected` / `deleteSelected`) do not acquire the download lock (`_bg.lock` / `syncMutex`)**
  - **Files:** `radio_program/app/podcast_cache.py` (L128-139, L202-212), `android/app/src/main/java/com/fhorschig/radioprogram/media/PodcastEpisodeCache.kt` (L77-164)
  - **Problem:** Both HAOS and Android guard `sync_content` / `syncContent` with `_bg.lock` / `syncMutex`, but `delete_selected` / `sweep_played` and `deleteSelected` / `deleteIfAutoEnabled` / `sweepPlayedIfEnabled` run unguarded. Concurrent clear/auto-delete during an active download can interleave file replacement, deletion, and DB upsert, leaving orphaned disk files or DB rows pointing to missing files.
  - **Fix:** Acquire `self._bg.lock` around `delete_selected` in HAOS and make `deleteSelected` / `deleteIfAutoEnabled` / `sweepPlayedIfEnabled` `suspend` functions guarded by `syncMutex.withLock` on Android.

- [x] **R3-M2 — Deleting a root podcast source cascades DB cache rows without deleting cached files on disk**
  - **Files:** `radio_program/app/db_schema.py` (L117-128), `radio_program/radio_core/src/db_schema.rs` (L114-125), `radio_program/app/routes/sources.py` (L56-60), `android/app/src/main/java/com/fhorschig/radioprogram/ui/RadioApp.kt` (L601-609)
  - **Problem:** `podcast_episode_cache.source_id` uses `ON DELETE CASCADE`, so deleting a root podcast source drops its DB rows while leaving the audio files in `podcast_cache/`. Those files disappear from the Clear Cache UI and from 1 GB quota calculations (`_current_total_bytes` / `usedBytes`), leaking disk space permanently.
  - **Fix:** Collect and delete cached files for `source_id` before deleting the source (and optionally prune unreferenced files in `podcast_cache/` during periodic sweeps).

- [x] **R3-M3 — Concurrent `POST /api/votes` calls can apply a stale vote to `TrackQueueManager` while advancing `votes_gen`**
  - **Files:** `radio_program/app/routes/stream.py` (L72-86), `radio_program/app/engine.py` (L226-231), `radio_program/app/vote_bridge.py` (L93-109), `radio_program/app/db_history.py` (L186-196)
  - **Problem:** `upsert_vote` persists to SQLite and increments `votes_gen` under `db._lock`, releases it, and then awaits `engine.apply_vote(state)` under `_tasks.lock`. Out-of-order task acquisition (`state2` at `gen=2` before `state1` at `gen=1`) overwrites the live picker with `state1` while `on_vote_applied` sets `_synced_gen = db.history.votes_gen` (`2`), preventing `sync_if_stale` from ever recovering.
  - **Fix:** Serialize DB vote persistence and `apply_vote` under a shared lock, or return `(state, gen)` from `HistoryStore.upsert_vote` and trigger `sync_if_stale` in `on_vote_applied` if `db.history.votes_gen != gen`.

- [x] **R3-M4 — HAOS `enqueue_manual_upcoming` reads `active_program` before an HTTP RSS fetch without re-checking under lock**
  - **Files:** `radio_program/app/manual_catalog.py` (L155-179), `radio_program/app/manual_queue.py` (L176-189)
  - **Problem:** `enqueue_manual_upcoming` reads `program = await ctx.db.run(ctx.db.get_active_program)` outside `ctx.lock`, awaits `create_manual_entry` (which may perform an HTTP RSS fetch), and passes that stale `program` into `_append_and_preempt` under `ctx.lock`. Switching programs mid-fetch queues into the old program and preempts live radio back to it.
  - **Fix:** Re-fetch `program = await ctx.db.run(ctx.db.get_active_program)` after `create_manual_entry` inside `_append_and_preempt` under `ctx.lock`.

- [x] **R3-M5 — Android `QueueNowSheet` counter and button state lag behind `enqueueManualItem` until `refreshUpcoming()` finishes**
  - **Files:** `android/app/src/main/java/com/fhorschig/radioprogram/playback/PlaybackEngine.kt` (L1625-1651), `android/app/src/main/java/com/fhorschig/radioprogram/ui/QueueNowSheet.kt` (L93, L222-243)
  - **Problem:** `enqueueManualItem` returns before its launched `refreshUpcoming()` coroutine finishes scanning SAF files and RSS caches, while `QueueNowSheet` clears `busy = false` immediately. `manualCount` stays stale (`0/5` or `4/5` with `+` still enabled) until `refreshUpcoming()` completes.
  - **Fix:** Patch `_upcoming.value`'s `manualQueueCount` (or expose a synchronous `manualQueueCount` flow) directly from `core.listManualQueue().size` in `enqueueManualItem` / `removeManualItem` before launching `refreshUpcoming()`.

## Low

- [x] **R3-L1 — HAOS `delete_program` leaks `manual_queue` and `skipped_slots` entries in `EngineRuntime`**
  - **Files:** `radio_program/app/routes/programs.py` (L49-55) vs `radio_program/radio_core/src/engine_core.rs` (L166-179)
  - **Problem:** Unlike `RadioCore::delete_program` in Rust, HAOS `delete_program` never prunes `program_id` from `EngineRuntime.manual_queue` or `skipped_slots`.
  - **Fix:** Add `forget_program(program_id)` on `StreamEngine` / `EngineRuntime` and invoke it from `routes/programs.py:delete_program`.

- [x] **R3-L2 — Web UI silently clamps `repeat_until_minute == 1440` (`24:00`) to `1439` (`23:59`)**
  - **Files:** `radio_program/app/static/slot_time.js` (L4-10), `radio_program/app/static/slot_modal.js` (L53-54), `radio_program/app/static/content_summary.js` (L133-151)
  - **Problem:** Backend models and Android permit `repeat_until_minute == 1440`, whereas Web UI clamps `repeat_until_minute` to `1439` and omits a `24:00` toggle for `repeatUntil`, silently rewriting `1440 -> 1439` when editing an Android-created slot/window.
  - **Fix:** Support `24:00` for `repeatUntil` via `buildEndTimeControl` / `formatHHMM` when `== 1440` (or normalize `1440 -> 1439` consistently).

- [x] **R3-L3 — Flaky zero-delay async polling and remaining test gaps**
  - **Files:** `radio_program/tests/test_podcast_cache.py` (L238-247, L510-517), `radio_program/tests/test_manual_queue.py`, `radio_program/tests/test_frontend_header.py`, `android/app/src/test/java/com/fhorschig/radioprogram/PodcastCacheTest.kt`
  - **Problem:** (a) `_poll_precache_done` and `_wait_bg_status` loop 50 times with `await asyncio.sleep(0)` against real `asyncio.to_thread` work, risking intermittent `AssertionError` under host load. (b) No behavioral tests cover Android `PlaybackEngine` manual queue preemption / crossfade lead / `isManual` failure isolation / `PodcastEpisodeCache` playback cleanup, HAOS `skip_song` on manual podcast episodes or with a manual item queued behind a normal song, deleting a root podcast source, concurrent cache delete vs download, or runtime JS behavior (`quickAddContentSlot`).
  - **Fix:** Use a wall-clock timeout / short `asyncio.sleep(0.005)` (or `asyncio.Event`) in test poll helpers and add unit tests for the uncovered paths.

## Nit

- [x] **R3-N1 — `precache` route allows root podcast IDs:** `_require_podcast_content` in `radio_program/app/routes/podcast_cache.py` (L25-32) checks `source.type == "podcast"` without requiring `source.parent_source_id is not None`.
- [x] **R3-N2 — Web import toast omits content counts:** `radio_program/app/static/programs_view.js` (L37-47) passes `cc`/`cd` to `t("import_summary", ...)`, while `i18n_de.js` (L160-162) and `i18n_en.js` (L158-160) omit content counts (unlike `RadioApp.kt` L278).
- [x] **R3-N3 — Zero line headroom in `podcast_cache.py`:** `radio_program/app/podcast_cache.py` (L1-250) sits at 250/250 lines (`test_code_limits.py` limit), so any fix there will require helper extraction.

---

# Performance & Build Optimization — 2026-12-11

Build, test, binary size, and runtime optimization backlog (`P1`–`P12`) following the 2026-12-11 performance audit.

## Wave 1 — Release Optimizations & Biggest Build Wins

- [x] **P1 — Rust `[profile.release]` tuning & post-bindgen stripping (`libradio_core.so`):**
  - **Files:** `radio_program/radio_core/Cargo.toml`, `radio_program/scripts/build_core.py`, `android/scripts/build_rust_android.sh`, `radio_program/Dockerfile`
  - **Change:** Added `[profile.release]` with `lto = "thin"` and `codegen-units = 1` (preserving `panic = "unwind"` for UniFFI `catch_unwind` and keeping `.symtab` in `target/` for `uniffi-bindgen --library`), and stripped copied `.so` outputs post-bindgen (`strip --strip-unneeded` / `llvm-strip --strip-unneeded`). Verified stripped sizes: Python `5,669,184 B` (`5.41 MB`, down from `6.5M`), Android `arm64-v8a` `5,328,120 B` (`5.08 MB`, down from `6.6M`), Android `x86_64` `5,575,152 B` (`5.32 MB`, down from `6.5M`).

- [x] **P2 — Isolate `uniffi-bindgen` CLI, eliminate debug double-compile, and layer-cache Docker Cargo deps:**
  - **Files:** `radio_program/radio_core/Cargo.toml`, `radio_program/radio_core/bindgen/`, `radio_program/scripts/build_core.py`, `android/scripts/build_rust_android.sh`, `radio_program/Dockerfile`
  - **Change:** Moved `uniffi-bindgen` (`uniffi/cli`, ~58 crates) into a standalone Cargo workspace member (`radio_core/bindgen/`), removed `features = ["cli"]` from `radio_core` (reducing `aarch64-linux-android` crate tree from 112 to 73 crates), switched build scripts to `cargo run --release -p uniffi-bindgen`, added non-empty generated binding checks + `ANDROID_ABIS` override, and pre-built Cargo deps in a cached Docker layer before copying `radio_core/src`.

- [x] **P3 — Android R8 minification, resource shrinking, JNA keep rules & release signing:**
  - **Files:** `android/gradle.properties`, `android/app/proguard-rules.pro`, `android/app/build.gradle.kts`, `.gitignore`
  - **Change:** Enabled `android.enableR8.fullMode=true`, `isMinifyEnabled = true`, and `isShrinkResources = true` on `release`, added JNA `Structure` / UniFFI ProGuard keep rules, wired out-of-repo release keystore signing (supporting env vars and `~/.android/radio_program_signing.properties` with `debug` fallback), bumped to `versionCode = 29` (`1.8.0`), and published `RadioProgram-v1.8.0-release.apk` (`14,472,930 B` / `13.80 MB`, `1` DEX `4.30 MB` uncompressed / `2.06 MB` compressed vs debug `31.72 MB` and `8` DEX `62.91 MB`, verified via `apksigner` with `CN=RadioProgram`; requires a one-time uninstall of prior debug APK).

- [x] **P4 — Gradle build cache, parallel execution & configuration cache:**
  - **Files:** `android/gradle.properties`, `android/app/build.gradle.kts`
  - **Change:** Enabled `org.gradle.caching=true`, `org.gradle.parallel=true`, and `org.gradle.configuration-cache=true`, and moved `hostCoreLibDir` resolution outside `unitTests.all`. Verified `gradle testDebugUnitTest assembleRelease` Run 1 (`402.29s`, stored cache) and warm Run 2 (`3.58s`, `Configuration cache entry reused.`), plus `assembleDebug` (`18.36s`).

- [x] **P5 — Multicore `pylint` execution:**
  - **Files:** `radio_program/pyproject.toml`
  - **Change:** Configured `jobs = 0` under `[tool.pylint.main]`. Verified `pylint --max-statements=8 app/` in `17.06s` (`10.00/10`) and `pylint --max-statements=15 tests/` in `16.22s` (`10.00/10`).

## Wave 2 — Runtime Performance, Test Polish & Prebuilt HAOS CI

- [x] **P6 — Move HAOS PCM crossfade & ramp-down into Rust `radio_core`:**
  - **Files:** `radio_program/radio_core/src/pcm.rs`, `radio_program/radio_core/src/lib.rs`, `radio_program/app/pcm.py`, `radio_program/tests/test_pcm.py`
  - **Change:** Exported `crossfade_pcm_s16le` and `mix_ramp_down_s16le` via UniFFI and added zero-copy `#[no_mangle] pub unsafe extern "C"` symbols (`radio_core_crossfade_pcm_s16le` / `radio_core_mix_ramp_down_s16le`) called via `ctypes` from `app/pcm.py` to avoid UniFFI Python's O(n) byte-copy loop (`146.53 ms`). Verified 1.0 s crossfade (10 ticks) drops from `~132.7 ms` pure Python to `0.887 ms` (`~150x` faster), and 10x `mix_ramp_down` runs in `0.480 ms`.

- [x] **P7 — HAOS runtime stack (`uvicorn[standard]` + stream-safe `GZipMiddleware`):**
  - **Files:** `radio_program/requirements.txt`, `radio_program/app/http_perf.py`, `radio_program/app/main.py`, `radio_program/config.yaml`
  - **Change:** Upgraded `uvicorn` to `uvicorn[standard]` (`uvloop` + `httptools`) and wrapped the Ingress app in `StreamSafeGZipMiddleware` (`GZipMiddleware` for assets/JSON >=500 B while explicitly bypassing `/stream.mp3`; verified `styles.css` gzipped from `15,046 B` to `3,349 B` and `/stream.mp3` uncompressed). Bumped HAOS version to `0.6.3`.

- [x] **P8 — HAOS Web UI parallel asset preloading (`Link` hints):**
  - **Files:** `radio_program/app/http_perf.py`, `radio_program/app/main.py`, `radio_program/tests/test_routes.py`
  - **Change:** Emitted RFC 8288 `Link` (`rel=preload; as=style` / `rel=modulepreload`) headers on `/` responses in `NoCacheStaticFiles` while keeping `Cache-Control: no-cache, must-revalidate` and 304 ETag behavior intact.

- [x] **P9 — Android fast SAF directory scan via `ContentResolver.query`:**
  - **Files:** `android/app/src/main/java/com/fhorschig/radioprogram/media/SafMediaLibrary.kt`, `android/app/src/test/java/com/fhorschig/radioprogram/SafMediaLibraryTest.kt`
  - **Change:** Queried child documents once per folder via `DocumentsContract.buildChildDocumentsUriUsingTree(...)` with fallback to `DocumentFile.listFiles()`, keeping pure child classification logic unit-tested (`SafMediaLibraryTest`: 2 tests, `0.011s`; total `5.585s` across 63 Android unit tests).

- [x] **P10 — Android lazy startup (`OkHttpClient` & `AppUpdater`):**
  - **Files:** `android/app/src/main/java/com/fhorschig/radioprogram/media/HttpFetcher.kt`, `android/app/src/main/java/com/fhorschig/radioprogram/update/AppUpdater.kt`, `android/app/src/main/java/com/fhorschig/radioprogram/core/AppContainer.kt`
  - **Change:** Deferred `OkHttpClient` and `AppUpdater` construction with `by lazy` so `Application.onCreate()` avoids eager HTTP pool initialization before first network use.

- [x] **P11 — Remaining Python test speedups (`PRAGMA synchronous=OFF` & deterministic polling):**
  - **Files:** `radio_program/tests/test_votes_db.py`, `radio_program/tests/test_routes.py`, `radio_program/tests/test_upcoming_routes.py`, `radio_program/tests/test_metadata_cache.py`
  - **Change:** Set `PRAGMA synchronous=OFF` in raw `sqlite3.connect` test fixtures and replaced fixed sleeps with bounded short polling helpers. Verified full `pytest --timeout=1 --disable-socket --allow-unix-socket` suite (`198 passed, 1 warning in 7.70s` / `8.85s` wall) and Rust `cargo test -q` (`67 passed in 0.32s`).

- [x] **P12 — Prebuilt multi-arch HAOS add-on GitHub Actions workflow:**
  - **Files:** `.github/workflows/build-haos-addon.yaml`, `radio_program/config.yaml`
  - **Change:** Added workflow building and pushing `amd64` and `aarch64` GHCR add-on images with Buildx GHA layer cache, leaving `# image:` commented in `config.yaml` until first published public image is verified.
