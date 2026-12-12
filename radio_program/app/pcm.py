import ctypes
import math
import sys
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from app.core_bridge import rc

SAMPLE_RATE = 44100
CHANNELS = 2
BYTES_PER_SAMPLE = 2
FRAME_BYTES = CHANNELS * BYTES_PER_SAMPLE
TICK_SECONDS = 0.1
TICK_FRAMES = int(SAMPLE_RATE * TICK_SECONDS)
CHUNK_BYTES = TICK_FRAMES * FRAME_BYTES
MIN_S16 = -32768
MAX_S16 = 32767
RAMP_DOWN_MS = 50
RAMP_DOWN_FRAMES = SAMPLE_RATE * RAMP_DOWN_MS // 1000


@dataclass(frozen=True)
class CrossfadeSlice:
    """Parameters describing a single crossfade mix window."""

    total_frames: int
    offset_frames: int


@dataclass(frozen=True)
class ReadyThresholds:
    """Two-stage PCM readiness thresholds for cold start and rebuffering."""

    initial_bytes: int = CHUNK_BYTES
    rebuffer_bytes: int = CHUNK_BYTES


def _cdylib_path() -> Path:
    """Return path to the compiled libradio_core shared library."""
    lib_dir = Path(rc.__file__).resolve().parent
    if sys.platform == "darwin":
        return lib_dir / "libradio_core.dylib"
    if sys.platform.startswith("win"):
        return lib_dir / "radio_core.dll"
    return lib_dir / "libradio_core.so"


def _configure_pcm_fn(fn: Any, args: list[Any]) -> None:
    """Bind C argtypes and size_t restype onto one ctypes symbol."""
    fn.argtypes = args
    fn.restype = ctypes.c_size_t


def _load_pcm_lib() -> ctypes.CDLL:
    """Load libradio_core CDLL and configure zero-copy PCM C symbols."""
    lib = ctypes.CDLL(str(_cdylib_path()))
    _configure_pcm_fn(
        lib.radio_core_crossfade_pcm_s16le,
        [
            ctypes.c_char_p,
            ctypes.c_size_t,
            ctypes.c_char_p,
            ctypes.c_size_t,
            ctypes.c_uint32,
            ctypes.c_uint32,
            ctypes.c_void_p,
            ctypes.c_size_t,
        ],
    )
    _configure_pcm_fn(
        lib.radio_core_mix_ramp_down_s16le,
        [
            ctypes.c_char_p,
            ctypes.c_size_t,
            ctypes.c_char_p,
            ctypes.c_size_t,
            ctypes.c_double,
            ctypes.c_uint32,
            ctypes.c_void_p,
            ctypes.c_size_t,
        ],
    )
    return lib


_PCM_LIB = _load_pcm_lib()


def align_frame(data: bytes) -> bytes:
    """Truncate trailing bytes so PCM length is a multiple of 4 bytes."""
    rem = len(data) % FRAME_BYTES
    if rem == 0:
        return data
    return data[:-rem]


def silence_chunk(num_bytes: int = CHUNK_BYTES) -> bytes:
    """Return silent s16le stereo PCM aligned to 4-byte frames."""
    aligned = num_bytes - (num_bytes % FRAME_BYTES)
    return b"\x00" * max(0, aligned)


def pad_or_trim(data: bytes, target_bytes: int = CHUNK_BYTES) -> bytes:
    """Pad with silence or trim PCM to an exact frame-aligned length."""
    aligned = align_frame(data)
    if len(aligned) >= target_bytes:
        return aligned[:target_bytes]
    return aligned + b"\x00" * (target_bytes - len(aligned))


def clamp_s16(value: int) -> int:
    """Clamp an integer sample value to signed 16-bit PCM range."""
    if value < MIN_S16:
        return MIN_S16
    if value > MAX_S16:
        return MAX_S16
    return value


def crossfade_chunks(
    old_pcm: bytes,
    new_pcm: bytes,
    fade: CrossfadeSlice,
) -> bytes:
    """Blend two equal-length s16le stereo chunks over a crossfade slice."""
    length = min(len(old_pcm) & ~3, len(new_pcm) & ~3)
    if length == 0:
        return b""
    out = ctypes.create_string_buffer(length)
    _PCM_LIB.radio_core_crossfade_pcm_s16le(
        old_pcm,
        length,
        new_pcm,
        length,
        max(0, fade.total_frames),
        max(0, fade.offset_frames),
        out,
        length,
    )
    return out.raw


def mix_ramp_down(
    base_pcm: bytes,
    tail_pcm: bytes,
    start_gain: float,
    ramp_frames: int = RAMP_DOWN_FRAMES,
) -> bytes:
    """Overlay tail_pcm linearly ramped from start_gain to 0 onto base_pcm."""
    base_len = len(base_pcm) & ~3
    limit = min(
        max(0, ramp_frames),
        base_len // FRAME_BYTES,
        len(tail_pcm) // FRAME_BYTES,
    )
    if limit <= 0 or start_gain <= 0.0 or math.isnan(start_gain):
        return base_pcm
    out = ctypes.create_string_buffer(base_len)
    _PCM_LIB.radio_core_mix_ramp_down_s16le(
        base_pcm,
        base_len,
        tail_pcm,
        len(tail_pcm) & ~3,
        float(start_gain),
        max(0, ramp_frames),
        out,
        base_len,
    )
    return out.raw
