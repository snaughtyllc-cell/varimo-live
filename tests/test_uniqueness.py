import os
import subprocess
import tempfile

from variant_maker import uniqueness


def _tiny_mp4(path, *, color="black", extra_vf=None, lavfi=None):
    # 1s clip via lavfi (solid color or custom source)
    src = lavfi or f"color=c={color}:s=64x64:d=1"
    cmd = ["ffmpeg", "-y", "-f", "lavfi", "-i", src]
    if extra_vf:
        cmd += ["-vf", extra_vf]
    cmd += ["-c:v", "libx264", "-pix_fmt", "yuv420p", "-t", "1", path]
    subprocess.run(cmd, check=True, capture_output=True)


def test_bits_from_ssim_math():
    assert uniqueness.bits_from_ssim(1.0) == 0
    assert uniqueness.bits_from_ssim(0.0) == 64
    # TikFusion floor ≈ 18 bits. Fast vs-source gate is 24 (medium 20-pack headroom).
    # Local uniqueness only — not a platform verdict.
    assert uniqueness.bits_from_ssim(1.0 - 18 / 64) == 18
    assert uniqueness.bits_from_ssim(1.0 - uniqueness.TARGET_BITS / 64) == uniqueness.TARGET_BITS
    assert uniqueness.TARGET_BITS == 18
    assert uniqueness.DEFAULT_TARGET == uniqueness.TARGET_BITS / 64
    assert uniqueness.FLOOR_BITS == 15
    assert uniqueness.MEAN_FLOOR_BITS == 19
    assert uniqueness.DEFAULT_FLOOR == uniqueness.FLOOR_BITS / 64
    # Sibling floor matches vs-source.
    assert uniqueness.MIN_PEER_BITS == 18
    assert uniqueness.DEFAULT_PEER == uniqueness.MIN_PEER_BITS
    assert uniqueness.MAX_PASSES == 3


def test_fast_gate_fits_medium_talking_head_headroom():
    """Pass is 18 bits on the WEAKEST position. 24 was a mean target and no copy
    in the shipped ten-pack reaches it at its weakest instant (median 21)."""
    assert uniqueness.TARGET_BITS == 18
    assert uniqueness.FLOOR_BITS == 15
    assert uniqueness.FLOOR_BITS < uniqueness.TARGET_BITS
    assert uniqueness.MEAN_FLOOR_BITS > uniqueness.TARGET_BITS


def test_status_for_bits_two_line_floor():
    """Weakest-position line 18; 15–17 only ships over a healthy mean (profile)."""
    assert uniqueness.status_for_bits(18, target=uniqueness.DEFAULT_TARGET) == "ok"
    assert uniqueness.status_for_bits(17, target=uniqueness.DEFAULT_TARGET) == "below_target"
    assert uniqueness.status_for_bits(15, target=uniqueness.DEFAULT_TARGET) == "below_target"
    assert uniqueness.status_for_bits(14, target=uniqueness.DEFAULT_TARGET) == "below_floor"
    assert uniqueness.status_for_bits(0, target=uniqueness.DEFAULT_TARGET) == "below_floor"
    assert uniqueness.status_for_bits(None, target=uniqueness.DEFAULT_TARGET) == "unknown"


def test_status_for_profile_gates_on_the_weakest_position():
    # 18 is the pass line and it applies to the worst instant, not the mean.
    assert uniqueness.status_for_profile(18, 30, target=uniqueness.DEFAULT_TARGET) == "ok"
    assert uniqueness.status_for_profile(17, 30, target=uniqueness.DEFAULT_TARGET) == "below_target"
    # One soft instant ships while the mean stays healthy.
    assert uniqueness.status_for_profile(15, 25, target=uniqueness.DEFAULT_TARGET) == "below_target"
    # A soft instant over a weak mean is not healthy enough — fail.
    assert uniqueness.status_for_profile(15, 18, target=uniqueness.DEFAULT_TARGET) == "below_floor"
    # Under 15 anywhere is a hard miss.
    assert uniqueness.status_for_profile(14, 30, target=uniqueness.DEFAULT_TARGET) == "below_floor"
    # No mean at all (legacy / injected score) falls back to the single value.
    assert uniqueness.status_for_profile(12, None, target=uniqueness.DEFAULT_TARGET) == "below_floor"
    assert uniqueness.status_for_profile(16, None, target=uniqueness.DEFAULT_TARGET) == "below_target"
    assert uniqueness.status_for_profile(None, 40, target=uniqueness.DEFAULT_TARGET) == "unknown"
    assert uniqueness.status_for_profile(10, 10, target=None) == "ok"


