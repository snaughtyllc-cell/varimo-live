"""Phase 7. Orchestrator: probe -> per-variant (sample -> filtergraph -> render ->
quality guard -> record) -> write manifest. Tier-2 neural stages inserted when quality='hq'.

`run(config)` returns the Manifest object (the clean callable the Drive farm layer wraps).
"""
from __future__ import annotations

import inspect
import json
import os
import random
import shutil
import subprocess
import threading
from concurrent.futures import ThreadPoolExecutor

from . import autotune, look, quality, uniqueness
from .audiosig import classify_audio
from .copyid import normalize_mode
from .ffmpeg import has_rubberband, render_variant
from .manifest import Manifest, VariantRecord
from .platforms import fit_platform_to_source, resolve_platform
from .presets import get_preset
from .probe import probe
from .sampler import (
    BRIGHT_LEVELS,
    BRIGHT_PARITY,
    ROLL_BAND,
    TILT_BAND,
    alternate_sign,
    apply_rotate_safe,
    clamp_strength,
    derive_seed,
    disable_fast_pixel_ops,
    roll_sign,
    sample,
    spaced_down,
    release_tilt,
    separate_from_same_side,
    spaced_magnitude,
    pack_x_slots,
)
from .shot import classify_shot
from .variant_names import clip_filename

# TikFusion Smart Detector floor ≈ 18 bits. Fast vs-source *gate* is 24/64 (~38% UI)
# so a medium 20-pack stays on medium. Raising the gate to 32 escalated all 20.
# Gate 24/24 (~38% UI). 1080 talking-head medium *can* score ~35–42 bits
# (~55–65% UI) on a matching canvas (portrait 1080×1920 or landscape 1920×1080).
# Usable 720 Fast lands ~24–27 bits (~38–42%) when crop punches from the top —
# still a pass. Centered 0.92 keep on Instagram 720 scored 20 bits and never
# cleared; do not tell operators to re-upload 1080. AQMTp-class tight faces
# miss medium (~18 bits). Do not buy 24 with shade (lookaqmtp lava). Look-first
# (`look.py`) stills overlap uniqueness so Generate wait stays uniqueness-bound.
DEFAULT_UNIQUENESS_TARGET = uniqueness.DEFAULT_TARGET
# Wider ladder so medium can clear the vs-source gate before the one creative escalate.
DEFAULT_UNIQ_STRENGTHS = [1.0, 1.4, 1.8]
DEFAULT_MIN_BITS_VS_PEERS = uniqueness.MIN_PEER_BITS
# Canvas band and the minimum distance between two copies' scales. Size is the
# biggest fingerprint lever; a collision wastes it, so the draw is spaced.
JITTER_BAND = (0.72, 0.90)
JITTER_MIN_GAP = 0.02
# Overscan for the geometry separator. 6% covers the 0.03-0.055 warp's black
# corners with room to spare; the sharpen repays the resample loss.
# The crop after the warp is centred on the warp centre, so a centre pulled away
# from 0.5 spends overscan on that side. Drawing the two independently let the
# crop run off the picture and expose the lenscorrection fill as a black wedge
# (91x60 px in the bottom-right of the 2% review file). The warp centre is drawn
# first and the overscan is derived from its displacement, plus the lens pull.
GEO_WARP_CX_BAND = (0.30, 0.70)
GEO_WARP_CY_BAND = (0.26, 0.58)
# Rotation and keystone both fill a corner with black. Overscan used to cover
# only the warp, so a roll opened the top-right corner (Gemini, 2026-12-02) and
# the tilt ladder exposed corners at 4-6%. Cover is now derived from the tilt
# and roll as well; the coefficients are the rendered sweep's fitted slope plus
# a standing margin.
GEO_TILT_COVER = 0.60
GEO_ROT_COVER = 0.012
# Overscan floor at zero displacement. Below ~0.024 the lens pull itself shows
# black even with a centred crop (measured at 540x960 over the band).
GEO_EDGE_MARGIN = 0.024
# Fast daily packs: one medium encode, then escalate. Five-step bisection on a
# 720 talking-head that sits at 23 bits is how a Fast 20 hit executionTimeout.
FAST_TUNE_MAX_ITERS = 1
# Everyday tilt is sampled at 0.5–4%, top or bottom. A 15–17 miss (under the
# 18-bit weakest-position line, above the 15 hard floor) raises that same side
# through these magnitudes and stops at the first that clears 18. 6% is the cap.
# A miss restores the everyday tilt.
KEYSTONE_RAISE = (0.04, 0.06)


def _accepts(fn, name: str) -> bool:
    """True when a (possibly monkeypatched) callable takes keyword ``name``."""
    try:
        return name in inspect.signature(fn).parameters
    except (TypeError, ValueError):
        return False


def use_face_protect(quality_mode: str | None) -> bool:
    """Face crop-gating is HQ-only.

    Fast uniqueness is mostly crop. OpenCV Haar on a talking-head (≥15% face) sets
    ``crop_keep=1.0``, which is how a Fast pack lands ~22 bits (~35% UI) and
    escalates every file. Protect stays on for HQ so Real-ESRGAN does not punch
    into faces.
    """
    return str(quality_mode or "fast").strip().lower() == "hq"


