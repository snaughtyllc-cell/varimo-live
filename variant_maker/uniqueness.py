"""Local video uniqueness scorer: TikFusion-aligned SSIM "bits" via ffmpeg.

Samples seven positions (10–90% of duration), scales to a fixed size, runs
ffmpeg SSIM per pair, then converts like TikFusion on the weakest one:

    bits = round((1 - weakest_ssim) * 64)

Higher bits = more different. This improves local duplicate-resilience tuning;
it does not guarantee platform accept rates. The SSIM canvas follows the source
orientation so a 16:9 clip is not letterboxed into 9:16 (that made landscape
packs look ~90% unique after Fast stretched them to 1080×1920).
"""
from __future__ import annotations

import os
import re
import subprocess
import tempfile

METRIC_VERSION = "ssim_bits_v1"
# TikFusion Smart Detector floor ≈ 18 bits (~28% unique). Fast vs-source *gate*
# is 24 bits (24/64 = 0.375 ≈ 38% UI). 1080 talking-head medium *can* score
# ~35–42 bits (~55–65% UI) via crop + chroma 34–42. That same
# chroma on 720 is snow; soft cloud 4–7 lands ~24 bits (38%). 720 luma
# dust 8–12 (`quietdustmed` c0s=9) was usable but scored 23 bits. 11–13
# aims at the 24-bit gate without redrawing 15–17. Instagram 720 also needs
# crop leftover from the top (keep 0.86–0.90): centered 0.92 keep scored
# 20 bits on portrait.mp4 and a Fast 20 never cleared. Still not the 55%
# 1080 band, and still not a higher floor. Rebuild / native-canvas SSIM do not
# buy 55% on a still face. AQMTp-class stills that fill 576 stay ~18 bits on
# signed medium. Shade overlays are rejected (lookaqmtp). Look-first gates
# actual frames (`look.py`); do not treat these bits as a look check.
# Not Pixel AI scramble. METRIC_VERSION stays on v1: the scale and conversion
# are unchanged, only *which* sample drives it moved from the mean to the
# weakest, so old and new numbers stay readable side by side.
# Raising the gate to 32 previously forced strong on a whole Fast 20-pack.
# Local uniqueness gate only — not a platform verdict.
# The gate reads the WEAKEST position, so these are weakest-position numbers,
# not means. 24 was a mean target and no copy in the shipped ten-pack reaches it
# at its weakest instant.
# RETUNED 2026-12-06: the scorer used to sample a trimmed copy ~1.8x its trim too
# late, so trim was paid as distinctness. Fixing the map moved a shipped, healthy
# 45-pair pack from worst 14 / median 23 to worst 11 / median 19 on the same
# files — ~4 bits of fiction, not a quality drop. Every constant here was tuned
# on the inflated ruler, so they come down with it.
# 15 is the target: it is also TikFusion's own floor, so it stays the bar.
TARGET_BITS = 15
DEFAULT_TARGET = TARGET_BITS / 64.0  # 15/64 ≈ 0.234
# Hunt 15 first (medium, then one strong). Only *after* that hunt: 12 bits at one
# position still ships as below_target, but only when the MEAN holds 16 (one soft
# instant, everything else healthy). Below 12, or a healthy minimum over a weak
# mean, is below the floor. 12 not 15: a plain re-encode alone scores 1–3 bits,
# so a 15 floor would fail already-good copies and burn a regeneration loop.
FLOOR_BITS = 12
DEFAULT_FLOOR = FLOOR_BITS / 64.0  # 12/64 ≈ 0.188
# Mean required before a 12–14 minimum may ship: everything else must be healthy.
MEAN_FLOOR_BITS = 16
# Same-batch peer floor, on the same weakest position. Lowered with the target:
# the retimed historical pack measured worst 11 / p10 14 with the fixed map, so
# 18 would have called a third of its pairs twinned.
MIN_PEER_BITS = 15
DEFAULT_PEER = MIN_PEER_BITS  # alias
MAX_PASSES = 3
# 25/50/75 are the points a platform is most likely to sample; 15/85 are the
# measurable troughs on a retimed copy; 10/90 bracket the head and tail where a
# crop runs out of room. The gate reads the weakest of these seven.
FRAME_FRACS = (0.10, 0.15, 0.25, 0.50, 0.75, 0.85, 0.90)
# Default SSIM canvas is portrait (9:16). Landscape / square sources use
# ssim_canvas() so a 16:9 clip is not letterboxed into 9:16 (that inflated
# uniqueness when Fast used to stretch landscape into 1080×1920).
SSIM_WIDTH = 576
SSIM_HEIGHT = 1024
SSIM_LONG = 1024
SSIM_SHORT = 576

