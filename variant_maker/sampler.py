"""Phase 3. Seed -> budgeted params. PURE & deterministic (unit-tested).

Contract:
  derive_seed(master, index) -> stable per-variant seed
  sample(preset, seed, *, rubberband=False, duration_s=None) -> Params {"video": {...}, "audio": {...}}
    - every axis drawn from preset ranges via a seeded RNG
    - color/geometry axes are ZERO-MEAN (straddle neutral) — no systematic shift
    - transform axes scaled down so total normalized distortion <= preset.budget
    - audio.speed MUST equal video.speed (sync); pitch only if rubberband AND audio_uniqueness
  total_distortion(preset, params) -> the normalized distortion these params spend

The distortion model is the budget contract: each budgeted axis contributes a value in
[0, 1] measuring how far it strays from its calm point, relative to its in-range reach.
When the raw draw overspends, sample() shrinks ENCODE axes (grain/unsharp/crf) toward
calm first so per-copy color can still show. crop_keep and rebuild_scale are unbudgeted
(VMAF already ignores both). warp_k1 is budgeted again so the quality loop can cap it —
unbudgeted warp on talking-head scored VMAF 53–80 and dropped Drive uploads.
Color stays zero-mean; bounds stay intact.
"""
from __future__ import annotations

import hashlib
import math
import random
from dataclasses import replace

from .presets import Preset, Range
from .shot import (
    chroma_cloud_range_for_shot,
    crop_keep_range_for_shot,
    grain_range_for_shot,
    keeps_bottom_captions,
    luma_dust_range_for_shot,
    rebuild_range_for_shot,
)

# Keep at least this much of a short clip after head+tail trim (ffmpeg needs remaining > 0).
_MIN_REMAINING_S = 0.05
_REMAINING_FRACTION = 0.5
_REMAINING_CAP_S = 1.0

# Axis model. kind "sym" => zero-mean around `ref` (a neutral value); kind "dir" => one-
# directional, calm at the range end named by `ref` ("lo" or "hi"). `budgeted` axes share
# the per-variant distortion budget; temporal axes (speed, trim) ride along unbudgeted.
# crop_keep and rebuild_scale are unbudgeted: vs-source uniqueness levers. VMAF
# already ignores both (quality proxy is platform=none + identity rebuild).
# warp_k1 is budgeted so VMAF regen can shrink it; unbudgeted warp wrote
# best_effort files that harvest skipped.
_SYM, _DIR = "sym", "dir"
_VIDEO_AXES = (
    # (name,           kind,  ref,    budgeted)
    ("crop_keep",      _DIR,  "hi",   False),
    ("rebuild_scale",  _DIR,  "hi",   False),  # reconstructive round-trip; 1.0 = skip
    ("rotate_deg",     _SYM,  0.0,    True),
    ("brightness",     _SYM,  0.0,    True),
    ("contrast",       _SYM,  1.0,    True),
    ("saturation",     _SYM,  1.0,    True),
    ("gamma",          _SYM,  1.0,    True),
    ("hue_deg",        _SYM,  0.0,    True),
    ("grain",          _DIR,  "lo",   True),
    ("unsharp",        _DIR,  "lo",   True),
    ("crf",            _DIR,  "lo",   True),   # encoder degradation counts toward the budget
    ("warp_k1",        _SYM,  0.0,    True),   # VMAF-capped pixel seed
    ("speed",          _SYM,  1.0,    False),  # temporal identity ops ride along unbudgeted
    ("trim_s",         _DIR,  "lo",   False),
)
# crf is output as an int (floored toward its calm 'lo' end, so its budget share never grows).
_INT_AXES = frozenset({"crf"})
# Over-budget shrink: collapse cheap-look encode first so color still shows.
_ENCODE_AXES = frozenset({"grain", "unsharp", "crf"})
_LOOK_AXES = frozenset({
    "rotate_deg",
    "brightness", "contrast", "saturation", "gamma", "hue_deg",
    "warp_k1",
})
# Back-compat alias used by older tests/docs: encode + color (not geometry).
_COLOR_ENCODE_AXES = _ENCODE_AXES | frozenset({
    "brightness", "contrast", "saturation", "gamma", "hue_deg",
})
_GEOMETRY_AXES = frozenset({"crop_keep", "rotate_deg", "warp_k1", "rebuild_scale"})

