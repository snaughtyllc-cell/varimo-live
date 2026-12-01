# Pixel primitives measured on the worst copy-pair (20 bits, 23.5 dB, look 0.788)
Source: src-5b4461e309, tight talking-head. bits = engine SSIM metric out of 64, higher = more different.
fidelity = PSNR vs the original frame. look = thumbnail SSIM vs original at 72 px (1.0 = identical at a glance).
TikFusion reference on the same metric across 51 real copy-pairs: median 15 bits, min 8.

| variant | pair bits | fidelity | look | verdict |
|---|---|---|---|---|
| none (two ordinary copies) | 20 | 23.5 | 0.788 | too close |
| subpixel resample 1.02x | 17 | 38.8 | 0.995 | invisible, adds nothing |
| shear 0.002 | 18 | 34.1 | 0.989 | invisible, adds nothing |
| lenscorrection k1 0.06, off-centre | 24 | 18.5 | 0.831 | ok, mild |
| block shuffle 10 px, raw | 60 | 10.7 | 0.030 | differs, looks dirty |
| block shuffle 2 px, raw | 63 | 11.0 | 0.146 | differs, looks dirty |
| **shuffle 2 px + 25% blend** | **53** | **23.0** | **0.894** | **pick** |
| shuffle 2 px + 25% blend, plate blurred 0.8 | 46 | 24.0 | 0.898 | softer, costs separation |
| shuffle 2 px + 50% blend | — | 17.0 | 0.705 | more grit |

Not viable in this build: `remap` returns an all-black frame for every map image tried, including a constant gray.
