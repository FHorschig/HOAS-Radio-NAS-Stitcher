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
