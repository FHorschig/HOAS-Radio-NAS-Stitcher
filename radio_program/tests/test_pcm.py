from array import array

from app.pcm import (
    CHUNK_BYTES,
    MAX_S16,
    MIN_S16,
    CrossfadeSlice,
    align_frame,
    clamp_s16,
    crossfade_chunks,
    pad_or_trim,
    silence_chunk,
)

UNALIGNED_LEN = 11
ALIGNED_LEN = 8
PAD_TARGET = 16
SAMPLE_HIGH = 1000
SAMPLE_LOW = 0
SAMPLE_MID = 500
OUT_OF_RANGE_POS = 50000
OUT_OF_RANGE_NEG = -50000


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


def test_crossfade_chunks_linear_blend_and_clamping() -> None:
    """Verify s16le stereo crossfade blends smoothly from old to new."""
    old_pcm = array("h", [SAMPLE_HIGH, SAMPLE_HIGH] * 4).tobytes()
    new_pcm = array("h", [SAMPLE_LOW, SAMPLE_LOW] * 4).tobytes()
    mixed = crossfade_chunks(old_pcm, new_pcm, CrossfadeSlice(4, 0))
    samples = array("h", mixed)
    assert samples[0] == SAMPLE_HIGH
    assert samples[4] == SAMPLE_MID
    assert samples[6] < SAMPLE_MID