def _apply_variant_policy(
    params: dict,
    vseed: int,
    index: int,
    preset,
    shot_kind: str | None,
    rotate_off: bool,
    config: dict,
) -> None:
    """Alternate tilt/roll signs and space tilt; optional US metadata. Mutates params.

    Adjacent copies get opposite tilt and opposite exposure; two-apart copies
    get an opposite roll and continue up the tilt rung; four-apart copies differ
    on all three. Measured 18-26 on every distance class on the rebuilt pack,
    where the old draw put a same-side twin at 13.
    """
    video = params["video"]
    allow_zero = abs(preset.rotate_deg.hi - preset.rotate_deg.lo) < 1e-12
    slot = (max(1, index) - 1) // 2
    parity = 1.0 if index % 2 else -1.0
    tilt = float(video.get("keystone_a") or 0.0)
    if tilt:
        # Keep the drawn magnitude and only nudge it when a same-side pair is too
        # close. Snapping all ten copies onto five fixed rungs threw away the
        # draw's entropy: a bake-off on 2026-12-02 put the rung pack at 6/10
        # shipping against 10/10 for the plain draw.
        video["keystone_a"] = alternate_sign(
            separate_from_same_side(tilt, index, lo=TILT_BAND[0], hi=TILT_BAND[1]),
            index,
        )
    # Exposure is the cheapest extra axis (1.5% = 9 bits) and the only one that
    # will not touch skin hue. It rides the TWO-apart cadence, not the tilt one.
    # Flipping it with tilt left copies two apart identical on exposure *and*
    # 0.5% apart on tilt, and the A/B on 2026-12-02 measured those pairs at
    # 13-14. On this cadence every same-side pair differs on exposure, while
    # adjacent pairs keep their 3.2%+ tilt gap.
    # One exposure level per copy on a side, on the same cadence as the tilt
    # lattice. Three levels repeated at six apart, where the tilt lattice and
    # the crop can also agree, which is how the third confirmation source
    # produced an 11-bit pair.
    video["brightness"] = round(BRIGHT_LEVELS[slot % len(BRIGHT_LEVELS)] * BRIGHT_PARITY * 0.75, 4)
    if rotate_off:
        video["rotate_deg"] = 0.0
    else:
        # apply_rotate_safe still owns the motion clamp; the roll rung walks the
        # band the opposite way to tilt so far-apart copies differ on both.
        rot = apply_rotate_safe(video["rotate_deg"], shot_kind, allow_zero=allow_zero)
        if allow_zero and abs(rot) < 1e-12:
            video["rotate_deg"] = 0.0
        else:
            video["rotate_deg"] = roll_sign(
                spaced_down(rot, index, lo=ROLL_BAND[0], hi=ROLL_BAND[1]),
                index,
            )
    if config.get("us_metadata"):
        params["us_metadata"] = True
        video["us_metadata_seed"] = int(vseed)


def _geo_overscan_base(params: dict, vseed: int, geo_on: bool) -> None:
    """Give every copy an overscan when the geometry separator can fire.

    The overscan used to be drawn only inside the peer-fail retry, so a copy that
    passed the peer gate first time carried none: its crop ran off the picture
    and the encoders left a 1px black line on the left, top and right edges
    (measured luma 0-1 against ~150 interior on a 12% rung). The retry redraws
    both the warp and the overscan from its own seed; this is the floor.
    """
    if not geo_on:
        return
    video = params["video"]
    if float(video.get("geo_overscan") or 0.0) > 0.0:
        return
    tilt = abs(float(video.get("keystone_a") or 0.0))
    roll = abs(float(video.get("rotate_deg") or 0.0))
    video["geo_overscan"] = round(
        GEO_EDGE_MARGIN + GEO_TILT_COVER * tilt + GEO_ROT_COVER * roll, 4
    )


def _ffmpeg_version() -> str:
    out = subprocess.run(["ffmpeg", "-version"], capture_output=True, text=True, check=False)
    line = out.stdout.splitlines()[0] if out.stdout else ""
    parts = line.split()
    return parts[2] if len(parts) >= 3 else "unknown"