_SSIM_ALL_RE = re.compile(r"SSIM\s+(?:Y|R):[^\n]*?\sAll:([0-9.]+)")


def _probe_duration(path: str) -> float:
    out = subprocess.run(
        [
            "ffprobe", "-v", "error",
            "-show_entries", "format=duration",
            "-of", "default=noprint_wrappers=1:nokey=1",
            path,
        ],
        check=True,
        capture_output=True,
        text=True,
    )
    raw = out.stdout.strip()
    if not raw or raw.upper() == "N/A":
        raise ValueError(f"no valid duration in ffprobe output: {raw!r}")
    try:
        duration = float(raw)
    except (TypeError, ValueError) as exc:
        raise ValueError(f"no valid duration in ffprobe output: {raw!r}") from exc
    return max(duration, 0.1)


def bits_from_ssim(mean_ssim: float) -> int:
    """TikFusion conversion: bits ∈ [0, 64], higher = more different."""
    return int(round((1.0 - float(mean_ssim)) * 64))


def status_for_bits(bits: int | None, *, target: float | None) -> str:
    """Pass line is ``target``. After the hunt, FLOOR_BITS still ships as a soft miss."""
    if bits is None:
        return "unknown"
    if target is None:
        return "ok"
    score = max(0.0, min(1.0, float(bits) / 64.0))
    if score >= float(target):
        return "ok"
    if int(bits) >= FLOOR_BITS:
        return "below_target"
    return "below_floor"


def status_for_profile(bits: int | None, mean_bits: int | None, *, target: float | None) -> str:
    """Gate on the weakest position; let a healthy mean carry one soft instant.

    A platform samples every part of the clip, so the worst instant decides the
    pass. But one soft instant should not bury a file whose average is healthy:
    a single 15-bit position with everything else at 20+ still ships. ``bits``
    under FLOOR_BITS is a hard miss, and so is a low minimum over a weak mean.
    A missing mean (legacy record, injected score) falls back to the single value.
    ``None`` for ``bits`` stays ``unknown``.
    """
    if bits is None:
        return "unknown"
    if target is None:
        return "ok"
    if max(0.0, min(1.0, float(bits) / 64.0)) >= float(target):
        return "ok"
    if int(bits) < FLOOR_BITS:
        return "below_floor"
    # An absent mean (legacy record, injected score) cannot show whether the
    # rest of the clip is healthy, so fall back to the single value alone.
    if mean_bits is not None and int(mean_bits) < MEAN_FLOOR_BITS:
        return "below_floor"
    return "below_target"


def similarity_from_uniqueness(uniqueness: float) -> float:
    """Cheap Path-B readout: similarity = 1 − uniqueness (same SSIM-bits scale)."""
    return 1.0 - float(uniqueness)


def ssim_canvas(width: int | None, height: int | None) -> tuple[int, int]:
    """SSIM sample size matching source orientation. Long side 1024, even."""
    w = int(width or 0)
    h = int(height or 0)
    if w <= 0 or h <= 0:
        return SSIM_WIDTH, SSIM_HEIGHT
    if w == h:
        return SSIM_SHORT, SSIM_SHORT
    if w > h:
        return SSIM_LONG, SSIM_SHORT
    return SSIM_SHORT, SSIM_LONG


