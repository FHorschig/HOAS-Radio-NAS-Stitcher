const FRAME_BYTES: usize = 4;

fn read_i16_le(buf: &[u8], off: usize) -> i16 {
    i16::from_le_bytes([buf[off], buf[off + 1]])
}

fn fade_ratio(frame_idx: usize, total_frames: u32, offset_frames: u32) -> f64 {
    if total_frames == 0 {
        return 1.0;
    }
    let pos = f64::from(offset_frames) + (frame_idx as f64);
    (pos / f64::from(total_frames)).clamp(0.0, 1.0)
}

fn equal_power_gains(ratio: f64) -> (f64, f64) {
    if ratio <= 0.0 {
        (1.0, 0.0)
    } else if ratio >= 1.0 {
        (0.0, 1.0)
    } else {
        let (in_g, out_g) = (ratio * std::f64::consts::FRAC_PI_2).sin_cos();
        (out_g, in_g)
    }
}

fn blend_sample(old_s: i16, new_s: i16, out_gain: f64, in_gain: f64) -> i16 {
    let val = (f64::from(old_s) * out_gain + f64::from(new_s) * in_gain).round_ties_even();
    val.clamp(f64::from(i16::MIN), f64::from(i16::MAX)) as i16
}

fn clamp_sum_sample(base_s: i16, tail_s: i16, gain: f64) -> i16 {
    let scaled = (f64::from(tail_s) * gain).round_ties_even() as i32;
    (i32::from(base_s) + scaled).clamp(i32::from(i16::MIN), i32::from(i16::MAX)) as i16
}

fn crossfade_into(
    old_pcm: &[u8],
    new_pcm: &[u8],
    total_frames: u32,
    offset_frames: u32,
    out: &mut [u8],
) {
    let frames = out.len() / FRAME_BYTES;
    for idx in 0..frames {
        let ratio = fade_ratio(idx, total_frames, offset_frames);
        let (out_gain, in_gain) = equal_power_gains(ratio);
        let base = idx * FRAME_BYTES;
        let l = blend_sample(
            read_i16_le(old_pcm, base),
            read_i16_le(new_pcm, base),
            out_gain,
            in_gain,
        );
        let r = blend_sample(
            read_i16_le(old_pcm, base + 2),
            read_i16_le(new_pcm, base + 2),
            out_gain,
            in_gain,
        );
        out[base..base + 2].copy_from_slice(&l.to_le_bytes());
        out[base + 2..base + 4].copy_from_slice(&r.to_le_bytes());
    }
}

fn mix_ramp_down_into(
    base_pcm: &[u8],
    tail_pcm: &[u8],
    start_gain: f64,
    ramp_frames: u32,
    out: &mut [u8],
) {
    let copy_len = out.len();
    out.copy_from_slice(&base_pcm[..copy_len]);
    let limit = (ramp_frames as usize)
        .min(copy_len / FRAME_BYTES)
        .min((tail_pcm.len() & !3) / FRAME_BYTES);
    if limit == 0 || !start_gain.is_finite() || start_gain <= 0.0 {
        return;
    }

    for idx in 0..limit {
        let gain = start_gain * (1.0 - (idx as f64) / (limit as f64));
        let pos = idx * FRAME_BYTES;
        let l = clamp_sum_sample(read_i16_le(out, pos), read_i16_le(tail_pcm, pos), gain);
        let r = clamp_sum_sample(
            read_i16_le(out, pos + 2),
            read_i16_le(tail_pcm, pos + 2),
            gain,
        );
        out[pos..pos + 2].copy_from_slice(&l.to_le_bytes());
        out[pos + 2..pos + 4].copy_from_slice(&r.to_le_bytes());
    }
}

unsafe fn slice_from_raw_opt<'a>(ptr: *const u8, len: usize) -> Option<&'a [u8]> {
    if len == 0 {
        Some(&[])
    } else if ptr.is_null() {
        None
    } else {
        Some(std::slice::from_raw_parts(ptr, len))
    }
}

unsafe fn mut_slice_from_raw_opt<'a>(ptr: *mut u8, len: usize) -> Option<&'a mut [u8]> {
    if len == 0 {
        Some(&mut [])
    } else if ptr.is_null() {
        None
    } else {
        Some(std::slice::from_raw_parts_mut(ptr, len))
    }
}

