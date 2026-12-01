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

**Fix** (`e30`-era commit): every copy now gets `GEO_EDGE_MARGIN` (0.024) when the geometry separator is active; the retry still overrides it with its own fitted value. Re-measured after: edge luma tracks its interior to within 1–3 on every frame, 9% and 12% alike, and SSIM distinctness is unchanged (0.396 vs 0.398 — the overscan is a resample, not a blur). Re-scrubbed 12% both reviewers pass it.
