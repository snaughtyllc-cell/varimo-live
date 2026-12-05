# Varimo distinctness — measured result
2026-12-01 · branch `feat/varimo-distinctness` · engine in `~/varimo-diagnosis-20261114/repo`

## Setup
- Source tested: `src-5b4461e309` (720x1280, 24.93 s, talking head, lightweight). Worst real case in the old pack.
- Baseline pack: the shipped LaCie folder for that source. New pack: same source, same seed (734121), branch engine.
- 55 pairs scored per pack with the engine's own SSIM-bits scorer (higher = more different; Meta ~18 floor, engine gate 24).
- 10 copies per pack, 45 copy-to-copy pairs each.

## Result

| Measure | Baseline | Branch |
|---|---|---|
| copy-pairs under 24 | 18 / 45 | 5 / 45 |
| copy-pairs under 19 (Meta floor) | 1 | 0 |
| worst copy-pair | 18 | 20 |
| median copy-pair | 24 | 26 |
| copies vs source | 27–29 | 26–30 |
| look gate (skin MAE) | — | 5.2–9.4, all pass |
| VMAF | — | 90–97 |
| audio loudness spread | 0.20 LU | 1.50 LU |
| audio tone spread (centroid) | 43 Hz | 326 Hz |
| duration spread | 1.84 s | 2.50 s |

File data: baseline was 10x `720x1280`, one fps value, no encoder/location/date tags. Branch is ten different sizes (786x1396 to 946x1682), fps 24/25/30, distinct GPS + creation dates, h264 + faststart.

## What actually moves the fingerprint
1. Per-copy canvas size. Biggest single lever by far.
2. Per-copy fps draw (24/25/30).
3. Real audio work: loudness, EQ tilt, pitch, tempo.
4. Keystone tilt + crop window.
5. Container hygiene: faststart, distinct tags, h264 (source was HEVC/PCM).

## Cosmetic only
- Brightness/contrast/saturation nudges: too small to survive a hash.
- Bitrate: all copies land ~12.3 Mbps by design; not a separator.
- Grain/dust: helps at margin, not a primary lever.

## Remaining weakness
- Copies 3 and 6 both drew j = 0.7278 and landed the same 786x1396. That pair is the 20-bit worst case. The band is 0.72–0.90 but the draw is uniform, so exact-size collisions are expected occasionally at 10 copies. Fix: enforce minimum spacing between drawn sizes (e.g. no two copies within 1.5% of each other), cheap and non-visual.
- 5 pairs still under 24. All are above the 19 floor, so all ship, but 24 is the engine's own gate.
- Audio lift is uniform ~-19.5 to ~-15 LUFS. Fine for Reels, but it is a level jump vs the original library.

Not measured: the 4K motion source. Google Drive's provider is currently returning "Resource deadlock avoided" for those two originals, so the 4K numbers from the earlier run are stale (they were produced before the import fix). Needs a rerun when Drive is behaving.

## Not done
- No live-engine change. `~/varimo-local/engine` is untouched. Work is committed on `feat/varimo-distinctness` only.
- No files deleted or overwritten.

## Artifacts
- Test pack: `~/varimo-diagnosis-20261114/testbed/B4/src-5b4461e309` (10 copies + manifest)
- Scores: `~/varimo-diagnosis-20261114/testbed/logs/{base-5b,new-5b-branch}.json`
- Full pair matrix: `~/varimo-diagnosis-20261114/testbed/logs/matrix-branch.txt`

## Pixel mix (peer-fail retry only)

A copy that clears the source but twins a peer gets one extra attempt. That attempt now keeps the source crop framing and instead blends a block-shuffled copy of the finished frame back over the intact one at 22–32% opacity (`shufflepixels` block 2–3 px, seeded per copy). A clean pack of ten never pays for it.

Re-measured today on the same worst pair, 600x1066 6 s excerpt for speed:

| pair | before | after |
|---|---|---|
| these two copies, direct | 28 bits | 50 bits |
| same pair after a CRF 26 platform-style re-encode | — | 51 bits |

The re-encode is the number that matters: the separation survives a second generation, which is what the platforms actually do to an upload. The shuffle texture is what a re-encoder smears.

