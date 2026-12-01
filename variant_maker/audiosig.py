"""Cheap source-audio signature so the audio fingerprint scales with the source.

A talking head needs tiny audio moves; a lip-sync-relevant pitch shift is what makes it
sound wrong. A music bed or a cut-heavy montage takes much more without anyone noticing.
This estimates which one it is from three decode-only measures and returns 0..3.

Never raises: a missing/silent/undecodable track is signature 0 (speech-safe), because
the cost of guessing "music" on a talking head is a robotic voice.
"""
from __future__ import annotations

import re
import subprocess

SCENE_CUTS_PER_MIN = 20.0   # a cut roughly every 3 s already means montage, not one take
VOICE_BAND_FLUX = 0.55      # lip-smacking / consonants dominate a talking-head band
LEVEL_SWING_LU = 4.0        # loud/quiet swings read as produced audio, not a raw take

_FLUX_RE = re.compile(r"lavfi\.aspectralstats\.\d+\.flux=([0-9.]+)")
_RMS_RE = re.compile(r"lavfi\.astats\.Overall\.RMS_level=(-?[0-9.]+)")


def _run(path: str, args: list[str], seconds: float) -> subprocess.CompletedProcess:
    return subprocess.run(
        ["ffmpeg", "-v", "error", "-t", f"{seconds:.3f}", "-i", path, *args],
        capture_output=True, text=True, check=False,
    )


def classify_audio(path: str, duration_s: float) -> dict:
    """Return ``{"audio_motion": 0..3, "cuts_per_min", "flux", "swing_lu"}``."""
    base = {"audio_motion": 0, "cuts_per_min": 0.0, "flux": None, "swing_lu": None}
    seconds = min(max(float(duration_s or 0.0), 1.0), 60.0)
    try:
        cuts = _run(path, ["-an", "-vf", "select='gt(scene,0.30)',metadata=print:file=-",
                           "-f", "null", "-"], seconds)
        flux = _run(path, ["-vn", "-af", "aspectralstats=measure=flux,metadata=print:file=-",
                           "-f", "null", "-"], seconds)
        rms = _run(path, ["-vn", "-af", "astats=metadata=1,ametadata=print:file=-",
                          "-f", "null", "-"], seconds)
    except OSError:
        return base

    cuts_n = len(re.findall(r"scene_score=", cuts.stdout or ""))
    per_min = cuts_n * 60.0 / seconds if seconds > 0 else 0.0
    fluxes = [float(m) for m in _FLUX_RE.findall(flux.stdout or "")]
    rms_vals = [float(m) for m in _RMS_RE.findall(rms.stdout or "")]
    flux_med = sorted(fluxes)[len(fluxes) // 2] if fluxes else None
    swing = (max(rms_vals) - min(rms_vals)) if len(rms_vals) > 1 else None

    score = 0
    score += per_min >= SCENE_CUTS_PER_MIN
    score += flux_med is not None and flux_med >= VOICE_BAND_FLUX
    score += swing is not None and swing >= LEVEL_SWING_LU
    return {
        "audio_motion": min(3, int(score)),
        "cuts_per_min": round(per_min, 1),
        "flux": round(flux_med, 3) if flux_med is not None else None,
        "swing_lu": round(swing, 1) if swing is not None else None,
    }