def test_frame_fracs_bracket_the_platform_positions():
    assert uniqueness.FRAME_FRACS == (0.10, 0.15, 0.25, 0.50, 0.75, 0.85, 0.90)


def test_profile_bits_are_the_weakest_position_not_the_strongest():
    """Bits rise as SSIM falls, so the weakest position is the LOWEST bits.

    Regression: taking ``min`` of the SSIMs and converting once reported the
    most-different frame as the weakest one.
    """
    seen = {}

    def fake_profile(a, b, *, params_a=None, params_b=None):
        return {"scores": [0.50, 0.80, 0.60], "mean": 0.6333, "min": 0.50}

    orig = uniqueness.ssim_profile
    uniqueness.ssim_profile = fake_profile
    try:
        r = uniqueness.profile_bits_vs("a", "b")
    finally:
        uniqueness.ssim_profile = orig
    assert r["scores_bits"] == [32, 13, 26]
    assert r["bits"] == 13
    assert r["mean_bits"] == 23


def test_similarity_is_one_minus_uniqueness():
    assert uniqueness.similarity_from_uniqueness(uniqueness.DEFAULT_TARGET) == 1.0 - uniqueness.DEFAULT_TARGET
    assert uniqueness.similarity_from_uniqueness(0.0) == 1.0
    assert uniqueness.similarity_from_uniqueness(1.0) == 0.0


def test_identical_videos_low_bits_below_floor():
    with tempfile.TemporaryDirectory() as d:
        a = os.path.join(d, "a.mp4")
        b = os.path.join(d, "b.mp4")
        _tiny_mp4(a)
        _tiny_mp4(b)
        r = uniqueness.score_uniqueness(a, b, target=uniqueness.DEFAULT_TARGET)
        assert r["uniqueness_metric"] == "ssim_bits_v1"
        assert r["bits"] is not None and r["bits"] < 8
        assert r["uniqueness"] is not None and r["uniqueness"] < uniqueness.DEFAULT_TARGET
        assert r["uniqueness_status"] == "below_floor"
        assert r["uniqueness_target"] == uniqueness.DEFAULT_TARGET


def test_different_colors_higher_bits():
    with tempfile.TemporaryDirectory() as d:
        a = os.path.join(d, "a.mp4")
        b = os.path.join(d, "b.mp4")
        _tiny_mp4(a, color="black")
        _tiny_mp4(b, color="white")
        r = uniqueness.score_uniqueness(a, b, target=uniqueness.DEFAULT_TARGET)
        assert r["uniqueness_metric"] == "ssim_bits_v1"
        assert r["bits"] is not None and r["bits"] >= uniqueness.TARGET_BITS
        assert r["uniqueness"] >= uniqueness.DEFAULT_TARGET
        assert r["uniqueness_status"] == "ok"


def test_transformed_clip_scores_higher_than_identical():
    with tempfile.TemporaryDirectory() as d:
        src = os.path.join(d, "src.mp4")
        twin = os.path.join(d, "twin.mp4")
        crop = os.path.join(d, "crop.mp4")
        # Patterned source so a spatial crop actually changes SSIM (solid gray would not).
        pattern = "testsrc=size=128x128:rate=25:duration=1"
        _tiny_mp4(src, lavfi=pattern)
        _tiny_mp4(twin, lavfi=pattern)
        _tiny_mp4(crop, lavfi=pattern, extra_vf="crop=96:96:16:16,scale=128:128")
        identical = uniqueness.score_uniqueness(src, twin)
        transformed = uniqueness.score_uniqueness(src, crop)
        assert identical["bits"] is not None and transformed["bits"] is not None
        assert transformed["bits"] > identical["bits"]


def test_bits_vs_helper():
    with tempfile.TemporaryDirectory() as d:
        a = os.path.join(d, "a.mp4")
        b = os.path.join(d, "b.mp4")
        _tiny_mp4(a, color="black")
        _tiny_mp4(b, color="white")
        assert uniqueness.bits_vs(a, b) >= uniqueness.TARGET_BITS


def test_ssim_canvas_matches_source_orientation():
    assert uniqueness.ssim_canvas(1080, 1920) == (576, 1024)
    assert uniqueness.ssim_canvas(3840, 2160) == (1024, 576)
    assert uniqueness.ssim_canvas(1080, 1080) == (576, 576)
    assert uniqueness.ssim_canvas(0, 0) == (576, 1024)
    vf = uniqueness.ssim_scale_filter(1024, 576)
    assert "scale=1024:576:force_original_aspect_ratio=decrease" in vf
    assert "pad=1024:576" in vf