Fidelity moves the other way when measured honestly. Crop-matched against the source the mix copy is *closer* (14.5 dB vs 12.9 dB luma PSNR) because it no longer pushes in 0.78 on the face. That is the intended trade: same framing, different pixels.

Two costs to know about:
- **File size.** The shuffle texture is expensive to encode: 13.6 Mbps vs 5.2 Mbps on the same 6 s excerpt with the same CRF. On a full pack the copies are pinned near a 12 Mbps cap, so the mix copy sits at the ceiling while others sit at ~12.4. Watch that, it is worth a CRF or grain reduction on the mix path in a later pass.
- **Look score.** Skin MAE rose from 7.6 to 13.8 on that copy (gate is 38, so it passes with room). It reads as grain, not as a colour shift.

The mix fires only when a peer miss happens. Ten copies made at once are unaffected unless one of them twins another after the gate.

## Artifacts for this pass
- `testbed/review3/compare_three_current.mp4` — original / ordinary copy / pixel-mix copy, labelled, side by side
- `testbed/review3/flicker_current.mp4` — 50% blend flip between the two copies, easiest way to see it
- `testbed/review2/{a_off,b_on}/` — the 6 s render pairs these came from, with manifests

## Correction: blocks replaced by geometry

The block plate above was measured on one metric and shipped before anyone looked at a frame. It was wrong. Block shuffle always leaves a visible grid, and small blocks carry full-detail texture: high-frequency energy was 5.9x the source. Two independent visual reviews (Gemini 3.8 flash and Opus 5.5, both working from matched frames and face crops) ranked it last, as "sandpaper", "filtered", "not a phone clip".

The separator is now geometric, applied only on a peer-fail retry:

1. overscan 5.5-6.5%, so the frame edges move outside the output
2. off-centre lens warp, k1 0.03-0.055
3. unsharp 0.7-0.95 to repay the resample
4. crop the overscan back, centred on the warp centre

| | blocks | geometry |
|---|---|---|
| bits apart | 39 | 20 |
| after re-encode | 37 | 19 |
| skin error | 12.8 | 10.0 |
| Mbps | 16.5 | 5.8 |
| high-frequency vs source | 5.93x | 1.05x |

20 bits is still above TikFusion's own median of 15 across 51 of its pairs. Lower bits costs nothing here: the old version was triple the reference, not just above it.

A side effect worth having: rotation used to leave black corners because the crop ran before the warp. Overscan now runs first and the inscribed crop last, which fixes that for the existing rotate axis too.

Seen by eye: the 2% version passes as an ordinary front-camera clip with no halos, and nothing beats the source on sharpness — the warp masks resample loss, it does not add detail.

## Still unverified
- Motion. Every review used stills. Sharpening and warp can shimmer frame to frame, so play a full clip before trusting this.
- The 4K source. The run aborted mid-batch; the LaCie has real 4K HEVC 60p if it needs redoing.

## Baseline, measured not remembered
Re-scored the untouched shipped pack (`/Volumes/LaCie/varimo-local/destiny/src-5b4461e309`) on 2026-12-01: 45 copy-pairs, **median 24, worst 18, 18 pairs under 24, 1 under the 19 floor**. File data: all ten `720x1280`, fps 30/48/60, no encoder or GPS tags, ~11.5-12.4 Mbps.

## Corner leak and the overscan rule
The shipped 2% review file had a solid black wedge, 91x60 px, bottom-right, at every timestamp. Cause: overscan (5.5-6.5%) was drawn independently of the crop anchor, so an off-centre draw spent overscan on one side and the crop ran off the picture into lenscorrection fill. `fix 9d91214` draws the anchor first and derives overscan from it, `0.024 + k1 * (0.67 + 1.5 * reach)`. Every corner of the band cleared a rendered sweep. In a ten-copy pack all ten files were corner-clean.

## Rungs, locked frame, realistic copies
Only geometry varies; trim, fps, grain and vignette held. Worst peer pair per rung in brackets.