/// Zero-copy C entrypoint for blending equal-length s16le stereo PCM slices.
///
/// # Safety
/// - `old_ptr` must be non-null and valid for `old_len` readable bytes whenever `old_len > 0`.
/// - `new_ptr` must be non-null and valid for `new_len` readable bytes whenever `new_len > 0`.
/// - `out_ptr` must be non-null, valid for `out_len` writable bytes whenever `out_len > 0`, and
///   must not overlap with `old_ptr` or `new_ptr`.
#[no_mangle]
pub unsafe extern "C" fn radio_core_crossfade_pcm_s16le(
    old_ptr: *const u8,
    old_len: usize,
    new_ptr: *const u8,
    new_len: usize,
    total_frames: u32,
    offset_frames: u32,
    out_ptr: *mut u8,
    out_len: usize,
) -> usize {
    let (Some(old), Some(new)) = (
        slice_from_raw_opt(old_ptr, old_len),
        slice_from_raw_opt(new_ptr, new_len),
    ) else {
        return 0;
    };
    let len = (old.len() & !3).min(new.len() & !3).min(out_len & !3);
    let Some(out) = mut_slice_from_raw_opt(out_ptr, len) else {
        return 0;
    };
    crossfade_into(&old[..len], &new[..len], total_frames, offset_frames, out);
    len
}

/// Zero-copy C entrypoint for overlaying a ramped-down tail onto base s16le stereo PCM.
///
/// # Safety
/// - `base_ptr` must be non-null and valid for `base_len` readable bytes whenever `base_len > 0`.
/// - `tail_ptr` must be non-null and valid for `tail_len` readable bytes whenever `tail_len > 0`.
/// - `out_ptr` must be non-null, valid for `out_len` writable bytes whenever `out_len > 0`, and
///   must not overlap with `base_ptr` or `tail_ptr`.
#[no_mangle]
pub unsafe extern "C" fn radio_core_mix_ramp_down_s16le(
    base_ptr: *const u8,
    base_len: usize,
    tail_ptr: *const u8,
    tail_len: usize,
    start_gain: f64,
    ramp_frames: u32,
    out_ptr: *mut u8,
    out_len: usize,
) -> usize {
    let (Some(base), Some(tail)) = (
        slice_from_raw_opt(base_ptr, base_len),
        slice_from_raw_opt(tail_ptr, tail_len),
    ) else {
        return 0;
    };
    let copy_len = (base.len() & !3).min(out_len & !3);
    let Some(out) = mut_slice_from_raw_opt(out_ptr, copy_len) else {
        return 0;
    };
    mix_ramp_down_into(&base[..copy_len], tail, start_gain, ramp_frames, out);
    copy_len
}

#[uniffi::export]
pub fn crossfade_pcm_s16le(
    old_pcm: Vec<u8>,
    new_pcm: Vec<u8>,
    total_frames: u32,
    offset_frames: u32,
) -> Vec<u8> {
    let len = (old_pcm.len() & !3).min(new_pcm.len() & !3);
    let mut out = vec![0u8; len];
    crossfade_into(
        &old_pcm[..len],
        &new_pcm[..len],
        total_frames,
        offset_frames,
        &mut out,
    );
    out
}

#[uniffi::export]
pub fn mix_ramp_down_s16le(
    base_pcm: Vec<u8>,
    tail_pcm: Vec<u8>,
    start_gain: f64,
    ramp_frames: u32,
) -> Vec<u8> {
    let base_len = base_pcm.len() & !3;
    let tail_len = tail_pcm.len() & !3;
    let limit = (ramp_frames as usize)
        .min(base_len / FRAME_BYTES)
        .min(tail_len / FRAME_BYTES);
    if limit == 0 || !start_gain.is_finite() || start_gain <= 0.0 {
        return base_pcm;
    }

    let mut out = vec![0u8; base_len];
    mix_ramp_down_into(
        &base_pcm[..base_len],
        &tail_pcm[..tail_len],
        start_gain,
        ramp_frames,
        &mut out,
    );
    out
}

#[cfg(test)]
mod tests {
    use super::*;

    fn pack_stereo(pairs: &[(i16, i16)]) -> Vec<u8> {
        let mut buf = Vec::with_capacity(pairs.len() * FRAME_BYTES);
        for &(l, r) in pairs {
            buf.extend_from_slice(&l.to_le_bytes());
            buf.extend_from_slice(&r.to_le_bytes());
        }
        buf
    }

    fn unpack_stereo(buf: &[u8]) -> Vec<(i16, i16)> {
        buf.as_chunks::<FRAME_BYTES>()
            .0
            .iter()
            .map(|c| {
                (
                    i16::from_le_bytes([c[0], c[1]]),
                    i16::from_le_bytes([c[2], c[3]]),
                )
            })
            .collect()
    }