def run(config: dict, *, on_event=None) -> Manifest:
    emit = on_event if on_event is not None else (lambda *a, **k: None)
    input_path = config["input"]
    count = config["count"]
    preset = get_preset(config["preset"])
    out_dir = config["out"]
    floor = config.get("quality_floor", 90.0)
    # Spatial-corruption floor. Calibrated on a real clip across BOTH upscale backends (GPU
    # smoke test, 2026-06-28): catastrophic garble (scrambled tiles) scores ~3-4, while clean
    # output scores ~33 (CUDA/PyTorch on a grainy variant) up to ~94 (clean roundtrip); ncnn
    # clean is 60+. 20 sits in that gap — catches the catastrophic tile-seam failure the eye
    # caught, without falsely rejecting clean CUDA output. (Single-clip calibration; a
    # backend-specific floor could restore sensitivity to subtler corruption later.)
    corruption_floor = config.get("corruption_floor", 20.0)
    max_regen = config.get("max_regen", 3)
    rotate_mode = config.get("rotate", "safe")
    rotate_off = rotate_mode == "never"
    dry_run = config.get("dry_run", False)
    jobs = max(1, config.get("jobs", 1))

    audio_uniqueness = bool(config.get("audio_uniqueness", False))
    if audio_uniqueness:
        rubberband = config.get("rubberband")
        if rubberband is None:
            rubberband = has_rubberband()
    else:
        rubberband = False
    config = {**config, "rubberband": rubberband, "audio_uniqueness": audio_uniqueness}
    # Source audio signature (0..3) widens the audio draws for music-heavy clips.
    # Classified once after probe so the per-variant RNG stays unchanged.
    audio_sig = {"audio_motion": 0}
    # Opt-out of Varimo's own crop drift + handheld (a downstream layer adds motion).
    motion_off = config.get("motion") == "off"

    # Uniqueness gate: try the light (config) preset at escalating strengths; if none
    # clears the target (and peer-bits floor), spend exactly one creative-escalate
    # attempt on the strong preset.
    uniqueness_target = config.get("uniqueness_target", DEFAULT_UNIQUENESS_TARGET)
    # off (default Fast) | record (score heads, SSIM gates) | gate (fused min).
    copyid_mode = normalize_mode(config.get("copyid"))
    allow_creative_escalate = config.get("allow_creative_escalate", True)
    uniq_strengths = config.get("uniq_strengths", list(DEFAULT_UNIQ_STRENGTHS))
    min_bits_vs_peers = config.get("min_bits_vs_peers", DEFAULT_MIN_BITS_VS_PEERS)
    # Fast is the daily pack: auto-tune on unless the caller opts out. HQ stays
    # one-pass (Real-ESRGAN) so bisection cannot blow the GPU time cap.
    auto_tune = config.get("auto_tune")
    if auto_tune is None:
        auto_tune = config.get("quality_mode", "fast") != "hq"
    look_first = bool(config.get("look_first"))
    if look_first:
        # One medium encode + stills. Visual test, not a uniqueness hunt.
        count = 1
        allow_creative_escalate = False
        auto_tune = False
        uniq_strengths = [1.0]

    master_seed = config.get("seed")
    if master_seed is None:
        master_seed = random.randrange(2 ** 32)

    # Same-batch diversity: earlier accepted variants in this source run (TikFusion
    # crossPasses / minBitsVsCopies). Shared across workers when jobs > 1.
    # Copies made earlier for this source (a top-up run) are peers too, so a new
    # copy must differ from those as well as from this run's.
    # (path, video-params). Params let SSIM align sample times through each
    # copy's own trim/speed instead of comparing different moments.
    kept_paths: list[dict] = [
        {"path": q, "video": None}
        for q in (config.get("peer_paths") or []) if os.path.exists(q)
    ]
    kept_lock = threading.Lock()

    # Tier 2 is lazy-imported and gated: hq requested AND the upscaler is actually usable.
    neural = None
    if config.get("quality_mode") == "hq":
        from .neural import upscale as neural
    hq = neural is not None and neural.available()

    src = probe(input_path)
    if audio_uniqueness and not dry_run:
        audio_sig = classify_audio(src.path, src.duration_s)
    platform = resolve_platform(
        config["platform"],
        getattr(src, "width", None),
        getattr(src, "height", None),
    )
    # Per-copy destination size: TikFusion's copies carry random canvas sizes; a
    # fixed canvas is a free match. Band 0.72–0.90 (TikFusion runs 0.56–0.75, but
    # below 0.70 the 760-px floor collapses draws onto one size and softens faces).
    jitter_on = bool(config.get("canvas_jitter", False))
    if not hq and jitter_on:
        def _canvas_for(vseed: int):
            # Own RNG per seed: thread order must not change a copy's size.
            j = random.Random(int(vseed) ^ 0xCA11A5).uniform(*JITTER_BAND)
            return fit_platform_to_source(platform, src.width, src.height, jitter=j)

    def _spaced_jitter(seeds: list[int]) -> dict[int, float]:
        """Draw copy scales with a minimum gap so two copies never share a size.

        A plain uniform draw over the 0.18 band put copies 3 and 6 on the same
        786x1396 (the 20-bit worst pair of the 2026-12-01 run). Size is the
        strongest lever we have, so an exact collision throws it away.
        """
        rng = random.Random(int(master_seed or 0) ^ 0x5CA1AB1E)
        band = JITTER_BAND[1] - JITTER_BAND[0]
        slot_w = band / max(1, count - 1)
        keep = min(JITTER_MIN_GAP, slot_w * 0.9)
        picks: dict[int, float] = {}
        used: list[float] = []
        for seed in seeds:
            own = random.Random(int(seed) ^ 0xCA11A5)
            best, best_gap = None, -1.0
            for _ in range(24):
                cand = own.uniform(*JITTER_BAND) + rng.uniform(-slot_w * 0.18, slot_w * 0.18)
                cand = min(JITTER_BAND[1], max(JITTER_BAND[0], cand))
                gap = min((abs(cand - u) for u in used), default=9.0)
                if gap > best_gap:
                    best, best_gap = cand, gap
                if gap >= keep:
                    break
            picks[seed] = best if best is not None else own.uniform(*JITTER_BAND)
            used.append(picks[seed])
        return picks

    jitter_picks: dict[int, float] = {}
    # Fast without jitter: keep old no-upscale fit. HQ always targets the canvas.
    if not hq and not jitter_on:
        platform = fit_platform_to_source(platform, src.width, src.height)
    if not hq and jitter_on and count > 1:
        jitter_picks = _spaced_jitter([derive_seed(master_seed, i) for i in range(1, count + 1)])

    def _canvas_for_seed(vseed: int):
        j = jitter_picks.get(int(vseed))
        if j is None:
            return _canvas_for(vseed)
        return fit_platform_to_source(platform, src.width, src.height, jitter=j)

    shot_info = classify_shot(src.path, src.duration_s)
    shot_kind = shot_info.get("kind")
    # Talking-head copies of a still face used to be exempt from the peer floor:
    # escalating to strong tightened crop into 0.78 (the face-zoom we banned) and still
    # failed. Real-library audit (2026-11-30): 132 of 601 copies shipped ok under the 24
    # peer floor, and the floor never rejected. Two configs now exist.
    #
    # enforce (stylelab / new work): a sub-floor peer copy is re-rolled, then gets ONE
    # fixed-crop strong attempt (crop_keep=0.78, x/y pinned) before the ship floor. This is
    # what actually separates copies; the cap is explicit so it is not a general face-zoom.
    # legacy: old demo behaviour, talking head exempt, peer only recorded.
    peer_enforce = str(config.get("peer_gate", "enforce")).strip().lower() == "enforce"
    # Peer-fail retries separate with a low-opacity pixel mix instead of a face-zoom.
    geo_on = bool(config.get("geo_separator", True))
    peer_gate = peer_enforce or shot_kind != "talking_head"

    def _name(vseed: int) -> str:
        return clip_filename(vseed)

    run_meta = {
        "master_seed": master_seed,
        "preset": preset.name,
        "platform": platform.name,
        "canvas": (
            [platform.width, platform.height]
            if platform.width and platform.height else None
        ),
        "canvas_jitter": bool(jitter_on and not hq),
        "canvas_band": [0.72, 0.90] if (jitter_on and not hq) else None,
        "quality_mode": config.get("quality_mode", "fast"),
        "auto_tune": bool(auto_tune),
        "rubberband": bool(rubberband),
        "audio_uniqueness": bool(audio_uniqueness),
        "audio_signature": audio_sig,
        "protect": False,
        "count": count,
        "shot": shot_info,
        "quality_floor": {"metric": "vmaf", "value": floor},
        "ffmpeg_version": _ffmpeg_version(),
        "copyid": copyid_mode,
    }

    # One x slot per copy for the whole pack, so the ten windows fan out instead
    # of crossing (the per-copy draw cannot see the other nine).
    x_slots = pack_x_slots(master_seed, count)

    def _prep(i: int):
        vseed = derive_seed(master_seed, i)
        fname = _name(vseed)
        return vseed, fname, os.path.join(out_dir, fname)

    # --dry-run: print the plan + commands, render nothing, write nothing.
    if dry_run:
        from .neural import protect
        records = []
        for i in range(1, count + 1):
            vseed, fname, path = _prep(i)
            params = sample(
                preset, vseed, rubberband=rubberband, duration_s=src.duration_s,
                shot=shot_kind, width=src.width, height=src.height,
                audio_uniqueness=audio_uniqueness, motion_off=motion_off,
                audio_motion=audio_sig["audio_motion"], fps=getattr(src, "fps", None),
                x_slot=x_slots.get(i), x_rank_of=count,
            )
            if use_face_protect(config.get("quality_mode")):
                params = protect.apply_to_params(params)
            _geo_overscan_base(params, vseed, geo_on)
            _apply_variant_policy(params, vseed, i, preset, shot_kind, rotate_off, config)
            vplatform = _canvas_for_seed(vseed) if (jitter_on and not hq) else platform
            if hq:
                params = disable_fast_pixel_ops(params)
            _, cmd = render_variant(src, params, vplatform, path, dry_run=True)
            print(f"[{i}/{count}] {fname}\n  {cmd}")
            records.append(VariantRecord(index=i, filename=fname, seed=vseed,
                                         params=params, ffmpeg_cmd=cmd, status="dry-run"))
        return Manifest(source=src.to_dict(), run=run_meta, variants=records)

    os.makedirs(out_dir, exist_ok=True)
    protect_frame = None
    from .neural import protect as protect_mod
    if use_face_protect(config.get("quality_mode")) and protect_mod.available():
        protect_frame = protect_mod.grab_mid_frame(src.path, src.duration_s, out_dir)
    run_meta["protect"] = protect_frame is not None

    if copyid_mode != "off":
        def _prefetch_src_audio() -> None:
            try:
                from .copyid.chromaprint import prefetch
                prefetch(src.path)
            except (OSError, subprocess.CalledProcessError, ValueError, TypeError):
                return
        threading.Thread(
            target=_prefetch_src_audio, name="copyid-prefetch", daemon=True,
        ).start()

    def _render_one(i: int) -> VariantRecord:
        token = config.get("cancel_token")
        if token is not None and token.is_set():
            from .server.cancel import JobCancelled
            raise JobCancelled()
        vseed, fname, path = _prep(i)
        attempt_no = -1  # bumped to 0 on first render, +1 on each re-roll
        last_strength = clamp_strength(uniq_strengths[0] if uniq_strengths else 1.0)

        def attempt(strength: float, use_preset, *, gate_quality: bool = True) -> dict:
            nonlocal attempt_no, last_strength
            attempt_no += 1
            # Record the EFFECTIVE strength (post-clamp) — the value `sample` actually
            # applies — not the raw ladder/falloff value, which can differ once clamped.
            effective_strength = clamp_strength(strength)
            last_strength = effective_strength
            emit("rendering", index=i, attempt=attempt_no)
            params = sample(
                use_preset, vseed, strength=effective_strength, rubberband=rubberband,
                duration_s=src.duration_s, shot=shot_kind,
                width=src.width, height=src.height,
                audio_uniqueness=audio_uniqueness, motion_off=motion_off,
                audio_motion=audio_sig["audio_motion"], fps=getattr(src, "fps", None),
                x_slot=x_slots.get(i), x_rank_of=count,
            )
            if protect_frame is not None:
                from .neural import protect
                params = protect.apply_to_params(params, frame_path=protect_frame)
            _geo_overscan_base(params, vseed, geo_on)
            _apply_variant_policy(params, vseed, i, use_preset, shot_kind, rotate_off, config)
            vplatform = _canvas_for_seed(vseed) if (jitter_on and not hq) else platform
            if hq:
                params = disable_fast_pixel_ops(params)
            if hq:
                _, cmd, nops = neural.upscale_clip(src, params, path, platform=platform)
            else:
                _, cmd = render_variant(src, params, vplatform, path)
                nops = []
            if not gate_quality:
                # Uniqueness miss will discard this encode. Do not pay VMAF on it.
                return {
                    "vmaf": None, "histogram_ok": True, "passed": True,
                    "params": params, "cmd": cmd, "neural_ops": nops,
                    "regen_count": 0,
                }
            qr = path + ".qr.mp4"
            quality.quality_render(src, params, qr)
            emit("checking", index=i)
            g = quality.passes_guard(src.path, path, qr, floor=floor)
            for tmp in (qr, qr + ".vmaf.json"):
                if os.path.exists(tmp):
                    os.remove(tmp)
            return {**g, "params": params, "cmd": cmd, "neural_ops": nops}

        def regen(use_preset, start_strength) -> dict:
            return quality.regen_until_pass(
                lambda s: attempt(s, use_preset), max_regen=max_regen, strength=start_strength,
                on_regen=lambda n, mx: emit("rerolling", index=i, attempt=n, max_attempts=mx),
            )

        def _emit_looking() -> None:
            emit(
                "looking", index=i, filename=fname,
                look_status=look_info.get("look_status"),
                look_mae=look_info.get("look_mae"),
                look_mae_max=look_info.get("look_mae_max"),
                look_src=look_info.get("look_src"),
                look_var=look_info.get("look_var"),
            )

        def _write_look_stills() -> dict:
            try:
                return look.write_look_stills(src.path, path, out_dir, i)
            except (OSError, ValueError, subprocess.CalledProcessError):
                return {}

        def _score_uniqueness_now(video: dict | None = None) -> dict:
            # Extra kwargs only when enabled so existing test fakes stay valid.
            # record: SSIM only on this thread (Generate wait). Chromaprint
            # attaches after uniqueness on the kept file. gate still fuses here.
            extra: dict = {}
            if copyid_mode == "gate":
                extra = {"copyid": "gate"}
            elif copyid_mode == "record":
                extra = {"copyid": "record", "attach_heads": False}
            if video is not None and _accepts(uniqueness.score_uniqueness, "variant_params"):
                extra = {**extra, "variant_params": {"video": video}}
            scored = uniqueness.score_uniqueness(
                src.path, path, target=uniqueness_target, **extra,
            )
            return _apply_peer_status(scored, _peer_bits(path, video))

        def _look_then_uniqueness(video: dict | None = None) -> dict:
            """Stills on the card first. Uniqueness work starts immediately.

            Two 360px JPEGs overlap SSIM so Generate wait stays uniqueness-bound.
            Coarse MAE runs *after* uniqueness — overlapping it with 8-wide SSIM
            on Fast contended the CPU and stretched the uniqueness phase.
            ``record`` Chromaprint also waits until the kept file (after MAE) so
            autotune attempts do not decode audio N times. ``gate`` still fuses
            inside ``score_uniqueness``.
            Auto-tune calls this before assigning outer ``r`` — pass ``video=``
            from the attempt so crop/trim MAE aligns.
            """
            nonlocal look_info
            look_video = video
            if look_video is None and r is not None:
                look_video = (r.get("params") or {}).get("video")
            with ThreadPoolExecutor(max_workers=1) as look_ex:
                uniq_f = look_ex.submit(_score_uniqueness_now, look_video)
                look_info = {**look_info, **_write_look_stills()}
                _emit_looking()
                emit("uniqueness", index=i)
                scored = uniq_f.result()
            look_info = {
                **look_info,
                **look.score_look(src.path, path, video=look_video),
            }
            return scored

        def _snapshot_medium() -> dict:
            """Keep the look-ok medium file so a blotchy escalate can roll back."""
            snap = path + ".look_medium.mp4"
            shutil.copy2(path, snap)
            return {
                "path": snap,
                "look": dict(look_info),
                "u": dict(u),
                "r": dict(r) if r is not None else None,
                "preset_used": preset_used,
            }

        def _restore_medium_if_look_fail(snap: dict) -> None:
            """Escalate is uniqueness-only. Look fail keeps the medium encode."""
            nonlocal look_info, u, r, preset_used, escalated
            if look_info.get("look_status") != "fail":
                if os.path.isfile(snap["path"]):
                    os.remove(snap["path"])
                return
            os.replace(snap["path"], path)
            look_info = snap["look"]
            u = snap["u"]
            r = snap["r"]
            if not keystone_escalated:
                release_tilt(i)
            preset_used = snap["preset_used"]
            release_tilt(i)
            escalated = False
            look_info = {**look_info, **_write_look_stills()}
            _emit_looking()

        def _try_keystone_ladder() -> None:
            """Raise a 19–23 miss toward 6% on the same side. Stop on 24.

            The everyday file already has a 0.5–4% top or bottom tilt. This only
            increases that magnitude. Look fail, or a rung that still misses,
            puts the everyday tilt back.
            """
            nonlocal r, u, look_info, keystone_escalated
            bits = u.get("bits")
            if r is None or bits is None or not (
                uniqueness.FLOOR_BITS <= int(bits) < uniqueness.TARGET_BITS
            ):
                return
            if look_info.get("look_status") == "fail":
                return
            snap = _snapshot_medium()
            base_params = r["params"]
            current = float((base_params.get("video") or {}).get("keystone_a") or 0.0)
            sign = -1.0 if current < 0 else 1.0
            raised = False
            for mag in KEYSTONE_RAISE:
                if mag <= abs(current) + 1e-6:
                    continue
                raised = True
                video = dict(base_params.get("video") or {})
                # KEYSTONE_RAISE endpoints sit on the same-side lattice (0.04 is
                # its top rung), so a raise can land exactly on a same-side copy.
                # Re-place it through the separator at the raised magnitude.
                video["keystone_a"] = sign * separate_from_same_side(
                    mag, i, lo=TILT_BAND[0], hi=max(TILT_BAND[1], mag),
                )
                params = {**base_params, "video": video}
                emit("rendering", index=i, attempt=attempt_no)
                _, cmd = render_variant(src, params, platform, path)
                r = {**r, "params": params, "cmd": cmd, "vmaf": None, "passed": True}
                u = _look_then_uniqueness()
                if look_info.get("look_status") == "fail":
                    _restore_medium_if_look_fail(snap)
                    return
                got = u.get("bits")
                if (
                    got is not None
                    and uniqueness.status_for_bits(int(got), target=uniqueness_target) == "ok"
                ):
                    keystone_escalated = True
                    if os.path.isfile(snap["path"]):
                        os.remove(snap["path"])
                    return
            if not raised:
                if os.path.isfile(snap["path"]):
                    os.remove(snap["path"])
                return
            os.replace(snap["path"], path)
            look_info = snap["look"]
            u = snap["u"]
            r = snap["r"]

        def _try_peer_strong() -> None:
            """One last attempt for a copy that is unique vs source but twins a peer.

            Strong at the usual 0.88–0.93 does not move a still face enough (the
            face-zoom lesson was about *unbudgeted* 0.72). This is exactly one
            pinned 0.78 crop: same face framing, no drift, no handheld. Look fail
            restores the ordinary file. Never escalates beyond one attempt.
            """
            nonlocal r, u, look_info, preset_used, escalated, peer_fixed
            if not peer_enforce or peer_fixed or r is None:
                return
            peer_min = u.get("min_bits_vs_peers")
            if peer_min is None or peer_min >= min_bits_vs_peers:
                return
            if look_info.get("look_status") == "fail":
                return
            snap = path + ".peer_before.mp4"
            shutil.copy2(path, snap)
            prev = dict(u)
            prev_r = r
            prev_look = dict(look_info)
            prev_preset = preset_used
            emit("escalating", index=i)
            strong = get_preset("strong")
            params = sample(
                strong, vseed, rubberband=rubberband, duration_s=src.duration_s,
                shot=shot_kind, width=src.width, height=src.height,
                audio_uniqueness=audio_uniqueness, motion_off=motion_off,
                audio_motion=audio_sig["audio_motion"], fps=getattr(src, "fps", None),
                x_slot=x_slots.get(i), x_rank_of=count,
            )
            video = dict(params.get("video") or {})
            # A twin copy is fixed geometrically, not by another push-in: keep the
            # original crop framing so the face does not change size. The separator
            # is an overscan + warp + sharpen pass below. (0.78 face-zoom kept the
            # face bigger than the source; it is still used when that is off.)
            if not geo_on:
                video["crop_keep"] = (
                    0.78 if shot_kind == "talking_head"
                    else min(0.84, float(video.get("crop_keep") or 0.84))
                )
                video["crop_x_end_frac"] = video.get("crop_x_frac", 0.5)
                video["crop_y_end_frac"] = video.get("crop_y_frac", 0.5)
                video["crop_hand_amp_x"] = 0.0
                video["crop_hand_amp_y"] = 0.0
            else:
                prng = random.Random(int(vseed) ^ 0x9E7C1E)
                # Geometry, not a pixel plate: overscan + off-centre warp, then
                # crop the overscan back, plus a sharpen to cover the resample.
                # Gemini and Opus both ranked this over the block versions.
                # 0.030 is the mild strength both reviewers passed the corner
                # and face checks at; 0.045 is the 9% rung they approved.
                warp_k1 = round(prng.uniform(0.030, 0.045), 4)
                warp_cx = round(prng.uniform(*GEO_WARP_CX_BAND), 3)
                warp_cy = round(prng.uniform(*GEO_WARP_CY_BAND), 3)
                # Lens pull scales with k1 and with displacement from centre.
                # Coefficients fitted to a rendered sweep; every corner of the
                # band (k 0.030/0.045 x cx 0.30/0.70 x cy 0.26/0.58) cleared.
                reach = max(abs(warp_cx - 0.5) * 2, abs(warp_cy - 0.5) * 2)
                video["geo_overscan"] = round(
                    GEO_EDGE_MARGIN + warp_k1 * (0.67 + 1.5 * reach), 4
                )
                video["warp_k1"] = warp_k1
                video["warp_cx"] = warp_cx
                video["warp_cy"] = warp_cy
                video["unsharp"] = round(prng.uniform(0.7, 0.95), 2)
                video["crop_hand_amp_x"] = 0.0
                video["crop_hand_amp_y"] = 0.0
            params = {**params, "video": video}
            _apply_variant_policy(params, vseed, i, strong, shot_kind, rotate_off, config)
            # The policy just re-signed and re-spaced tilt/roll, so cover the
            # overscan from the final values, not the pre-policy draw.
            if geo_on:
                video = params["video"]
                video["geo_overscan"] = round(
                    float(video["geo_overscan"])
                    + GEO_TILT_COVER * abs(float(video.get("keystone_a") or 0.0))
                    + GEO_ROT_COVER * abs(float(video.get("rotate_deg") or 0.0)),
                    4,
                )
            peer_fixed = True
            preset_used = strong.name
            escalated = True
            if protect_frame is not None:
                from .neural import protect
                params = protect.apply_to_params(params, frame_path=protect_frame)
            vplatform = _canvas_for_seed(vseed) if (jitter_on and not hq) else platform
            if hq:
                _, cmd, nops = neural.upscale_clip(src, params, path, platform=platform)
            else:
                _, cmd = render_variant(src, params, vplatform, path)
                nops = []
            r = {**r, "params": params, "cmd": cmd, "neural_ops": nops,
                 "vmaf": None, "passed": True}
            u = _look_then_uniqueness()
            if look_info.get("look_status") == "fail":
                os.replace(snap, path)
                u = prev
                r = prev_r
                look_info = prev_look
                preset_used = prev_preset
                escalated = prev_preset != preset.name
                look_info = {**look_info, **_write_look_stills()}
                _emit_looking()
                return
            if os.path.isfile(snap):
                os.remove(snap)

        def _peer_bits(variant_path: str, video: dict | None = None) -> int | None:
            """Lowest SSIM bits vs earlier kept variants; None if no peers yet.

            Talking-head under ``peer_gate="legacy"`` skips this (still-face
            copies land ~13 bits even at strong). ``enforce`` compares every shot.
            """
            if not peer_gate:
                return None
            with kept_lock:
                peers = list(kept_paths)
            if not peers:
                return None
            scores: list[int] = []
            mine = {"video": video} if video is not None else None
            aligned = _accepts(uniqueness.bits_vs, "params_a")
            for peer in peers:
                kw = (
                    {"params_a": mine, "params_b": {"video": peer["video"]}}
                    if aligned and peer.get("video") else {}
                )
                try:
                    scores.append(uniqueness.bits_vs(variant_path, peer["path"], **kw))
                except (OSError, subprocess.CalledProcessError, ValueError, TypeError):
                    continue
            return min(scores) if scores else None

        def _gate_ok(u_score: dict, peer_min: int | None) -> bool:
            """Pass when source uniqueness clears (or unknown) AND peers clear min bits."""
            if peer_gate and peer_min is not None and peer_min < min_bits_vs_peers:
                return False
            return u_score["uniqueness_status"] in ("ok", "unknown")

        def _apply_peer_status(u_score: dict, peer_min: int | None) -> dict:
            """Record peer distance; demote ok → below_target when peers are too close."""
            out = dict(u_score)
            out["min_bits_vs_peers"] = peer_min
            if (
                peer_gate
                and peer_min is not None
                and peer_min < min_bits_vs_peers
                and out.get("uniqueness_status") == "ok"
            ):
                out["uniqueness_status"] = "below_target"
            return out

        # Uniqueness gate: light preset at rising strengths, quality regen inside each
        # attempt as before. Source bits AND same-batch peer bits must clear. If none
        # clears, spend one creative escalate at the strong preset (still quality-gated)
        # and only then apply the 19-bit ship floor. 19–23 on the *first* pass is
        # still a miss — escalate. After the hunt, 19–23 ships as below_target;
        # under 19 is uniqueness_fail. Never fake a 24-bit score.
        preset_used = preset.name
        escalated = False
        keystone_escalated = False
        peer_fixed = False
        r = None
        u = {
            "uniqueness": None, "uniqueness_status": "unknown",
            "uniqueness_metric": None, "uniqueness_target": uniqueness_target,
            "bits": None, "min_bits_vs_peers": None,
        }
        look_info: dict = {
            "look_status": "unknown", "look_mae": None, "look_mae_max": None,
            "look_src": None, "look_var": None,
        }
        prev_effective = None
        if auto_tune:
            def _quality_on_current(params) -> dict:
                qr = path + ".qr.mp4"
                quality.quality_render(src, params, qr)
                emit("checking", index=i)
                g = quality.passes_guard(src.path, path, qr, floor=floor)
                for tmp in (qr, qr + ".vmaf.json"):
                    if os.path.exists(tmp):
                        os.remove(tmp)
                return g

            def _tune_attempt(strength: float) -> dict:
                r_try = attempt(strength, preset, gate_quality=False)
                u_try = _look_then_uniqueness(
                    video=(r_try.get("params") or {}).get("video"),
                )
                peer_min = u_try.get("min_bits_vs_peers")
                peer_ok = (
                    (not peer_gate)
                    or peer_min is None
                    or peer_min >= min_bits_vs_peers
                )
                uniq_ok = (
                    u_try.get("uniqueness") is not None
                    and u_try["uniqueness"] >= uniqueness_target
                    and peer_ok
                )
                if uniq_ok:
                    g = _quality_on_current(r_try["params"])
                    if not g["passed"]:
                        r_try = regen(preset, strength)
                    else:
                        r_try = {**r_try, **g, "regen_count": 0}
                # Quality `passed` is VMAF/histogram only. Peer miss is too-similar
                # (search stronger), not too-strong (search milder).
                quality_run = r_try.get("vmaf") is not None
                return {
                    **r_try,
                    **u_try,
                    "quality_passed": bool(r_try.get("passed")) and quality_run,
                    "passed": r_try["passed"],
                    "peer_ok": peer_ok,
                    "uniqueness": u_try["uniqueness"],
                }

            tuned = autotune.tune(
                _tune_attempt, target=uniqueness_target, stop_on_clear=True,
                max_iters=FAST_TUNE_MAX_ITERS,
            )
            r = {
                "params": tuned["params"],
                "cmd": tuned["cmd"],
                "neural_ops": tuned["neural_ops"],
                "vmaf": tuned["vmaf"],
                "histogram_ok": tuned["histogram_ok"],
                "regen_count": tuned["regen_count"],
                "passed": tuned["quality_passed"],
            }
            u = {
                "uniqueness": tuned["uniqueness"],
                "uniqueness_status": tuned["uniqueness_status"],
                "uniqueness_metric": tuned["uniqueness_metric"],
                "uniqueness_target": tuned["uniqueness_target"],
                "bits": tuned.get("bits"),
                "min_bits_vs_peers": tuned.get("min_bits_vs_peers"),
                # Fast auto_tune used to drop these — lab pack 3d4fae98ca77
                # ran copyid=record and still wrote quality.heads=null.
                "heads": tuned.get("heads"),
                "copyid_mode": tuned.get("copyid_mode"),
                "fused_from": tuned.get("fused_from"),
            }
            cleared = (
                tuned.get("quality_passed")
                and tuned.get("uniqueness") is not None
                and tuned["uniqueness"] >= uniqueness_target
                and tuned.get("peer_ok", True)
            )
            if not cleared and allow_creative_escalate:
                _try_keystone_ladder()
                cleared = (
                    bool(r and r.get("passed"))
                    and u.get("uniqueness") is not None
                    and u["uniqueness"] >= uniqueness_target
                    and u.get("uniqueness_status") == "ok"
                )
            if (
                not cleared and allow_creative_escalate
                and look_info.get("look_status") != "fail"
            ):
                snap = _snapshot_medium()
                emit("escalating", index=i)
                strong = get_preset("strong")
                r = regen(strong, 1.0)
                u = _look_then_uniqueness()
                preset_used = strong.name
                escalated = True
                _restore_medium_if_look_fail(snap)
        else:
            for strength in uniq_strengths:
                # Belt-and-suspenders: if two ladder rungs clamp to the same effective
                # strength, the second render would be byte-for-byte identical spend —
                # skip it rather than pay for a duplicate render.
                effective = clamp_strength(strength)
                if r is not None and effective == prev_effective:
                    continue
                prev_effective = effective
                r = regen(preset, strength)
                u = _look_then_uniqueness()
                if r["passed"] and _gate_ok(u, u.get("min_bits_vs_peers")):
                    break
            else:
                if allow_creative_escalate:
                    _try_keystone_ladder()
                if r is not None and r["passed"] and _gate_ok(u, u.get("min_bits_vs_peers")):
                    pass
                elif (
                    allow_creative_escalate
                    and look_info.get("look_status") != "fail"
                ):
                    snap = _snapshot_medium()
                    emit("escalating", index=i)
                    strong = get_preset("strong")
                    r = regen(strong, 1.0)
                    u = _look_then_uniqueness()
                    preset_used = strong.name
                    escalated = True
                    _restore_medium_if_look_fail(snap)

        if (
            peer_enforce
            and allow_creative_escalate
            and u.get("min_bits_vs_peers") is not None
            and u["min_bits_vs_peers"] < min_bits_vs_peers
        ):
            _try_peer_strong()

        # record: fingerprint the kept file once, after SSIM/MAE. Do not pay
        # Chromaprint on every autotune attempt. gate already fused above.
        if copyid_mode == "record" and not u.get("heads"):
            u = uniqueness.attach_copyid_heads(
                u, src.path, path, copyid="record",
            )

        if r is not None and r.get("vmaf") is None:
            qr = path + ".qr.mp4"
            quality.quality_render(src, r["params"], qr)
            emit("checking", index=i)
            g = quality.passes_guard(src.path, path, qr, floor=floor)
            for tmp in (qr, qr + ".vmaf.json"):
                if os.path.exists(tmp):
                    os.remove(tmp)
            r = {**r, **g, "regen_count": r.get("regen_count") or 0}

        info = probe(path)

        # Spatial-corruption guard: only tier-2 (upscaled) output can tile-seam; tier-1 is
        # N/A (None). A corrupt upscale is flagged here so the farm refuses to upload it —
        # the histogram+VMAF guard above cannot see this failure mode.
        spatial_vmaf = None
        spatial_ok = None
        if r["neural_ops"] and "spatial_vmaf" in r["neural_ops"][0]:
            spatial_vmaf = r["neural_ops"][0]["spatial_vmaf"]
            spatial_ok = spatial_vmaf >= corruption_floor

        peer_min = u.get("min_bits_vs_peers")
        peer_miss = (
            peer_enforce and peer_min is not None and peer_min < min_bits_vs_peers
        )
        if spatial_ok is False:
            status = "corrupt"
        elif peer_miss:
            # Source distance can pass while the copy still twins an earlier copy.
            # Never label that ok; the farm/harvest counts ok as delivered.
            u["uniqueness_status"] = "peer_below_target"
            status = "peer_fail"
        elif uniqueness.status_for_profile(
            u.get("bits"), u.get("mean_bits"), target=uniqueness_target,
        ) == "below_floor":
            # Missed 24 after the hunt, and missed the 19-bit / 30% post-escalate
            # ship floor. Do not count this as a delivered ok file.
            u["uniqueness_status"] = "below_floor"
            status = "uniqueness_fail"
        elif r["passed"]:
            status = "ok"
        else:
            status = "best_effort"

        quality_info = {
            "vmaf": round(r["vmaf"], 2), "histogram_ok": r["histogram_ok"],
            "regen_count": r["regen_count"], "passed": r["passed"],
            "spatial_vmaf": spatial_vmaf, "spatial_ok": spatial_ok,
            "width": info.width, "height": info.height,
            "bits": u.get("bits"),
            "mean_bits": u.get("mean_bits"),
            "bits_by_pos": u.get("bits_by_pos"),
            "min_bits_vs_peers": u.get("min_bits_vs_peers"),
            "look_status": look_info.get("look_status"),
            "look_mae": look_info.get("look_mae"),
            "look_mae_max": look_info.get("look_mae_max"),
            "heads": u.get("heads"),
            "keystone_a": ((r.get("params") or {}).get("video") or {}).get("keystone_a"),
            "keystone_escalated": bool(
                keystone_escalated and ((r.get("params") or {}).get("video") or {}).get("keystone_a")
            ),
        }
        # Accept into the peer set only when we ship a usable file.
        if status not in ("corrupt", "uniqueness_fail", "peer_fail") and os.path.exists(path):
            with kept_lock:
                kept_paths.append({"path": path, "video": (r.get("params") or {}).get("video")})

        emit(
            "done", index=i, status=status, quality=quality_info, filename=fname,
            uniqueness=u["uniqueness"], uniqueness_status=u["uniqueness_status"],
            uniqueness_metric=u["uniqueness_metric"], uniqueness_target=u["uniqueness_target"],
            escalated=escalated, preset_used=preset_used, strength_final=last_strength,
            look_status=look_info.get("look_status"),
            look_mae=look_info.get("look_mae"),
            look_src=look_info.get("look_src"),
            look_var=look_info.get("look_var"),
        )

        return VariantRecord(
            index=i, filename=fname, seed=vseed, params=r["params"], ffmpeg_cmd=r["cmd"],
            tier=2 if r["neural_ops"] else 1, neural_ops=r["neural_ops"],
            quality=quality_info,
            output_sha256=info.sha256, duration_s=info.duration_s,
            status=status,
            uniqueness=u["uniqueness"], uniqueness_status=u["uniqueness_status"],
            uniqueness_metric=u["uniqueness_metric"], uniqueness_target=u["uniqueness_target"],
            preset_used=preset_used, strength_final=last_strength, escalated=escalated,
            look_status=look_info.get("look_status"),
            look_mae=look_info.get("look_mae"),
            look_src=look_info.get("look_src"),
            look_var=look_info.get("look_var"),
        )

    indices = range(1, count + 1)
    if jobs > 1:
        with ThreadPoolExecutor(max_workers=jobs) as ex:
            records = list(ex.map(_render_one, indices))
    else:
        records = [_render_one(i) for i in indices]
    records.sort(key=lambda r: r.index)

    manifest = Manifest(source=src.to_dict(), run=run_meta, variants=records)
    manifest.write(os.path.join(out_dir, "manifest.json"))
    # Per-copy sidecar so a finished file keeps its recipe even when the work
    # dir is cleaned up (the copy01/copy05 twin took a seed hunt to recover).
    # A peer_fail keeps its file on disk, so it needs the recipe most of all;
    # only a corrupt render has nothing worth recording.
    for rec in records:
        if rec.status == "corrupt":
            continue
        side = os.path.join(out_dir, os.path.splitext(rec.filename)[0] + ".params.json")
        with open(side, "w") as f:
            json.dump(
                {
                    "index": rec.index,
                    "seed": rec.seed,
                    "preset": rec.preset_used,
                    "video": rec.params.get("video"),
                    "audio": rec.params.get("audio"),
                },
                f,
                indent=1,
            )
    return manifest