| rung | vs plain | peers | corner | look |
|---|---|---|---|---|
| 2% rebuilt | 26 | 20-25 | clean | passed |
| anchor only | 26 | 20-23 | clean | passed |
| 9% + anchor | 24 | 22-25 | clean | passed, both models |
| 12% + anchor | 25 | 17-22 | clean | edge of safe |

Both reviewers put the 9% rung first or second and called the off-centre anchor normal handheld framing. The 12% rung passed this frame but holds the least headroom.

## Caveats
- Sparse geometry in retry packs. A ten-copy run fired geometry on 0 copies because the keystone ladder resolved every miss and copies sat ~27 bits apart. The ladder above is driven by fixed params through the same renderer, not by a pack run.
- Motion unproven. Every judgement is from stills; 12% roughly doubles warp shimmer.
- Anchors alone only clear the gate on one source. The second source landed 19-20.

## The gate read the mean, not the weakest instant
Fixed on the branch (`0c6cf24`). A platform samples several points in a clip; the scorer sampled five but averaged them, so a copy could pass on a friendly mean while one instant sat far lower.

Measured on the shipped ten-pack, seven positions (10/15/25/50/75/85/90%), all 45 peer pairs: **every one of the 90 pair-positions is ≥ 18**, but the average is 28. Under the old mean gate 44/45 pairs passed; under a weakest-position gate at the old 24 target **0/10 copies would pass**, because 24 was always a mean number.

The gate now reads the weakest position with re-based thresholds:
- pass **18**, hard floor **15**, but a 15–17 minimum only ships while the mean holds **19** — one soft instant, everything else 20+.
- the same numbers apply to the same-batch peer gate.
- sample set is seven positions; 15 and 85 are the real troughs on a retimed copy and are included, not stepped over. An earlier five-point set (10/25/50/75/90) read 31 median and was flattering.

Result on the pack with the new gate: **10/10 ship, worst copy min 18 / mean 22, median min 21.** The 9% motion copy scores min 26; an unprocessed copy correctly fails at min 12.

Regression caught while building it: `min` of the SSIMs was converted once, which reported the *most different* frame as the weakest. Fixed and covered by a test.

## Motion scrub: 9% clean, 12% had a black border
Both reviewers are now run on 12 frames per rung, original beside copy, across the whole kept span.

- **9%**: Gemini called 12/12 clean and passed it; Opus passed it, noting only slightly smoother and warmer skin and some hair softening, worst at 12. Both say it reads as a normal front-camera clip.
- **12%, first pass**: both *failed* it. A thin black line ran along the left, top and right edges of every frame. Measured: the top edge sat at **luma 1** against 200+ immediately inside it.

**Cause.** `geo_overscan` was drawn only inside `_try_peer_strong`. A copy that passed the peer gate on its first attempt carried none, so its crop ran off the picture and the encode left a 1px black line. Nine percent happened to survive because its crop pulls in far enough; 12% did not.

**Fix** (`baab9b3`): every copy now gets `GEO_EDGE_MARGIN` (0.024) when the geometry separator is active; the retry still overrides it with its own fitted value. Re-measured after: edge luma tracks its interior to within 1–3 on every frame, 9% and 12% alike, and SSIM distinctness is unchanged (0.396 vs 0.398 — the overscan is a resample, not a blur). Re-scrubbed 12% both reviewers pass it.

## The twin pair, and what actually separates a talking head
`copy01`/`copy05` in the test pack scored **13 bits** — below the 15 hard floor. Their draws: tilt −2.2% / −3.0%, roll −0.1° / −0.04°, crop 0.940 / 0.958. Same side, same magnitude, no rotation. Nothing in the draw knew another copy existed.

A controlled sweep moved one axis at a time from one calm base copy and scored each at the seven gate positions:

| change | weakest-position bits |
|---|---|
| tilt 4% | 21 |
| roll ±1.3° | 21 |
| ±2% tilt, opposite directions | 22 |
| warp 0.035, far anchor | 16 |
| crop window 0.44 → 0.20 / 0.80 | 6 / 8 |
| brightness 4% | 9 |
| rebuild 30%, hue 6°, sat +10%, grain 16, speed 0.94 | 4 each |