    #[test]
    fn crossfade_blends_equal_power_with_offset_and_clamps_unaligned() {
        let mut old_pcm = pack_stereo(&[(1000, 1000); 4]);
        old_pcm.extend_from_slice(&[0x7f, 0x7f]);
        let new_pcm = pack_stereo(&[(0, 0); 4]);
        let mixed = crossfade_pcm_s16le(old_pcm, new_pcm, 4, 0);
        assert_eq!(mixed.len(), 16);
        assert_eq!(
            unpack_stereo(&mixed),
            vec![(1000, 1000), (924, 924), (707, 707), (383, 383)]
        );

        let second_half = crossfade_pcm_s16le(
            pack_stereo(&[(1000, -1000); 2]),
            pack_stereo(&[(0, 1000); 2]),
            4,
            2,
        );
        assert_eq!(unpack_stereo(&second_half), vec![(707, 0), (383, 541)]);

        let eq = crossfade_pcm_s16le(
            pack_stereo(&[(1000, 1000)]),
            pack_stereo(&[(1000, 1000)]),
            4,
            2,
        );
        assert_eq!(unpack_stereo(&eq), vec![(1414, 1414)]);

        let clamped = crossfade_pcm_s16le(
            pack_stereo(&[(30000, 30000)]),
            pack_stereo(&[(30000, 30000)]),
            4,
            2,
        );
        assert_eq!(unpack_stereo(&clamped), vec![(i16::MAX, i16::MAX)]);
    }

    #[test]
    fn crossfade_zero_total_frames_cuts_immediately_to_new() {
        let old_pcm = pack_stereo(&[(1000, 1000); 2]);
        let new_pcm = pack_stereo(&[(2500, -2500); 2]);
        let mixed = crossfade_pcm_s16le(old_pcm, new_pcm, 0, 0);
        assert_eq!(unpack_stereo(&mixed), vec![(2500, -2500); 2]);
    }

    #[test]
    fn mix_ramp_down_decays_linearly_and_handles_edge_cases() {
        let base = pack_stereo(&[(100, -100); 4]);
        let tail = pack_stereo(&[(1000, 2000); 4]);
        let mixed = mix_ramp_down_s16le(base.clone(), tail.clone(), 0.5, 4);
        assert_eq!(
            unpack_stereo(&mixed),
            vec![(600, 900), (475, 650), (350, 400), (225, 150)]
        );

        assert_eq!(
            mix_ramp_down_s16le(base.clone(), tail.clone(), 0.0, 4),
            base
        );
        assert_eq!(mix_ramp_down_s16le(base.clone(), tail, 0.5, 0), base);

        let loud_base = pack_stereo(&[(32000, -32000)]);
        let loud_tail = pack_stereo(&[(5000, -5000)]);
        let clamped = mix_ramp_down_s16le(loud_base, loud_tail, 1.0, 1);
        assert_eq!(unpack_stereo(&clamped), vec![(i16::MAX, i16::MIN)]);
    }

    #[test]
    fn c_abi_pcm_entrypoints_blend_ramp_and_guard_null_pointers() {
        let old_pcm = pack_stereo(&[(1000, 1000); 4]);
        let new_pcm = pack_stereo(&[(0, 0); 4]);
        let mut out = vec![0u8; old_pcm.len()];

        let written = unsafe {
            radio_core_crossfade_pcm_s16le(
                old_pcm.as_ptr(),
                old_pcm.len(),
                new_pcm.as_ptr(),
                new_pcm.len(),
                4,
                0,
                out.as_mut_ptr(),
                out.len(),
            )
        };
        assert_eq!(written, 16);
        assert_eq!(
            unpack_stereo(&out),
            vec![(1000, 1000), (924, 924), (707, 707), (383, 383)]
        );

        let base = pack_stereo(&[(100, -100); 4]);
        let tail = pack_stereo(&[(1000, 2000); 4]);
        let mut ramp_out = vec![0u8; base.len()];
        let ramp_written = unsafe {
            radio_core_mix_ramp_down_s16le(
                base.as_ptr(),
                base.len(),
                tail.as_ptr(),
                tail.len(),
                0.5,
                4,
                ramp_out.as_mut_ptr(),
                ramp_out.len(),
            )
        };
        assert_eq!(ramp_written, 16);
        assert_eq!(
            unpack_stereo(&ramp_out),
            vec![(600, 900), (475, 650), (350, 400), (225, 150)]
        );

        unsafe {
            assert_eq!(
                radio_core_crossfade_pcm_s16le(
                    std::ptr::null(),
                    8,
                    new_pcm.as_ptr(),
                    8,
                    4,
                    0,
                    out.as_mut_ptr(),
                    8
                ),
                0
            );
            assert_eq!(
                radio_core_crossfade_pcm_s16le(
                    old_pcm.as_ptr(),
                    8,
                    new_pcm.as_ptr(),
                    8,
                    4,
                    0,
                    std::ptr::null_mut(),
                    8
                ),
                0
            );
            assert_eq!(
                radio_core_mix_ramp_down_s16le(
                    std::ptr::null(),
                    8,
                    tail.as_ptr(),
                    8,
                    0.5,
                    4,
                    ramp_out.as_mut_ptr(),
                    8
                ),
                0
            );
            assert_eq!(
                radio_core_mix_ramp_down_s16le(
                    base.as_ptr(),
                    8,
                    tail.as_ptr(),
                    8,
                    0.5,
                    4,
                    std::ptr::null_mut(),
                    8
                ),
                0
            );
        }
    }
}