# Caption-safe crop window on 1080. 0..1 slides the leftover onto one edge
# and clips burned-in words (live pack ced7cbec7c49 copy 1: keep 0.84, x=0.90,
# y=0.14). Stay near center; still zero-mean at 0.5. Unbudgeted fingerprint.
CROP_OFFSET_LO = 0.35
CROP_OFFSET_HI = 0.65
# Instagram 720: leftover is taken from the TOP (y→1.0) so the bottom caption
# band stays. Centered y on 720 scored 20 bits — below the gate — and also ate
# words when y drifted low. Unbudgeted; not zero-mean (that is the point).
CROP_Y_KEEP_BOTTOM_LO = 0.90
CROP_Y_KEEP_BOTTOM_HI = 1.00
# Micro start→end crop-window travel + handheld wander. Unbudgeted; separate RNG.
# v1 max was 0.12 / 0.20 — Jeff barely saw it. Floor so the window always moves.
CROP_DRIFT_MAX_TALKING_HEAD = 0.24
CROP_DRIFT_MAX_DEFAULT = 0.28
CROP_TRAVEL_MIN_TALKING_HEAD = 0.08
CROP_TRAVEL_MIN_DEFAULT = 0.10
CROP_HAND_AMP_X_TALKING = (0.020, 0.060)
CROP_HAND_AMP_Y_TALKING = (0.005, 0.016)
CROP_HAND_AMP_X_DEFAULT = (0.028, 0.070)
CROP_HAND_AMP_Y_DEFAULT = (0.010, 0.028)
# Pack-level x spread. The draw above picks each copy's start and direction
# independently, so the ten windows cross: measured on a real pack, 18 of 45
# copy pairs came within 0.01 of each other in x at one of the gate's sample
# instants. That collision is inside the pack, so it cannot be drawn per copy.
# `pack_x_slots` instead lays the starts on even rank slots and pans every copy
# the same way, and the handheld is capped to a third of the slot gap so it
# cannot close the gap it was given. The cap is a separate pack-level choice and
# leaves y alone.
PACK_SLOT_GAP = 0.080
# The 0.35-0.65 draw band is only ~23 px of slack at 720; ten copies 2.5 px
# apart measure ~0 bits on their own (see the x-offset sweep). The pack may use
# a wider band than a single draw: at 0.92 keep the outer copy sits ~31 px off
# centre (3% of width), which is still a normal handheld frame. The metric
# responds to PIXELS not fractions, so every bit of band is worth having.
PACK_BAND_LO = 0.02
PACK_BAND_HI = 0.98
# Zoom separates far harder than x does: a 3% crop_keep step measures 24-27
# bits while a 2% x shift measures 0, because zoom moves both window edges by
# many pixels. The draw spreads keep over ~0.06 with 0.001 gaps, so nearest
# copies land on the same zoom. Slots fix that, and the zoom hill is shaped
# against the x ranks (wide where the pixel offset is largest) so every rank
# has the slack its offset needs. Band is the strong preset's own range.
PACK_KEEP_LO = 0.88
PACK_KEEP_HI = 0.98
PACK_PITCH_PX = 6.0       # even pixel spacing between neighbouring ranks
PACK_SLOT_PX_SHARE = 1.0  # pitch may use the whole slack before it shrinks
PACK_PAN_PX = 5.0         # constant left-to-right pan, in pixels at any zoom
PACK_HAND_MAX_PX = 0.7    # wander may eat at most 0.7 px of the 6 px pitch
PACK_PAN_TRAVEL = 0.050   # kept for callers that still use the fraction
PACK_HAND_AMP_X = (0.003, 0.008)
CROP_HAND_P1 = (1.5, 3.6)
_CROP_DRIFT_RNG_XOR = 0xC0DE5

# Unbudgeted Fast pixel seed: even px off target width, never 0, never a 2px peek.
# Mix of smaller and larger intermediates so we do not systematically soften one way.
RESAMPLE_PX_CHOICES = tuple(x for x in range(-32, 33, 2) if abs(x) >= 8)
RESAMPLE_FLAGS = ("lanczos", "spline", "bicubic")
# Per-copy output cadence. Instagram takes these. Not a second speed factor.
FPS_CHOICES = (24, 25, 30, 48, 50, 60)
FPS_CHOICES_HI = FPS_CHOICES  # every rate is a real delivery rate
_EXTRA_AXES_XOR = 0xF95
# Everyday vertical tilt. Positive magnifies the top; negative magnifies the
# bottom. Separate RNG so crop and resample draws stay put.
# 0.5–4% is the normal band. The pipeline may raise a short score toward 6%.
_KEYSTONE_RNG_XOR = 0x71E7
KEYSTONE_LO = 0.005
KEYSTONE_HI = 0.040
# Geometry is the only separator that moves bits on a talking head (2026-12-02
# lever sweep: 4% tilt = 21 bits, 1.3 deg roll = 21; crop shift 6-8, rebuild,
# hue, sat, grain and speed 4 each). A twin pair (copy01/copy05, 13 bits) drew
# tilt -2.2/-3.0 and roll -0.1/-0.04: same signs, same magnitudes. The draw now
# flips tilt every copy and roll every two, so no pair two apart shares both
# sides. That pair measured 19-21; the tilt rung keeps four-apart pairs (which
# do share a tilt sign) at 0.7% minimum, measured 18-21.
_ROTATE_SAFE_MOTION = (0.7, 1.3)
# Talking-head roll used to be 0.35-0.8. Gemini passed 1.3 as a rigid roll
# (face crisp, all corners clean once overscan covered it), so the head band
# widens to the motion band. Adjacent copies still sit >= 1.2 deg apart.
_ROTATE_SAFE_HEAD = (0.6, 1.2)
# Owning band for the tilt rung. Gemini passed 4% but called 3.2 the safe ceiling
# ("beyond that the forehead/chin risks widening"), so the top sits at 3.6 and
# only a retry ladder goes higher. Roll walks DOWN the band as tilt walks UP.
TILT_BAND = (0.005, 0.040)
ROLL_BAND = (0.6, 1.2)
# Exposure parity step. 2% measured 9 bits on its own; the policy applies 1.5%.
BRIGHT_PARITY = 0.02
# Five levels, one per copy on a side, stepped at 0.75 of the 1.5% parity so the
# spread stays inside the 2.5% preset band. Three levels repeated at six apart:
# those pairs shared exposure and 0.92% of tilt, and two copies six apart that
# also drift together collapsed to 11 bits. Adjacent copies share a level; the
# five-apart cadence covers every same-side pair.
BRIGHT_LEVELS = (-1.0, -0.5, 0.0, 0.5, 1.0)