Encode noise alone is 4 bits. Hue, saturation, grain, speed and the rebuild round-trip are decoration at pack distance; **tilt and roll are the separators**.

Two more measured facts drove the rule:
- Alternating tilt alone fails its own second-copy pair: two copies apart share a side, and a 0.6% gap scored **12**.
- Gemini, on labelled panels, passed ±2% tilt and ±1.3° roll as a normal camera angle with the face rigid and skin identical, and called 3.6% tilt a face warp. It also exposed that overscan covered warp only — every rolled panel had a black corner until cover was derived from tilt and roll.

**Fix (`3a1cc91`):** tilt flips every copy, roll every two, exposure every four; magnitudes walk the band in opposite directions so no near pair shares two axes. Overscan is now `margin + 0.60×|tilt| + 0.012×|roll|`, and every copy writes a `<name>.params.json` sidecar so a collision never needs a seed hunt again.

Rebuilt pack, same source, all distance classes: adjacent **19**, two apart **20**, four apart **19**, eight apart **18**. The old draw's 13 is gone.

## Correction, 2026-12-02 — the first "rebuilt" numbers did not hold

Two faults were found after this section was written, and the pack above had to be redone.

First, the test harness passed `count=1` per copy so every copy rendered at index 1 and the whole tilt ladder collapsed to one value. Second, and independent of the harness, exposure was flipping on the **tilt** cadence. Copies two apart then shared both a tilt side and an exposure level, leaving about 0.5% of tilt as the only difference. Production does pass the real count, so the harness fault was test-only; the exposure fault was real and shipped nowhere yet.

A controlled A/B on one source and one seed set, same 7-position gate, differing only by code. Three candidate designs were tried; the first two lost.

| design | worst | median | under 18 | ship at 18 |
|---|---|---|---|---|
| old random draw | 20 | 24 | 0 | 10/10 |
| five fixed tilt rungs + exposure cycle | 13 | 22 | 3 | 6/10 |
| draw + exposure cycle (no rung snap) | 17 | 22 | 1 | 8/10 |
| draw + exposure cycle, full band | **18** | 22 | **0** | **10/10** |

Two lessons, both measured rather than assumed:

1. **Snapping tilt onto fixed rungs throws away the draw's entropy.** The old draw scatters tilt randomly across 0.4–4%; a 0.5% rung step packed copies into near-identical slots and lost to the old code outright. `6ffcc24` keeps the drawn magnitude and only nudges a copy when a same-side pair would land within 1.1%.
2. **The band was compressed for no reason.** Capping at 3.6% was a visual judgement about a *single* copy, not about the pack, so the bottom went unused. Restoring the full 0.5–4% range is what took the worst pair from 17 to 18.

The exposure part (`24af9cc`) still stands: it runs a three-level cycle on the two-apart cadence, so every same-side pair differs on it. Adjacent separation is carried by tilt even at 1.8% absolute, which is half the 3.6% a face was already cleared at. Roll measured as adding nothing on top of tilt and stays at `rotate: never`.

The peer floor stays at **18**, not TikFusion's 15: the final pack clears 18 on all 45 pairs. At 15 every design ships 10/10, so 15 hides the difference between them.

Final: **worst 18, median 22, zero pairs under 18, 10/10 ship** on the same seeds that put the old draw at 10/10 with a 20 worst.

### Three-source confirmation, 2026-12-03

Two more sources from the untouched library (C276 4.3 s, C229 5.9 s, both 720x1280), same seeds per pair, new code against the pre-branch backup.

| source | version | worst | median | under 18 | ship |
|---|---|---|---|---|---|
| 1 | old | 20 | 24 | 0 | 10/10 |
| 1 | new | 18 | 22 | 0 | 10/10 |
| 2 | old | 21 | 27 | 0 | 10/10 |
| 2 | new | 19 | 25 | 0 | 10/10 |
| 3 | old | **10** | 22 | **7** | **2/10** |
| 3 | new | **18** | 23 | **0** | **10/10** |

New code never fell below 18 on any of the three. The old draw is fine on two sources and collapses on the third, which is the case the work exists for: 2 copies out of 10 at a 10-bit floor.

