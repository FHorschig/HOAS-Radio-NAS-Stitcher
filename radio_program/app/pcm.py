from array import array
from dataclasses import dataclass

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


def _mix_frame(old_s: int, new_s: int, ratio: float) -> int:
    """Linearly blend one old and new PCM sample at the given fade ratio."""
    blended = int(round(old_s * (1.0 - ratio) + new_s * ratio))
    return clamp_s16(blended)


def _fade_ratio(frame_idx: int, fade: CrossfadeSlice) -> float:
    """Return clamped 0.0..1.0 crossfade progress for a frame index."""
    if fade.total_frames <= 0:
        return 1.0
    pos = fade.offset_frames + frame_idx
    return min(1.0, max(0.0, pos / fade.total_frames))


def crossfade_chunks(
    old_pcm: bytes,
    new_pcm: bytes,
    fade: CrossfadeSlice,
) -> bytes:
    """Blend two equal-length s16le stereo chunks over a crossfade slice."""
    length = min(len(align_frame(old_pcm)), len(align_frame(new_pcm)))
    old_arr = array("h", old_pcm[:length])
    new_arr = array("h", new_pcm[:length])
    out = array("h", [0] * len(old_arr))
    for i in range(0, len(old_arr), CHANNELS):
        ratio = _fade_ratio(i // CHANNELS, fade)
        out[i] = _mix_frame(old_arr[i], new_arr[i], ratio)
        out[i + 1] = _mix_frame(old_arr[i + 1], new_arr[i + 1], ratio)
    return out.tobytes()


def _apply_ramp_sample(
    out: array[int],
    tail: array[int],
    idx: int,
    gain: float,
) -> None:
    """Add ramped tail sample pair for one stereo frame into out."""
    pos = idx * CHANNELS
    out[pos] = clamp_s16(out[pos] + int(round(tail[pos] * gain)))
    out[pos + 1] = clamp_s16(out[pos + 1] + int(round(tail[pos + 1] * gain)))


def mix_ramp_down(
    base_pcm: bytes,
    tail_pcm: bytes,
    start_gain: float,
    ramp_frames: int = RAMP_DOWN_FRAMES,
) -> bytes:
    """Overlay tail_pcm linearly ramped from start_gain to 0 onto base_pcm."""
    out = array("h", align_frame(base_pcm))
    tail = array("h", align_frame(tail_pcm))
    limit = min(ramp_frames, len(out) // CHANNELS, len(tail) // CHANNELS)
    if limit <= 0 or start_gain <= 0.0:
        return base_pcm
    for idx in range(limit):
        _apply_ramp_sample(out, tail, idx, start_gain * (1.0 - idx / limit))
    return out.tobytes()