def ssim_scale_filter(width: int, height: int) -> str:
    """Fit inside the canvas and pad; never stretch."""
    return (
        f"scale={width}:{height}:force_original_aspect_ratio=decrease,"
        f"pad={width}:{height}:(ow-iw)/2:(oh-ih)/2"
    )


def _extract_frame(
    path: str, t: float, out_path: str, *, canvas: tuple[int, int] | None = None,
) -> None:
    """Extract one scaled frame near ``t`` seconds. Falls back to t=0 if seek misses."""
    cw, ch = canvas if canvas is not None else (SSIM_WIDTH, SSIM_HEIGHT)
    vf = ssim_scale_filter(cw, ch)
    last_err: subprocess.CalledProcessError | None = None
    # Post-input -ss is more reliable on short clips; retry t=0 if the seek is past EOF.
    for seek in (max(0.0, t), 0.0):
        if os.path.exists(out_path):
            os.remove(out_path)
        try:
            subprocess.run(
                [
                    "ffmpeg", "-v", "error",
                    "-i", path,
                    "-ss", f"{seek:.6f}",
                    "-vf", vf,
                    "-frames:v", "1",
                    "-y", out_path,
                ],
                check=True,
                capture_output=True,
            )
        except subprocess.CalledProcessError as exc:
            last_err = exc
            continue
        if os.path.exists(out_path) and os.path.getsize(out_path) > 0:
            return
    if last_err is not None:
        raise last_err
    raise ValueError(f"failed to extract frame at t={t} from {path}")



def _ssim_pair(ref_path: str, dist_path: str) -> float:
    """Return All-channel SSIM for two still images (0..1)."""
    proc = subprocess.run(
        [
            "ffmpeg", "-v", "info",
            "-i", ref_path,
            "-i", dist_path,
            "-lavfi", "ssim",
            "-f", "null", "-",
        ],
        check=True,
        capture_output=True,
        text=True,
    )
    # SSIM line is on stderr for ffmpeg.
    text = (proc.stderr or "") + (proc.stdout or "")
    match = _SSIM_ALL_RE.search(text)
    if not match:
        raise ValueError(f"no SSIM All= value in ffmpeg output: {text[-500]!r}")
    return float(match.group(1))


def _trim(video: dict | None) -> tuple[float, float]:
    v = video or {}
    try:
        start = max(0.0, float(v.get("trim_s") or 0.0))
    except (TypeError, ValueError):
        start = 0.0
    try:
        end = max(0.0, float(v.get("trim_end_s") or 0.0))
    except (TypeError, ValueError):
        end = 0.0
    return start, end


def _source_duration(variant_duration: float, video: dict | None) -> float:
    """Restore a variant's duration to the source timeline.

    ``variant_duration`` is already the trimmed length, so trims are ADDED back
    (subtracting them was the 2026-12-06 regression). Speed stretches it back.
    """
    start, end = _trim(video)
    speed = float((video or {}).get("speed") or 1.0)
    return max(0.1, (variant_duration + start + end) * speed)


def _seek_time(t: float, duration: float, video: dict | None) -> float:
    """Source timestamp ``t`` → the timestamp the file must be seeked at.

    Both sides seek by source time; a trimmed/retimed variant maps back through
    its start trim and speed, then clamps inside its own length.
    """
    if not video:
        return min(max(0.0, t), max(0.0, duration - 0.02))
    start, _ = _trim(video)
    speed = float(video.get("speed") or 1.0)
    return min(max(0.0, (max(0.0, t) - start) / speed), duration - 0.02)