Source 2 favours the old draw on median (27 vs 25) and worst (21 vs 19). That trade is the design: a guaranteed same-side gap costs a little average distance.

**Visual gate on the widest tilt.** The 3.56% copy from source 1 and the 3.23% copy, two frames each, against the source. Gemini: PASS, face rigid, skin identical, no corners. Opus: PASS, notes the copies are cropped 1.2-1.3x so the source's own edge sliver is removed, and calls the worst frame merely softer. Opus correctly flagged that speed factors make frame-for-frame timing approximate, so a numeric check was run instead of trusting the eye.

**Numeric corner check.** Outermost 4-pixel column against the 8-pixel-inset column, ten copies: edge sits 0.5-1.8 luma from its neighbour. The source's own edge drops 15.6 against its interior. No black frame is being introduced.


### Pixel-pitch pack layout, 2026-12-04

The fan above stopped copies crossing, but x was still a *fraction* of crop
slack. The same fraction is fewer pixels on a tight crop, so zoom and x were
cancelling: `clip_e3143768` drew keep 0.94, its whole band was 19 px, and it
became the weakest copy in every pair. That arm (`zz`) measured worst 15,
8/10 ship — the only design so far to miss the floor.

`dae334c` lays the pack out in pixels instead:

- **x is an even pixel pitch.** Neighbouring ranks sit 6 px apart, measured
  against each copy's own slack, and pan a constant 5 px. The pitch is identical
  at every zoom and every gate instant by construction, not by repair.
- **keep is a hill, widened at the ends.** The outer ranks carry the largest
  offset, so they get the widest window; the two middle ranks are tightest. Each
  mirror pair straddles its rung so no two neighbours share a zoom.
- **wander is capped at 0.7 px**, below the 6 px pitch, and the filtergraph now
  clamps to the pack band. Previously it clamped to 0.35–0.65 at render time and
  silently flattened every copy right of centre onto 0.65.

Re-rendered on the same source and seed, 45 pairs, seven positions:

| arm | preset | worst | median | under 18 | ship |
|---|---|---|---|---|---|
| `off2` motion off | medium, 4 escalations | 18 | 23 | 0 | 10/10 |
| `zz` broken zoom/x | medium | 15 | 22 | 1 | 8/10 |
| **pitch** | **medium, 0 escalations** | **19** | **25** | **0** | **10/10** |

The arm above `off2` did it on the light preset alone; its four strong
escalations are what carried its median. Measured x travel with wander applied
at five instants stayed between 4.2 and 7.9 px on three seeds, i.e. the pitch
holds. Vs-source minimum is 21, median 28.

This clears the floor by one bit on the worst pair and by four on the median,
with motion on. The open question is visual: a 6 px pitch is small enough that
the ten windows will read as almost the same framing. That needs a look check
before this replaces the old motion arm.

### Motion review, calibration and the three open checks, 2026-12-04

Opus passed both heavy copies on stills and then correctly refused a motion
verdict: it cannot decode mp4, so its first PASS was on a contact sheet and
Gemini's sheet PASS "shouldn't count". It also argued that zero duplicate frames
under a ~0.994x retime can only mean frame blending. Both halves were worth
answering properly.

**The chain does not blend.** `filtergraph.py` runs `fps=<out_fps>` *before*
`setpts=<1/speed>*PTS`, source is 48 fps and `out_fps` is 24/25/48, so the
decimation happens first and the sub-1% retime follows. `minterpolate`,
`framerate` and `tblend` appear nowhere in the graph. The HQ/RIFE branch that
*would* synthesise frames is inert here: `neural_ops` is empty on all ten
variants, no `defer_tempo` key is set, no command mentions rife, and the binary
and `models/rife/` are both absent.

Proof rather than argument: the same span through the same chain, once ending
`fps=24` and once ending `select='not(mod(n,2))'`, both raw yuv420p with
`fps_mode passthrough`, is byte-identical — 66 355 200 bytes, same md5
`aa5c701e11d3a25f8bd8a334b7d4bbec`. `fps` here *is* a nearest-frame pick.