def apply_rotate_safe(deg: float, shot: str | None, *, allow_zero: bool = False) -> float:
    """Keep rotate on. Motion matches the 0.7–1.3 band; talking-head stays subtler."""
    value = float(deg)
    if allow_zero and abs(value) < 1e-12:
        return 0.0
    lo, hi = _ROTATE_SAFE_HEAD if shot == "talking_head" else _ROTATE_SAFE_MOTION
    sign = -1.0 if value < 0 else 1.0
    mag = min(hi, max(abs(value), lo))
    return sign * mag


def alternate_sign(value: float, index: int, *, allow_zero: bool = False) -> float:
    """Force the sign to alternate with the copy index (odd positive, even negative).

    Draw order and magnitude stay the seed's; only the side is overridden. This is
    the cheap half of the geometry separator: every adjacent pair is opposite.
    """
    if allow_zero and abs(float(value)) < 1e-12:
        return 0.0
    mag = abs(float(value))
    return mag if index % 2 else -mag


def roll_sign(value: float, index: int, *, allow_zero: bool = False) -> float:
    """Flip the roll every two copies (tilt flips every copy).

    Two axes flipping at the same cadence leave every same-parity pair identical
    on both sides at once, and the tilt band is too narrow to space five copies.
    Offsetting the cadence means a two-apart pair always has an opposite roll.
    """
    if allow_zero and abs(float(value)) < 1e-12:
        return 0.0
    mag = abs(float(value))
    return mag if ((index + 1) // 2) % 2 else -mag


def spaced_magnitude(
    mag: float, index: int, *, lo: float, hi: float, slots: int = 5,
) -> float:
    """Put each copy on its own rung of the band, so no same-sign pair can twin.

    Tilt flips every copy, so only copies two or four apart share a sign and can
    collide. Each gets its own rung with a bounded jitter, so those pairs sit at
    least 0.8 of a step apart (0.36% on this band, 0.7% at four apart). The
    seed's drawn magnitude only breaks ties inside the rung.
    """
    if slots <= 1:
        return round(min(hi, max(lo, abs(float(mag)))), 4)
    slot = max(0, index - 1) // 2
    step = (hi - lo) / (slots - 1)
    # Even rungs. Five rungs cannot all sit 1.1% apart inside 2.8%, so a
    # two-apart pair leans on exposure for the bulk of its gap and tilt for the
    # step (0.7%). Four-apart pairs get two steps, 1.4%.
    return round(min(hi, lo + step * slot), 4)


# Same-side tilt floor. The band is 3.5% and five copies share each side, so
# five rungs cannot sit 1.1% apart: the maximin gap is (hi - lo) / 4 = 0.875%.
# The old 1.1% rule was only ever enforced against the previous slot, which let
# farther same-side pairs collapse to 0.18%.
TILT_MIN_GAP = 0.011


def _tilt_rungs(lo: float, hi: float, slots: int) -> list[float]:
    """One rung per copy on a side, evenly spread across the band.

    Tilt alternates side every copy, so at most ``slots`` copies share a side and
    those are the only ones that can collide. Even rungs are the maximin layout
    for a fixed count, so every same-side pair gets the same gap — no pair can
    collapse while another sits wide.
    """
    if slots <= 1:
        return [round((lo + hi) / 2, 4)]
    return [round(lo + (hi - lo) * i / (slots - 1), 4) for i in range(slots)]


def separate_from_same_side(
    mag: float, index: int, *, lo: float, hi: float,
    min_gap: float = TILT_MIN_GAP, slots: int = 5,
) -> float:
    """Give this copy a free tilt rung as close to its draw as the floor allows.

    Tilt alternates side every copy, so copies two, four and six apart share a
    side and can collide. The old code only compared with the previous slot,
    which let the strong re-draw in ``pipeline._try_peer_strong`` land 0.4% from
    an unchecked same-side copy (measured 17 and 11 bits).

    A rung is free when it is not taken on this side. Among the free rungs, the
    ones clearing ``min_gap`` from every placed same-side copy win; if the band
    is too full for that, the maximin rung wins instead of collapsing. The draw
    picks within the surviving set, so the seed still decides the order.
    """
    mag = abs(float(mag))
    side = index % 2
    if index == 1:
        _LAST_TILT.clear()
    # A re-place of a copy already on the board (the strong re-draw) frees it.
    _LAST_TILT.pop(index, None)
    placed = [v for k, v in _LAST_TILT.items() if k % 2 == side]
    free = [
        r for r in _tilt_rungs(lo, hi, slots)
        if all(abs(r - p) > min_gap - 1e-9 for p in placed)
    ] or [r for r in _tilt_rungs(lo, hi, slots) if all(abs(r - p) > 1e-9 for p in placed)]
    pool = free or _tilt_rungs(lo, hi, slots)
    clear = [r for r in pool if all(abs(r - p) >= min_gap - 1e-9 for p in placed)]
    if clear:
        target = min(clear, key=lambda r: abs(r - mag))
    else:
        target = max(pool, key=lambda r: min((abs(r - p) for p in placed), default=0.0))
    _LAST_TILT[index] = target
    return round(target, 4)


_LAST_TILT: dict[int, float] = {}

def release_tilt(index: int) -> None:
    """Drop a copy from the board so its rung is free again after a rollback."""
    _LAST_TILT.pop(int(index), None)



def spaced_down(
    mag: float, index: int, *, lo: float, hi: float, slots: int = 4,
) -> float:
    """Walk a magnitude DOWN the band as the tilt walks up. Mirror of ``spaced_magnitude``."""
    if slots <= 1:
        return round(min(hi, max(lo, abs(float(mag)))), 4)
    slot = max(0, index - 1) // 2
    step = (hi - lo) / (slots - 1)
    return round(max(lo, hi - step * slot), 4)


def derive_seed(master_seed: int, index: int) -> int:
    """Deterministic per-variant seed."""
    h = hashlib.sha256(f"{master_seed}:{index}".encode()).digest()
    return int.from_bytes(h[:8], "big")


def _calm_point(kind, ref, lo: float, hi: float) -> float:
    """The least-distorting value of an axis within its range."""
    if kind == _SYM:
        return ref
    return hi if ref == "hi" else lo


def _reach(kind, ref, lo: float, hi: float) -> float:
    """Normalizing span: tightest symmetric half-width (sym) or full width (dir)."""
    if kind == _SYM:
        return min(ref - lo, hi - ref)
    return hi - lo


def _axis_distortion(kind, ref, lo: float, hi: float, value: float) -> float:
    reach = _reach(kind, ref, lo, hi)
    if reach <= 0:
        return 0.0
    return abs(value - _calm_point(kind, ref, lo, hi)) / reach


def _spent_on(raw: dict[str, float], preset: Preset, names: frozenset[str]) -> float:
    total = 0.0
    for name, kind, ref, budgeted in _VIDEO_AXES:
        if not budgeted or name not in names:
            continue
        r = getattr(preset, name)
        total += _axis_distortion(kind, ref, r.lo, r.hi, raw[name])
    return total


def _shrink_toward_calm(
    raw: dict[str, float], preset: Preset, names: frozenset[str], factor: float,
) -> None:
    """Scale named axes toward their calm point. factor=0 collapses to calm; 1 keeps raw."""
    for name, kind, ref, budgeted in _VIDEO_AXES:
        if not budgeted or name not in names:
            continue
        r = getattr(preset, name)
        calm = _calm_point(kind, ref, r.lo, r.hi)
        raw[name] = calm + factor * (raw[name] - calm)


def total_distortion(preset: Preset, params: dict) -> float:
    """Sum of normalized distortion across budgeted axes (the budget metric)."""
    v = params["video"]
    total = 0.0
    for name, kind, ref, budgeted in _VIDEO_AXES:
        if not budgeted:
            continue
        r = getattr(preset, name)
        total += _axis_distortion(kind, ref, r.lo, r.hi, v[name])
    return total


def clamp_crop_drift(start: float, end: float, lo: float, hi: float, max_delta: float) -> float:
    """Clamp end into [lo,hi] and within max_delta of start."""
    lower = max(lo, start - max_delta)
    upper = min(hi, start + max_delta)
    if lower > upper:
        return min(max(start, lo), hi)
    return min(max(end, lower), upper)


def _pack_keep_slot(rank: int, total: int) -> float:
    """Zoom for one copy: a hill, widest at the ends.

    x offsets are pixels, and a pixel offset needs slack = width*(1-keep). The
    outer ranks sit furthest off centre, so they need the widest window; the
    middle ranks sit nearest and can take the tightest. A hill alone leaves
    mirror ranks on the same zoom, so each mirror pair straddles its rung: the
    left copy takes the wider value, the right copy the tighter one. That also
    guarantees neighbours differ, and the band is the strong preset's range.
    """
    if total < 2:
        return PACK_KEEP_HI
    mid = (total - 1) / 2
    lo, hi = PACK_KEEP_LO, PACK_KEEP_HI
    step = (hi - lo) / mid
    k = hi - step * abs(rank - mid)
    lean = step / 4
    if abs(rank - mid) > 0.25:
        k += lean if rank < mid else -lean
    return min(hi, max(lo, k))


def _pack_slot_pitch(total: int, width: float) -> float:
    """Even pixel pitch between neighbouring ranks, shrunk to fit the frame."""
    if total < 2:
        return 0.0
    return min(PACK_PITCH_PX, PACK_SLOT_PX_SHARE * width / (total - 1))


def _pack_pan(total: int, width: float) -> float:
    """Pan in pixels, capped to the pitch so a small pack still fits the band."""
    return min(PACK_PAN_PX, _pack_slot_pitch(total, width))


def _pack_offset(rank: int, total: int, width: float) -> float:
    """Start offset in pixels, centred, with the pan running left to right."""
    pitch = _pack_slot_pitch(total, width)
    return (rank - (total - 1) / 2) * pitch - _pack_pan(total, width) / 2


def _pack_slot_gap(total: int, lo: float = PACK_BAND_LO, hi: float = PACK_BAND_HI,
                    travel: float = PACK_PAN_TRAVEL, want: float = PACK_SLOT_GAP) -> float:
    """Widest slot gap that still fits `total` windows plus their pan in the band."""
    if total < 2:
        return 0.0
    room = (hi - lo) - min(travel, (hi - lo) / 4)
    return min(want, max(0.0, room) / (total - 1))


def pack_x_slots(master_seed: int, count: int) -> dict[int, int]:
    """Copy index (1-based) -> x slot rank, shuffled by the pack seed.

    The slot a copy gets must be the same on a retry and on every machine, so it
    is derived from the master seed rather than drawn from the copy's own stream.
    Ranks are partitioned by parity before the shuffle so same-side copies --
    the ones that share a tilt side -- always sit at least two ranks apart. A
    plain shuffle let a four-apart pair land on neighbouring ranks, and the two
    then drifted into each other mid-clip and scored 17.
    """
    rng = random.Random(int(master_seed) ^ 0xB17E5EED)
    evens = list(range(0, count, 2))
    odds = list(range(1, count, 2))
    rng.shuffle(evens)
    rng.shuffle(odds)
    odd_idx = list(range(1, count + 1, 2))
    even_idx = list(range(2, count + 1, 2))
    slots = {}
    for i, rank in zip(odd_idx, evens):
        slots[i] = rank
    for i, rank in zip(even_idx, odds):
        slots[i] = rank
    return slots


def ensure_crop_travel(
    start: float,
    end: float,
    lo: float,
    hi: float,
    min_delta: float,
    max_delta: float,
) -> float:
    """Push `end` at least `min_delta` from `start`, staying in band and max_delta.

    Prefer the already-drawn direction (or up, when end landed on start). If
    that side cannot fit the floor, try the other side; if neither can, travel
    as far as the band/max allow (720 y is only 0.10 wide).
    """
    start = float(start)
    end = clamp_crop_drift(start, float(end), lo, hi, max_delta)
    if min_delta <= 0:
        return end
    if abs(end - start) + 1e-12 >= min_delta:
        return end
    up_room = min(hi - start, max_delta)
    down_room = min(start - lo, max_delta)
    hint = end - start

    def _go_up() -> float | None:
        if up_room + 1e-12 >= min_delta:
            return start + min_delta
        return None

    def _go_down() -> float | None:
        if down_room + 1e-12 >= min_delta:
            return start - min_delta
        return None

    if abs(hint) < 1e-12 or hint > 0:
        picked = _go_up() or _go_down()
        if picked is not None:
            return picked
        return start + up_room if up_room >= down_room else start - down_room
    picked = _go_down() or _go_up()
    if picked is not None:
        return picked
    return start - down_room if down_room >= up_room else start + up_room


def clamp_trims(trim_s: float, trim_end_s: float, duration_s: float) -> tuple[float, float]:
    """Scale head/tail trims so a short clip keeps a usable remaining duration.

    Fingerprint trims are drawn from preset ranges that assume a typical social clip.
    On a 1s source, STRONG's 0.30–0.85s per end would otherwise consume the whole file.
    Long clips are unchanged: the cap only fires when start+end would leave less than
    max(50ms, half the duration), capped at 1s remaining.
    """
    start = max(0.0, float(trim_s))
    end = max(0.0, float(trim_end_s))
    if duration_s <= 0:
        return 0.0, 0.0
    remaining_floor = min(
        _REMAINING_CAP_S,
        max(_MIN_REMAINING_S, duration_s * _REMAINING_FRACTION),
        duration_s,
    )
    budget = max(0.0, duration_s - remaining_floor)
    total = start + end
    if total > budget and total > 0:
        scale = budget / total
        start *= scale
        end *= scale
    start = min(start, budget)
    end = min(end, max(0.0, duration_s - start - remaining_floor))
    return round(start, 4), round(end, 4)


def clamp_strength(strength: float) -> float:
    """Clamp `strength` to the range `sample()` honors.

    Capped at 2.0 (not 1.0): the uniqueness ladder escalates strength ABOVE 1.0 (e.g.
    1.0 -> 1.25 -> 1.5) to spend more of the budget on later rungs, and that only does
    anything if values above 1.0 are distinct from 1.0. Callers (e.g. pipeline.py) should
    use this to compute the EFFECTIVE strength before calling `sample`, so whatever they
    record as "the strength actually applied" matches what `sample` really used.
    """
    return min(2.0, max(0.0, strength))


def _remap_range(value: float, src: Range, dst: Range) -> float:
    """Map ``value`` from ``src`` onto ``dst`` (same seed position, new band)."""
    if src.lo == dst.lo and src.hi == dst.hi:
        return value
    span = src.hi - src.lo
    if span <= 0:
        return dst.lo
    t = min(1.0, max(0.0, (value - src.lo) / span))
    return dst.lo + t * (dst.hi - dst.lo)


def disable_fast_pixel_ops(params: dict) -> dict:
    """HQ skip: ESRGAN already rebuilds pixels. Zeros resample/rebuild/warp, keeps the rest."""
    video = dict(params["video"])
    video["resample_px"] = 0
    video["rebuild_scale"] = 1.0
    video["warp_k1"] = 0.0
    video["luma_shade"] = 0.0
    return {**params, "video": video}


def _audio_size(preset: Preset, audio_motion: int | None) -> tuple[float, float, float, float]:
    """Widen the audio ranges with the estimated source signature.

    Returns ``(eq_sym_db, eq_lift_db, loudnorm_lift_db, pitch_lift_pct)``. Signature 0 is
    plain speech: the preset's own conservative band, unchanged. Each step adds reach on
    the bright/louder side (EQ lift, louder loudnorm target, pitch up) so a music-heavy
    source gets audible movement while a talking head stays natural. Ceilings are 1.5 dB,
    1.0 dB and 1.0 % so even the top step is not a radio treatment.
    """
    m = min(3, max(0, int(audio_motion or 0)))
    eq_d = min(0.0 - preset.eq_gain_db.lo, preset.eq_gain_db.hi - 0.0)
    return (eq_d, 0.5 * m, min(1.0, m), min(1.0, 0.5 * m))


def sample(
    preset: Preset,
    seed: int,
    *,
    rubberband: bool = False,
    strength: float = 1.0,
    duration_s: float | None = None,
    shot: str | None = None,
    width: int | None = None,
    height: int | None = None,
    audio_uniqueness: bool = False,
    motion_off: bool = False,
    audio_motion: int | None = None,
    fps: float | None = None,
    x_slot: int | None = None,
    x_rank_of: int | None = None,
) -> dict:
    """Draw budgeted, zero-mean params for one variant.

    `strength` in [0, 2] is the lever the auto-tune controller / quality guard drives: it
    caps total distortion at `strength * preset.budget`. 1.0 spends the full budget; values
    above 1.0 push past the preset's nominal budget (used by the uniqueness ladder to make
    escalating rungs actually distinct); lower values yield gentler variants. The seed fixes
    WHICH axes move; strength fixes how far. `duration_s` (when given) scales head/tail
    trim so a short source keeps a usable remaining duration.     `shot` is a look-first
    hint (`talking_head` / `motion`); None keeps the preset rebuild band so seeds match.
    ``width`` / ``height`` select the Instagram-720 crop (punch from the top).
    Omitted size keeps the 1080 caption-safe center band so seeds match.
    ``motion_off`` pins the crop window (end == start) and zeroes handheld wander
    AFTER every draw, so RNG streams and all other axes match the default sample.
    audio_motion (0..3) is an estimated source audio signature: scene-change cuts,
    voice-band flux, level swing. Music reacts to pitch/EQ, speech does not.
    ``fps`` caps the drawn output rate to the source rate (+15 %).
    """
    strength = clamp_strength(strength)
    budget = preset.budget * strength
    rng = random.Random(seed)

    # Draw every continuous axis in a fixed order (order anchors reproducibility).
    raw: dict[str, float] = {}
    for name, kind, ref, _budgeted in _VIDEO_AXES:
        r = getattr(preset, name)
        if kind == _SYM:
            d = min(ref - r.lo, r.hi - ref)
            raw[name] = ref + rng.uniform(-d, d)
        else:
            raw[name] = rng.uniform(r.lo, r.hi)

    raw["rebuild_scale"] = _remap_range(
        raw["rebuild_scale"], preset.rebuild_scale, rebuild_range_for_shot(preset, shot),
    )
    keep_r = crop_keep_range_for_shot(preset, shot, width, height)
    if keep_r is not None:
        raw["crop_keep"] = _remap_range(raw["crop_keep"], preset.crop_keep, keep_r)
    work = preset
    shot_grain = grain_range_for_shot(preset, shot)
    if shot_grain is not None:
        # Remap onto the shot band, then budget/VMAF shrink toward *shot.lo*
        # (not preset.lo). Luma grain 40–52 scored 55–65% uniqueness but VMAF
        # ~80 and best_effort — harvest skipped those files. Chroma-only noise
        # is the uniqueness lever (no extra RNG). Shrink must still be able to
        # walk grain down so the quality guard can fire.
        raw["grain"] = _remap_range(raw["grain"], preset.grain, shot_grain)
        work = replace(preset, grain=shot_grain)
        raw["noise_chroma"] = True
        # ffmpeg noise seed defaults to -1 (same pattern on every copy). Derive
        # from the variant seed — no extra RNG — so peers disagree at 576.
        raw["noise_seed"] = int(seed) & 0x7FFFFFFF

    # Fit the budget: shrink grain/unsharp/crf first so color shows.
    # crop_keep and rebuild_scale are unbudgeted fingerprints — strength must
    # not pull keep to 1.0 or rebuild to identity. Warp shrinks with look.
    spent = _spent_on(raw, work, _ENCODE_AXES | _LOOK_AXES)
    if spent > budget and spent > 0:
        look_spent = _spent_on(raw, work, _LOOK_AXES)
        leftover = budget - look_spent
        enc = _ENCODE_AXES
        if shot_grain is not None:
            # Uniqueness grain is the talking-head lever; don't collapse it to
            # shot.lo just because color/warp already spent the look budget.
            enc = _ENCODE_AXES - {"grain"}
        if leftover >= 0:
            enc_spent = _spent_on(raw, work, enc)
            if enc_spent > 0:
                _shrink_toward_calm(raw, work, enc, leftover / enc_spent)
        else:
            _shrink_toward_calm(raw, work, enc, 0.0)
            look_spent = _spent_on(raw, work, _LOOK_AXES)
            if look_spent > 0:
                _shrink_toward_calm(raw, work, _LOOK_AXES, budget / look_spent)

    if shot_grain is not None:
        cloud_r = chroma_cloud_range_for_shot(preset, shot, width, height)
        if cloud_r is not None:
            # Remap from the (possibly shrunk) grain — no extra RNG.
            raw["chroma_cloud"] = _remap_range(raw["grain"], shot_grain, cloud_r)
        dust_r = luma_dust_range_for_shot(preset, shot, width, height)
        if dust_r is not None:
            raw["luma_dust"] = _remap_range(raw["grain"], shot_grain, dust_r)

    # Fingerprint-only geometry axes: unbudgeted (never count toward distortion), drawn
    # independently of the shrink step above so a full-strength crop offset never eats
    # into the quality budget. 1080 x/y stay in a center band (zero-mean at 0.5).
    # Instagram 720 takes leftover from the top so burned-in words survive AND
    # vs-source bits can clear 24. trim_end_s reuses the preset's trim_s range.
    raw["crop_x_frac"] = rng.uniform(CROP_OFFSET_LO, CROP_OFFSET_HI)
    if keeps_bottom_captions(width, height):
        y_lo, y_hi = CROP_Y_KEEP_BOTTOM_LO, CROP_Y_KEEP_BOTTOM_HI
    else:
        y_lo, y_hi = CROP_OFFSET_LO, CROP_OFFSET_HI
    raw["crop_y_frac"] = rng.uniform(y_lo, y_hi)
    # Keyframed crop pan + handheld wander: separate RNG so trim_end_s /
    # resample_px / vignette / out_fps stay bit-identical.
    talking = shot == "talking_head"
    max_delta = CROP_DRIFT_MAX_TALKING_HEAD if talking else CROP_DRIFT_MAX_DEFAULT
    min_dx = CROP_TRAVEL_MIN_TALKING_HEAD if talking else CROP_TRAVEL_MIN_DEFAULT
    drift_rng = random.Random(int(seed) ^ _CROP_DRIFT_RNG_XOR)
    raw["crop_x_end_frac"] = ensure_crop_travel(
        raw["crop_x_frac"],
        drift_rng.uniform(CROP_OFFSET_LO, CROP_OFFSET_HI),
        CROP_OFFSET_LO,
        CROP_OFFSET_HI,
        min_dx,
        max_delta,
    )
    raw["crop_y_end_frac"] = clamp_crop_drift(
        raw["crop_y_frac"],
        drift_rng.uniform(y_lo, y_hi),
        y_lo,
        y_hi,
        max_delta,
    )
    if talking:
        amp_x_lo, amp_x_hi = CROP_HAND_AMP_X_TALKING
        amp_y_lo, amp_y_hi = CROP_HAND_AMP_Y_TALKING
    else:
        amp_x_lo, amp_x_hi = CROP_HAND_AMP_X_DEFAULT
        amp_y_lo, amp_y_hi = CROP_HAND_AMP_Y_DEFAULT
    raw["crop_hand_amp_x"] = drift_rng.uniform(amp_x_lo, amp_x_hi)
    raw["crop_hand_amp_y"] = drift_rng.uniform(amp_y_lo, amp_y_hi)
    raw["crop_hand_p1"] = drift_rng.uniform(CROP_HAND_P1[0], CROP_HAND_P1[1])
    raw["crop_hand_p2"] = drift_rng.uniform(
        raw["crop_hand_p1"] + 0.8, raw["crop_hand_p1"] + 3.4,
    )
    # 720 caption band is 0.10 wide: keep start/end ± amp inside 0.90–1.00.
    if keeps_bottom_captions(width, height):
        ay = raw["crop_hand_amp_y"]
        inner_lo = y_lo + ay
        inner_hi = y_hi - ay
        if inner_lo <= inner_hi:
            raw["crop_y_frac"] = min(max(raw["crop_y_frac"], inner_lo), inner_hi)
            raw["crop_y_end_frac"] = min(max(raw["crop_y_end_frac"], inner_lo), inner_hi)
    if x_slot is not None:
        # A caller that owns the whole pack hands each copy a slot instead of
        # letting this copy's own draw choose where it sits (see pack_x_slots).
        total = int(x_rank_of or 0)
        rank = int(x_slot)
        # x is a fraction of the crop slack, so the same fraction is fewer
        # pixels on a tight crop. Aim every copy at an even PIXEL offset and
        # pan a constant PIXEL distance, so the pitch is identical at every
        # gate instant whatever zoom the copy drew. Keep is a hill (wide at the
        # ends, tight in the middle) because the ends need the slack.
        width_px = float(width or 720)
        raw["crop_keep"] = _pack_keep_slot(rank, total)
        slack_px = max(1.0, width_px * (1.0 - raw["crop_keep"]))
        start_px = _pack_offset(rank, total, width_px)
        raw["crop_x_frac"] = min(
            PACK_BAND_HI, max(PACK_BAND_LO, 0.5 + start_px / slack_px)
        )
        pan_px = _pack_pan(total, width_px)
        raw["crop_x_end_frac"] = min(
            PACK_BAND_HI,
            max(PACK_BAND_LO, raw["crop_x_frac"] + pan_px / slack_px),
        )
        # Wander is drawn in fractions, so its pixel reach grows on a tight
        # window. Cap it at a pixel budget: the pitch already guarantees the
        # gap, the amp only has to stay smaller than it.
        raw["crop_hand_amp_x"] = min(
            raw["crop_hand_amp_x"],
            PACK_HAND_MAX_PX / slack_px,
        )
    if motion_off:
        # Static crop: filtergraph emits the plain crop string when end == start
        # and handheld amps are zero. Drawn after the RNG calls above on purpose.
        raw["crop_x_end_frac"] = raw["crop_x_frac"]
        raw["crop_y_end_frac"] = raw["crop_y_frac"]
        raw["crop_hand_amp_x"] = 0.0
        raw["crop_hand_amp_y"] = 0.0
    raw["trim_end_s"] = rng.uniform(preset.trim_s.lo, preset.trim_s.hi)
    raw["resample_px"] = rng.choice(RESAMPLE_PX_CHOICES)
    raw["resample_flags"] = rng.choice(RESAMPLE_FLAGS)
    if duration_s is not None:
        raw["trim_s"], raw["trim_end_s"] = clamp_trims(
            raw["trim_s"], raw["trim_end_s"], duration_s,
        )

    gop = rng.choice(preset.gop_choices)

    video = dict(raw)
    # Floor int axes toward their calm 'lo' end so the rounded value never exceeds its
    # budgeted share (keeps total_distortion(params) <= budget a hard guarantee).
    for name in _INT_AXES:
        video[name] = int(video[name])
    video["gop"] = gop
    extra = random.Random(int(seed) ^ _EXTRA_AXES_XOR)
    video["vignette"] = extra.uniform(preset.vignette.lo, preset.vignette.hi)
    video["out_fps"] = extra.choice(FPS_CHOICES)
    # A copy must not invent frames its source never had. Cap to the source rate
    # (+15 % rounds 24/25/30 onto themselves) while keeping the low choices so a
    # 60 fps source still gets copies at 24 and 30.
    try:
        src_fps = float(fps or 0.0)
    except (TypeError, ValueError):
        src_fps = 0.0
    if src_fps > 0:
        allowed = tuple(f for f in FPS_CHOICES if f <= src_fps + 0.01)
        if allowed and video["out_fps"] not in allowed:
            video["out_fps"] = extra.choice(allowed)
    ks_rng = random.Random(int(seed) ^ _KEYSTONE_RNG_XOR)
    mag = ks_rng.uniform(KEYSTONE_LO, KEYSTONE_HI)
    video["keystone_a"] = (-mag if ks_rng.random() < 0.5 else mag)

    # Audio mirrors the single speed factor. Voice-safe default: no pitch / EQ /
    # loudnorm (those make talking sound robotic). audio_uniqueness is the later
    # "audio trends" switch.
    if audio_uniqueness:
        eq_d, eq_lift, ln_lift, p_lift = _audio_size(preset, audio_motion)
        eq_gains = [rng.uniform(-eq_d, eq_d + eq_lift) for _ in range(preset.eq_bands)]
        # loudnorm targets are negative dB; a lift extends the louder (hi) end.
        loudnorm_i = rng.uniform(preset.loudnorm_i.lo, preset.loudnorm_i.hi + ln_lift)
        aac_kbps = int(round(rng.uniform(preset.aac_kbps.lo, preset.aac_kbps.hi)))
        if rubberband:
            p_d = min(0.0 - preset.pitch_pct.lo, preset.pitch_pct.hi - 0.0)
            pitch_pct = rng.uniform(-p_d, p_d + p_lift)
        else:
            pitch_pct = 0.0
        audio = {
            "speed": video["speed"],  # invariant 3: one speed factor on both streams
            "loudnorm_i": loudnorm_i,
            "eq_bands": preset.eq_bands,
            "eq_gains": eq_gains,
            "pitch_pct": pitch_pct,
            "aac_kbps": aac_kbps,
        }
    else:
        audio = {
            "speed": video["speed"],
            "loudnorm_i": None,
            "eq_bands": preset.eq_bands,
            "eq_gains": [0.0] * preset.eq_bands,
            "pitch_pct": 0.0,
            "aac_kbps": int(preset.aac_kbps.hi),
        }

    return {"video": video, "audio": audio, "seed": int(seed)}
