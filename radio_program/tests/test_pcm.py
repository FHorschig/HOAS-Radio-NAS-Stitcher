import asyncio
from array import array

from app.engine_mixer import PcmMixer
from app.engine_proc import FILE_MAX_BUFFER_BYTES, InputWorker
from app.engine_state import ActivePlayback, TrackPlan
from app.engine_transitions import resolve_crossfade_ms
from app.models_api import FadeSettingsPayload
from app.pcm import (
    CHUNK_BYTES,
    FRAME_BYTES,
    MAX_S16,
    MIN_S16,
    CrossfadeSlice,
    align_frame,
    clamp_s16,
    crossfade_chunks,
    pad_or_trim,
    silence_chunk,
)
from tests.helpers import FakeProcess, make_source

UNALIGNED_LEN = 11
ALIGNED_LEN = 8
PAD_TARGET = 16
SAMPLE_HIGH = 1000
SAMPLE_LOW = 0
SAMPLE_MID = 500
SAMPLE_EQ_MID = 707
OUT_OF_RANGE_POS = 50000
OUT_OF_RANGE_NEG = -50000
SAMPLE_OLD = 1000
SAMPLE_NEW = 2000
SAMPLE_MID_THRESH = 1400
SAMPLE_TAIL_THRESH = 1800
HALF_CHUNK = CHUNK_BYTES // 2


def test_align_frame_and_silence() -> None:
    """Verify frame alignment truncates partial frames and silence is zeroed."""
    raw = b"\x01" * UNALIGNED_LEN
    assert len(align_frame(raw)) == ALIGNED_LEN
    silent = silence_chunk()
    assert len(silent) == CHUNK_BYTES
    assert set(silent) == {0}


def test_pad_or_trim_exact_length() -> None:
    """Verify pad_or_trim pads short buffers and trims long buffers."""
    short = pad_or_trim(b"\x01\x02\x03\x04\x05", PAD_TARGET)
    assert len(short) == PAD_TARGET
    assert short[:4] == b"\x01\x02\x03\x04"
    assert short[4:] == b"\x00" * (PAD_TARGET - 4)
    trimmed = pad_or_trim(b"\x07" * CHUNK_BYTES, PAD_TARGET)
    assert len(trimmed) == PAD_TARGET


def test_clamp_s16_bounds() -> None:
    """Verify clamp_s16 constrains values within signed 16-bit limits."""
    assert clamp_s16(OUT_OF_RANGE_POS) == MAX_S16
    assert clamp_s16(OUT_OF_RANGE_NEG) == MIN_S16
    assert clamp_s16(SAMPLE_MID) == SAMPLE_MID


def test_crossfade_chunks_equal_power_blend_and_clamping() -> None:
    """Verify s16le stereo crossfade blends equal-power and clamps."""
    old_pcm = array("h", [SAMPLE_HIGH, SAMPLE_HIGH] * 4).tobytes()
    new_pcm = array("h", [SAMPLE_LOW, SAMPLE_LOW] * 4).tobytes()
    mixed = crossfade_chunks(old_pcm, new_pcm, CrossfadeSlice(4, 0))
    samples = array("h", mixed)
    assert samples[0] == SAMPLE_HIGH
    assert samples[4] == SAMPLE_EQ_MID
    assert samples[6] < SAMPLE_MID
    cut = crossfade_chunks(old_pcm, new_pcm, CrossfadeSlice(0, 0))
    assert array("h", cut)[0] == SAMPLE_LOW


class _BackpressuredProc(FakeProcess):
    """Fake process whose wait() blocks until stdout is drained to EOF."""

    def terminate(self) -> None:
        """Close pipes on SIGTERM without resolving wait() before drain."""
        self.terminated = True
        self.stdout.feed_eof()
        self.stderr.feed_eof()

    def kill(self) -> None:
        """Close pipes on SIGKILL without resolving wait() before drain."""
        self.terminate()

    async def wait(self) -> int:
        """Resolve only after terminated and stdout is fully drained."""
        while not (self.terminated and self.stdout.at_eof()):
            await asyncio.sleep(0)
        self.returncode = 0
        return 0


async def _wait_buffered(worker: InputWorker, min_bytes: int) -> None:
    """Yield event loop turns until worker buffered at least min_bytes."""
    while worker.buffered_bytes < min_bytes and not worker.eof:
        await asyncio.sleep(0)


async def test_input_worker_stop_drains_backpressured_stdout() -> None:
    """Verify InputWorker.stop() drains paused stdout so wait() finishes."""
    proc = _BackpressuredProc(stall=True)
    proc.push_pcm(b"\x01\x00" * (FILE_MAX_BUFFER_BYTES + CHUNK_BYTES))
    worker = InputWorker(proc, is_live=False)
    await _wait_buffered(worker, FILE_MAX_BUFFER_BYTES)
    assert not worker.eof
    await asyncio.wait_for(worker.stop(), timeout=0.5)
    assert proc.terminated
    assert proc.stdout.at_eof()
    assert worker.eof