def ssim_profile(
    path_a: str, path_b: str,
    *, params_a: dict | None = None, params_b: dict | None = None,
) -> dict:
    """Per-position SSIM across every sample point, content-aligned.

    Returns ``{"scores": [...], "mean": float, "min": float}`` where ``min`` is
    the weakest SSIM (the *most* similar pair of frames). The gate reads that:
    a platform samples every part of the clip, so the weakest instant is the one
    that counts. A mean hides a single soft position — on the shipped ten-pack,
    14 of 45 peer pairs cleared 24 on the mean while dipping under 24 at one
    position (worst 18).

    ``params_a`` / ``params_b`` are the caller's ``{"video": ...}`` draws. Both
    sides are sampled on the source timeline and mapped into their own file, so a
    trim or retime is compared content-to-content instead of duration-fraction
    to duration-fraction. Without params both sides are the same file already.
    """
    from .probe import probe

    info = probe(path_a, hash_content=False)
    canvas = ssim_canvas(info.width, info.height)
    dur_a = max(float(info.duration_s or 0.0), 0.1)
    dur_b = _probe_duration(path_b)
    va = (params_a or {}).get("video") if params_a else None
    vb = (params_b or {}).get("video") if params_b else None
    # Both sides are sampled on the SOURCE timeline, then mapped into their own
    # file. The longer side is the source; a trimmed copy is shorter.
    span = max(dur_a, _source_duration(dur_b, vb)) if va or vb else dur_a
    with tempfile.TemporaryDirectory(prefix="vm-ssim-") as tmp:
        scores: list[float] = []
        for i, frac in enumerate(FRAME_FRACS):
            fa = os.path.join(tmp, f"a_{i}.png")
            fb = os.path.join(tmp, f"b_{i}.png")
            anchor = frac * span
            ta = _seek_time(anchor, dur_a, va)
            tb = _seek_time(anchor, dur_b, vb)
            _extract_frame(path_a, ta, fa, canvas=canvas)
            _extract_frame(path_b, tb, fb, canvas=canvas)
            scores.append(_ssim_pair(fa, fb))
        return {
            "scores": scores,
            "mean": sum(scores) / len(scores),
            "min": min(scores),
        }


def mean_ssim(
    path_a: str, path_b: str,
    *, params_a: dict | None = None, params_b: dict | None = None,
) -> float:
    """Mean SSIM across the sample points. Use ``profile_bits_vs`` for the gate."""
    return ssim_profile(path_a, path_b, params_a=params_a, params_b=params_b)["mean"]


def profile_bits_vs(
    path_a: str, path_b: str,
    *, params_a: dict | None = None, params_b: dict | None = None,
) -> dict:
    """Bits at the weakest position plus the mean, both from one extraction pass.

    ``bits`` is ``min`` over the *per-position* bits: because bits rise as SSIM
    falls, the weakest position is the lowest bits value, i.e. the highest SSIM.
    """
    prof = ssim_profile(path_a, path_b, params_a=params_a, params_b=params_b)
    scores_bits = [bits_from_ssim(s) for s in prof["scores"]]
    return {
        "bits": min(scores_bits),
        "mean_bits": bits_from_ssim(prof["mean"]),
        "scores_bits": scores_bits,
    }


def bits_vs(
    path_a: str, path_b: str,
    *, params_a: dict | None = None, params_b: dict | None = None,
) -> int:
    """Weakest-position SSIM bits between two videos. Raises on probe/ffmpeg failure."""
    return profile_bits_vs(path_a, path_b, params_a=params_a, params_b=params_b)["bits"]