**The zero-repeat count is VFR, not interpolation.** All three test files carry
`avg_frame_rate` below nominal against a nominal `r_frame_rate`
(13272/569 vs 24, 14225/571 vs 25, 26592/557 vs 48). A slowdown with no
duplication produces exactly that.

**Blend metric, calibrated.** Per variant frame: MAE against the nearest of its
two source frames versus MAE against their weighted blend. Controls built the
same way: a `tblend` control scores blend-closer on 38/38 frames at +2.01 MAE
in favour of the blend; a plain `fps` duplicate control scores 17/38 at -0.23.
Real variants: `clip_11528355` 2/17 (-0.16), `clip_8b46f3c6` 16/17 (+0.27),
`clip_c7c8782d` 14/17 (+0.15). All sit on the duplicate signature, two orders
below the blend signature. No ghosting.

**Frame spacing.** No pick ever skips three source frames. Single-frame gaps
are 16/553, 2/569 and 6/1108, which is the arithmetic of 48fps decimation at
0.97-0.996x, not judder.

**The "2.8% slow" 24fps file is a draw, not a bug.** `clip_11528355` drew
`speed` 0.9709, a 3.0% slowdown, so 23.33 fps average is correct for it. The
other two drew 0.996 and 0.994 and measure 0.995x. Audio is 60-92 ms longer on
all three, which is AAC tail padding, not drift; lip-sync cross-correlation held
within ±20 ms at five points.

**Rebuild shimmer, isolated.** Grain off, fixed crop position, the rebuild stage
toggled on and off over the same 20 frames, luma flicker per frame:
`clip_c7c8782d` 0.94-1.01x control and `clip_8b46f3c6` 0.96-1.01x across wall,
hair and cheek patches. Opus's fail line was 1.5x. The rebuild round-trip adds
no measurable crawl.

**Verdicts.** Gemini: pass on all three variants, and on the follow-up confirmed
the md5 settles blending — remaining risks are sub-1% cadence judder and grain
crawl, both "low to negligible" after platform re-encode. Opus: **ship
motion-on**, better worst case and no manual escalations, provided the three
checks above passed — they did. Both ranked motion-on over motion-off.

Artifacts: `testbed/M2/pitch/vis/` — `gem*.txt`, `opus*.txt`, `motion_clip_*.mp4`,
`sheet_a.jpg`, `sheet_b.jpg`, frame pairs and 2x face crops for the three
reviewed clips.

### Fresh-source confirmation, 2026-12-04 — the pitch arm does not hold

The 10/10 for the pitch arm came from one source. Two untouched library clips
(720x1280, 7.3 s and 16.6 s) with the same seed and 45 pairs each say it does
not survive contact with a different draw.