def _solid_pcm(val: int, size: int = CHUNK_BYTES) -> bytes:
    """Build constant s16le stereo PCM bytes of given sample value."""
    return array("h", [val] * (size // 2)).tobytes()


async def _spawn_worker(
    sample: int | None, chunks: int = 3, is_live: bool = True
) -> InputWorker:
    """Build FakeProcess + InputWorker optionally pre-filled with PCM."""
    proc = FakeProcess(stall=True)
    if sample is not None:
        proc.push_pcm(_solid_pcm(sample, CHUNK_BYTES * chunks))
    worker = InputWorker(proc, is_live=is_live)
    await _wait_buffered(worker, CHUNK_BYTES * chunks if sample else 0)
    return worker


async def test_mixer_holds_outgoing_until_incoming_has_full_chunk() -> None:
    """Mixer plays outgoing at full gain while incoming buffers < 100 ms."""
    mixer = PcmMixer()
    old_w = await _spawn_worker(SAMPLE_OLD, chunks=4)
    new_w = await _spawn_worker(None)
    mixer.begin_crossfade(old_w, 200)
    assert mixer.next_tick(new_w) == _solid_pcm(SAMPLE_OLD)
    new_w.proc.push_pcm(_solid_pcm(SAMPLE_NEW, HALF_CHUNK))  # type: ignore[attr-defined]
    await _wait_buffered(new_w, HALF_CHUNK)
    assert mixer.next_tick(new_w) == _solid_pcm(SAMPLE_OLD)
    new_w.proc.push_pcm(_solid_pcm(SAMPLE_NEW, CHUNK_BYTES * 2))  # type: ignore[attr-defined]
    await _wait_buffered(new_w, CHUNK_BYTES * 2 + HALF_CHUNK)
    t3, t4 = (
        array("h", mixer.next_tick(new_w)),
        array("h", mixer.next_tick(new_w)),
    )
    assert t3[0] == SAMPLE_OLD and t3[-1] > SAMPLE_OLD
    assert t4[0] > SAMPLE_MID_THRESH and mixer.crossfade is None
    await asyncio.gather(mixer.clear(), new_w.stop())


async def test_mixer_zero_crossfade_holds_until_ready_and_cuts_cleanly() -> (
    None
):
    """Zero-ms crossfade still holds outgoing while incoming connects."""
    mixer = PcmMixer()
    old_w = await _spawn_worker(SAMPLE_OLD, chunks=3)
    new_w = await _spawn_worker(None)
    mixer.begin_crossfade(old_w, 0)
    assert mixer.next_tick(new_w) == _solid_pcm(SAMPLE_OLD)
    new_w.proc.push_pcm(_solid_pcm(SAMPLE_NEW, CHUNK_BYTES * 2))  # type: ignore[attr-defined]
    await _wait_buffered(new_w, CHUNK_BYTES * 2)
    assert mixer.next_tick(new_w) == _solid_pcm(SAMPLE_NEW)
    assert mixer.crossfade is None
    await asyncio.gather(mixer.clear(), new_w.stop())


async def test_mixer_clamps_eof_tail_and_preserves_rapid_switch() -> None:
    """EOF tail clamps fade length; rapid silent swap keeps active outgoing."""
    mixer = PcmMixer()
    old_p = FakeProcess(
        chunks=[_solid_pcm(SAMPLE_OLD, CHUNK_BYTES)], exit_code=0
    )
    old_w = InputWorker(old_p, is_live=False)
    await _wait_buffered(old_w, CHUNK_BYTES)
    mid_w, new_w = await _spawn_worker(None), await _spawn_worker(None)
    mixer.begin_crossfade(old_w, 500)
    mixer.begin_crossfade(mid_w, 500)
    assert mixer.crossfade is not None and mixer.crossfade.outgoing is old_w
    new_w.proc.push_pcm(_solid_pcm(SAMPLE_NEW, CHUNK_BYTES * 2))  # type: ignore[attr-defined]
    await _wait_buffered(new_w, CHUNK_BYTES * 2)
    mixed = array("h", mixer.next_tick(new_w))
    assert mixed[0] == SAMPLE_OLD and mixed[-1] > SAMPLE_TAIL_THRESH
    assert (CHUNK_BYTES // FRAME_BYTES) > 0 and mixer.crossfade is None
    await asyncio.gather(mixer.clear(), new_w.stop())


async def test_resolve_crossfade_ms_policy() -> None:
    """Verify resolve_crossfade_ms enforces global, same-source, and 0 Pod."""
    nas1 = make_source("nas_1", "file", path=".")
    nas2 = make_source("nas_2", "file", path=".")
    rad, pod = make_source("rad_1", "radio"), make_source("pod_1", "podcast")
    w1 = InputWorker(FakeProcess(stall=True), is_live=False)
    fade = FadeSettingsPayload(
        crossfade_ms=SAMPLE_NEW, same_source_crossfade_ms=SAMPLE_MID
    )
    old_nas = ActivePlayback("p", TrackPlan(nas1, "a.mp3", False, "a"), w1, 0.0)
    old_pod = ActivePlayback("p", TrackPlan(pod, "e.mp3", True, "e"), w1, 0.0)
    assert resolve_crossfade_ms(None, nas1, fade) == 0
    assert resolve_crossfade_ms(old_nas, nas1, fade) == SAMPLE_MID
    assert resolve_crossfade_ms(old_nas, nas2, fade) == SAMPLE_NEW
    assert resolve_crossfade_ms(old_nas, rad, fade) == SAMPLE_NEW
    assert resolve_crossfade_ms(old_nas, pod, fade) == 0
    assert resolve_crossfade_ms(old_pod, nas1, fade) == 0
    await w1.stop()