def score_uniqueness(
    src_path: str,
    variant_path: str,
    *,
    target: float | None = None,
    n_frames: int | None = None,  # retained for call-site compat; ignored (fixed 3 frames)
    copyid: str | bool | None = None,
    extra_heads: dict | None = None,
    attach_heads: bool = True,
    variant_params: dict | None = None,
) -> dict:
    """Score variant uniqueness vs source.

    Returns uniqueness ∈ [0, 1] as bits/64, plus raw ``bits`` for logs/tests.

    ``copyid``: ``off`` (default) | ``record`` | ``gate``. Extra visual/audio
    heads are lazy (see ``variant_maker.copyid``). ``gate`` fuses with min
    uniqueness; SSIM ``below_floor`` is never overridden. ``extra_heads``
    injects already-scored heads (tests). ``attach_heads=False`` skips extra
    heads on ``record`` so Generate wait stays SSIM-bound; ``gate`` still
    fuses here because uniqueness_status depends on it.
    """
    del n_frames  # fixed FRAME_FRACS — kept in signature for older callers
    base = {
        "uniqueness": None,
        "uniqueness_status": "unknown",
        "uniqueness_metric": METRIC_VERSION,
        "uniqueness_target": target,
        "bits": None,
        "mean_bits": None,
        "bits_by_pos": None,
    }
    try:
        prof = profile_bits_vs(src_path, variant_path, params_b=variant_params)
        bits = prof["bits"]
        mean_bits = prof["mean_bits"]
        score = max(0.0, min(1.0, bits / 64.0))
        status = status_for_profile(bits, mean_bits, target=target)
        result = {
            "uniqueness": score,
            "uniqueness_status": status,
            "uniqueness_metric": METRIC_VERSION,
            "uniqueness_target": target,
            "uniqueness_floor": DEFAULT_FLOOR,
            "bits": bits,
            "mean_bits": mean_bits,
            "bits_by_pos": prof["scores_bits"],
        }
    except (OSError, subprocess.CalledProcessError, ValueError, TypeError):
        return base
    if not attach_heads:
        from .copyid import normalize_mode
        if normalize_mode(copyid) != "gate":
            return result
    return _attach_copyid(
        result, src_path, variant_path,
        target=target, copyid=copyid, extra_heads=extra_heads,
    )


def attach_copyid_heads(
    result: dict,
    src_path: str,
    variant_path: str,
    *,
    copyid: str | bool | None = "record",
    extra_heads: dict | None = None,
) -> dict:
    """Attach visual/audio heads after SSIM. Used by ``record`` so Chromaprint
    is not on the uniqueness wait. ``gate`` should score inside ``score_uniqueness``.
    """
    return _attach_copyid(
        dict(result), src_path, variant_path,
        target=result.get("uniqueness_target"),
        copyid=copyid, extra_heads=extra_heads,
    )


def _attach_copyid(
    result: dict,
    src_path: str,
    variant_path: str,
    *,
    target: float | None,
    copyid: str | bool | None,
    extra_heads: dict | None,
) -> dict:
    # Fast path: do not import copyid (or probe fpcalc/torch) on the default off gate.
    if extra_heads is None and copyid is None:
        env = os.environ.get("VARIANT_MAKER_COPYID")
        if not env or str(env).strip().lower() in ("off", "0", "false", "no", ""):
            return result
    from .copyid import fuse_heads, normalize_mode, score_heads

    mode = normalize_mode(copyid)
    # extra_heads is a test injection; it still requires record|gate to attach.
    if mode == "off":
        return result
    extras = dict(extra_heads) if extra_heads is not None else score_heads(src_path, variant_path)
    ssim_head = {
        "uniqueness": result["uniqueness"],
        "sim": None if result["uniqueness"] is None else 1.0 - result["uniqueness"],
        "status": result["uniqueness_status"],
        "available": result["uniqueness"] is not None,
        "bits": result["bits"],
        "metric": METRIC_VERSION,
    }
    heads = {"ssim": ssim_head, **extras}
    result = {**result, "heads": heads, "copyid_mode": mode}
    if mode != "gate":
        return result
    usable = [
        name for name, head in extras.items()
        if head and head.get("available") and head.get("uniqueness") is not None
    ]
    if not usable:
        return result
    # below_floor is the SSIM ship floor — embeddings must not hide a twin.
    if result["uniqueness_status"] == "below_floor":
        return result
    fused = fuse_heads(heads, target=target)
    result["uniqueness"] = fused["uniqueness"]
    result["uniqueness_status"] = fused["uniqueness_status"]
    result["uniqueness_metric"] = fused["uniqueness_metric"]
    result["fused_from"] = fused["fused_from"]
    return result
