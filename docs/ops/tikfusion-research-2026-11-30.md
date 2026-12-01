# TikFusion research — 2026-11-30

Read-only. No Varimo files changed. Measured from 110 real TikFusion outputs in
`~/Desktop/tikfusion test` (materialised with `brctl download`; the folder is iCloud and the
files are dataless stubs, so plain read/ffprobe deadlocks until fetched).

LaCie was not mounted for this session, so Varimo's own copies were not re-measured here.
Earlier numbers came from local test clips.

## What TikFusion is (from tikfusion.com)

- EUR 199/month Windows/macOS desktop app, ~2,400 agencies claimed, 3 years old, OFM-focused.
- Tabs: Dashboard, Repurpose Bot, Caption Studio, Image Spoofer, Face Swap, Converter,
  Detector, File Reducer.
- Repurpose controls: Strength (Light/Medium/Strong), Smart Detector (Off/Mini/Strong),
  Fade in, Flip copies (skip if text), Trim start/end, Location (metadata GPS).
- No audio controls on their default screen (no pitch/tempo/EQ strings in the page).
- Their Detector tab reports "vs original %" and "vs other copies %" and labels a copy Safe.
  A demo row claimed 94-96 vs original and 92-94 vs copies.
- "Smart Detector - remaking copies that are too close" appears in their own progress copy.
  So peer comparison is a retry gate in their product, not a report-only metric.

## Their real file signature (45 copies of one source), measured

| Property | TikFusion | Varimo today |
|---|---|---|
| Resolution | 44 unique out of 45, widths 778-1658 | always 1080x1920 |
| Frame rate | 45 unique out of 45 (17.6-57 fps, e.g. 1424/25) | pinned 30 |
| Aspect ratio | 0.5608-0.5629 (jittered) | fixed 9:16 |
| Tag `location` | present, different GPS for every copy | none |
| `encoder` tag | `Lavf60.3.100` (fixed) | none |
| creation_time | none | none |
| Audio bitrate | 128-133 kbps | 192 kbps |
| Video bitrate | 4.7-5.8 Mbps | 11.9-13.1 Mbps |
| Audio content | altered, whole-clip correlation 0.28-0.70 after tempo-matching | 0.10-0.24 after alignment |

## Picture fingerprint

- Copy-to-copy SSIM bits: min 9, median 13, max 19, n=11.
  Varimo copy-to-copy: 39-43 bits, worst case against 3 peers 41.
- Copy-to-copy global SSIM at the same timestamp is only 0.735-0.926.
- A 1.0-1.02x zoom across the whole frame raises SSIM from 0.764 to 0.876. Scale/resolution
  does the work, not a filter cure.
- Global brightness/saturation barely move between copies (YAVG 117-123, SATAVG 7.04-7.24).
- Same source across 20 batches: 25 files, 25 different durations, zero duplicates.

## The FFmpeg build in the pasted crash

ffprobe 4.0.2 on macOS, apple clang. Config carries `--enable-libvidstab`,
`--enable-coreimage`, `--enable-audiotoolbox`, `--enable-avfoundation`, `--enable-libass`.
Real registers 56/58. Capabilities the local engine has no equivalent for: vidstab two-pass
stabilisation, coreimage, audiotoolbox, avfoundation, libass caption styling.

The crash is not a recipe: `moov atom not found` on a partial SaveClip.App download.

## Their weakness

- Global scale changes soften the face on downscales and show upscaling on the upscales.
- Random resolutions break a clean 1080p master.
- No audio controls; tempo drift is the only audio variation.
- No creation_time, so GPS is the only metadata difference.

## What to take, mapped to our weaknesses

1. Peer comparison as a gate (peer_paths exists; peer_gate is hard-off for talking head).
2. Real metadata: per-copy GPS `location`, distinct `creation_time`, encoder/title.
3. Small bounded aspect/scale variation instead of fixed 1080x1920.
4. Bitrate and frame-rate spread.
5. Pitch/EQ/loudnorm.

## What not to copy

- Random odd resolutions as the primary lever: softens the face, costs a clean master.
- Their probe-only crash path: probe defensively before render.

---

# LIVE LIBRARY AUDIT (LaCie mounted)

62 real batches, 621 clips, 601 with full manifests. Read-only.

## Varimo batch quality (from manifests)

- Source-vs-copy bits per batch, median-of-batch-medians **30.5** (range 25-38).
- 61/62 batches are `motion`; one `talking_head` has **no peer scores at all**.
- **132 copies shipped `ok` while scoring under the 24 peer floor** (peer min as low as 11).
  The peer floor is computed and recorded but does not reject.
- Copies vs each other: measured 22-38 bits on 6 batches (TikFusion: 9-19).
- Copies vs original on the same 6: 22-41.
- Manifest numbers re-measured independently and match to within 1 bit, so the scorer is honest.

## File data across all 621

- Tag keys: only `major_brand`, `minor_version`, `compatible_brands`. No encoder, no
  creation_time, no location. Identical on every file.
- Resolutions: 1080x1920 (441), 720x1280 (120), 1072x1920 (50), 576x1024 (10).
- Frame rates: 30, 48, 60 only.
- Bitrate 2.7-13.6 Mbps, median 12.6.

## Audio across all 621

- Filters used, without exception: `atrim`, `asetpts`, `atempo`. Nothing else.
- `rubberband`, `equalizer`, `loudnorm`: zero uses, zero batches.
- Real copies vs each other: peak correlation 0.03-0.14 (TikFusion 0.28-0.70).

## Corrections to earlier assumptions

- Frame rate is NOT pinned to 30; it varies 30/48/60. My earlier dry-run/pipeline read was off.
- Peer scoring IS computed for motion shots; it is only absent for talking head, and where it
  is computed it is not enforced.