def test_landscape_identical_clips_stay_low_bits():
    """16:9 twins must not look unique because an old 9:16 pad letterboxed them."""
    with tempfile.TemporaryDirectory() as d:
        a = os.path.join(d, "a.mp4")
        b = os.path.join(d, "b.mp4")
        pattern = "testsrc=size=320x180:rate=25:duration=1"
        _tiny_mp4(a, lavfi=pattern)
        _tiny_mp4(b, lavfi=pattern)
        r = uniqueness.score_uniqueness(a, b, target=uniqueness.DEFAULT_TARGET)
        assert r["bits"] is not None and r["bits"] < 8
        assert r["uniqueness_status"] == "below_floor"


def test_missing_file_unknown():
    r = uniqueness.score_uniqueness("/nope/a.mp4", "/nope/b.mp4")
    assert r["uniqueness"] is None and r["uniqueness_status"] == "unknown"
    assert r["uniqueness_metric"] == "ssim_bits_v1"
    assert r["bits"] is None


def test_invalid_probe_duration_unknown(monkeypatch):
    def fake_probe(_path):
        raise ValueError("no valid duration in ffprobe output: 'N/A'")

    monkeypatch.setattr(uniqueness, "_probe_duration", fake_probe)
    with tempfile.TemporaryDirectory() as d:
        a = os.path.join(d, "a.mp4")
        _tiny_mp4(a)
        r = uniqueness.score_uniqueness(a, a)
    assert r["uniqueness"] is None and r["uniqueness_status"] == "unknown"


def test_trim_does_not_shift_the_compared_frame():
    """A trimmed copy must be sampled at the source moment it actually shows.

    Regression 2026-12-06: the seek map used the *variant's own* duration on both
    sides, so at 10% of a 25s clip the variant was sampled ~1.8x trim too late.
    A pure trim then scored ~30 bits of distinctness it had not earned.
    """
    src = 20.0
    variant = src - 1.0 - 1.0          # trim_s 1s, trim_end_s 1s, speed 1
    params = {"trim_s": 1.0, "trim_end_s": 1.0, "speed": 1.0}

    source_dur = uniqueness._source_duration(variant, params)
    assert source_dur == src

    anchor = 0.10 * source_dur
    assert uniqueness._seek_time(anchor, src, None) == anchor
    assert uniqueness._seek_time(anchor, variant, params) == anchor - 1.0


def test_speed_is_undone_when_mapping_back_to_the_source():
    params = {"trim_s": 0.5, "speed": 2.0}
    # Variant plays 2x, so source time 1.0s sits at 0.25s in the variant.
    assert uniqueness._seek_time(1.0, 4.0, params) == 0.25


def test_seek_clamps_inside_the_variant():
    params = {"trim_s": 2.0}
    # Source time before the trim maps before the file's start, clamped to 0.
    assert uniqueness._seek_time(0.5, 5.0, params) == 0.0
    assert uniqueness._seek_time(99.0, 5.0, params) == 4.98


def test_trim_no_longer_adds_distinctness():
    """A pure trim must score about the same as a plain re-encode.

    Regression 2026-12-06: the old seek map sampled the trimmed copy ~1.8x trim
    late, so the trim itself manufactured bits. Measure against the codec noise
    floor (same clip simply re-encoded) instead of an absolute number.
    """
    src = os.path.join(tempfile.mkdtemp(), "src.mp4")
    plain = os.path.join(os.path.dirname(src), "plain.mp4")
    var = os.path.join(os.path.dirname(src), "var.mp4")
    _tiny_mp4(src, lavfi="testsrc2=s=64x64:d=6")
    for out, vf in ((plain, None), (var, "trim=start=0.2:end=5.8,setpts=PTS-STARTPTS")):
        cmd = ["ffmpeg", "-y", "-v", "error", "-i", src]
        if vf:
            cmd += ["-vf", vf]
        cmd += ["-c:v", "libx264", "-pix_fmt", "yuv420p", out]
        subprocess.run(cmd, check=True, capture_output=True)

    noise = uniqueness.bits_vs(src, plain, params_b={"video": {"trim_s": 0.0}})
    trimmed = uniqueness.bits_vs(src, var, params_b={"video": {"trim_s": 0.2}})
    assert trimmed <= noise + 3, (noise, trimmed)