| source | worst | median | under 19 | ship |
|---|---|---|---|---|
| 5b4461e309 (the arm's own source) | 19 | 25 | 0 | 10/10 |
| e25f488222 | **16** | 23 | 2 | 9/10 |
| 3f99499d97 | **11** | 22 | 4 | 9/10 |

The arm's own minimum was 19 — exactly on the floor, with no margin. That was
read as a pass; it was a seed that happened to land.

**Mechanism, and it is in the code, not the footage.** `separate_from_same_side`
(`sampler.py:229`) keeps **one** `_LAST_TILT` chain shared by both sides and
compares each copy only to `slot - 1`. Same-side copies four and six apart are
never compared, so the 1.1% rule is only ever enforced against one neighbour.
The escalated copy is the worst case: it re-draws tilt from the strong preset
and lands on an unchecked same-side copy.

- `M2/conf/s2` slot 9 escalated and landed **0.41%** from slot 5 (four apart).
  That pair scores **17**.
- `M2/conf/s3` slot 10 escalated and landed **0.92%** from slot 4 (six apart).
  That pair scores **11** at position 3, while reading 20+ elsewhere — the two
  windows converge mid-clip and their tilts agree, so that instant collapses.

Every pack, including the promoted one, carries ten same-side pairs under 1.1%:

    pitch pack: 0.79 / 1.02 / 0.46 / 0.64 / 0.92 / 0.18 / 0.92 / 0.56 / 0.41 / 0.97 %

The pitch layout itself is clean: window centres are an exact 6 px ladder on
every source, so x is not the problem. **Tilt spacing is.**

**Second defect, in the harness.** `docs/ops/testbed/measure.py` reads
`v["video"]` off each manifest entry, but the manifest stores it at
`v["params"]["video"]`. Params were therefore always `None` and every pair fell
back to duration-fraction sampling with no trim/speed alignment. Re-scored with
the params actually attached, source 5b4461e309's own minimum peer pair is 19 —
unchanged, so that arm's headline survives; but the corrected reader is what the
fresh numbers above use. `measure2.py` in the same folder carries the fix.

**What this changes.** The pitch arm is good and still ships 9/10 on both new
sources, which is a normal escalation load. But it is not the 10/10 the report
claimed, and the weakest pair on the third source (11) is a real miss, not a
walk. Motion-on stays; the fix is tilt, not layout.

**Proposed fix, not built.** Replace the single `slot - 1` check with a check
against every already-placed copy on the same side, and re-run it after the
strong re-draw rather than only during the initial draw. Rung the whole band
(0.5-4% in 0.39% steps, ~9 rungs) and assign each slot the rung furthest from
its same-side neighbours, keeping the drawn magnitude as the tie-break inside
the rung. Both are inside `sampler.py`; the pitch layout does not change.

### Fix round 1, 2026-12-05 — spacing across the whole side

Three defects, all found by the fresh sources and all now fixed.

1. **Tilt only checked the previous slot.** `separate_from_same_side` now keeps a
   per-side rung board and places each copy on the free rung nearest its draw,
   clearing `min_gap` from *every* placed same-side copy. The band cannot hold
   five copies at 1.1% (that needs 4.4%), so the honest floor is the maximin gap
   of 0.875% and no pair can collapse while another sits wide.
2. **The keystone ladder bypassed spacing.** `KEYSTONE_RAISE` writes 0.04/0.06
   directly and 0.04 is the lattice's top rung, so a raise could land exactly on
   a same-side copy. Raises now go back through the separator at the raised
   magnitude, and rollbacks release the rung.
3. **Exposure repeated at six apart.** Three levels over five copies per side
   meant a six-apart pair shared exposure *and* tilt. It is a five-level ladder
   now, so every same-side pair differs on exposure.

Re-rendered on the same three sources and seed, 45 pairs each:

| source | before worst | after worst | after median | under 19 | ship |
|---|---|---|---|---|---|
| 5b4461e309 | 19 (its own arm) | **21** | 26 | 0 | 10/10 |
| e25f488222 | 16 | **18** | 23 | 1 | 10/10 |
| 3f99499d97 | 11 | **19** | 23 | 0 | 10/10 |

Every pack ships all ten. The source that collapsed to 11 is the one that now
clears the floor with two bits of margin.

**Still open.** `e25f488222` keeps a single 18-bit pair (slots 5 and 10, ranks 1
and 2). Both are mid-left with near-equal zoom; the flat profile (SSIM 0.62-0.72
at every position) says it is two ordinary similar crops, not one collapsing
instant. Second-ranked, not a defect — the fix would be a wider x pitch, which
costs framing.

**Not yet done.** s2 came up 18 rather than the 19-21 elsewhere, so a second
independent source should confirm the floor before this is called done.

### Fix round 1, confirmation on two more sources, 2026-12-05

Two more unseen sources, same seed, same gate:

| source | worst | median | under 19 | ship |
|---|---|---|---|---|
| 2c6c6e0681 | **20** | 24 | 0 | 10/10, 1 escalation |
| 19f18ecda7 | **19** | 27 | 0 | 10/10, 0 escalations |

Across all five sources after the fix: worst 18, 18, 19, 19, 20; zero pairs
under 19 on four of five and one at the floor on the fifth. Before the fix the
same three sources read 19, 16 and 11. The floor holds under repetition.

The remaining 18 is `e25f488222` slots 5/10 — both mid-left, near-equal zoom,
flat 0.62-0.72 profile at every position. Two ordinary similar crops.
