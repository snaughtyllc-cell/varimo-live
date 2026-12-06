# Uniqueness retune after the alignment fix — 2026-12-06

Follows `661b9f7` (align uniqueness sampling on the source timeline). That commit
stopped trim scoring as fake distinctness; this one moves the floors that were
calibrated on the inflated ruler.

## Why the floors had to move

The scorer sampled a trimmed copy ~1.8x its trim too late. Trim is the identical
video shifted, so correct alignment shows it as ~1 bit; the old map paid it as up
to 32. Every constant was tuned against those inflated numbers.

Same shipped, healthy 45-pair pack (`src-5b4461e309`, 24.9s, retime + motion),
old code vs fixed code:

| | worst | p10 | median | under 15 | under 18 |
|---|---|---|---|---|---|
| before | 14 | 19 | 23 | 1 | 3 |
| after | 11 | 14 | 19 | 5 | 14 |

~4 bits of fiction, not a quality drop. The old "floor 15 with a 19 target" put
five already-good copies into the hard-fail band.

## Change

| constant | was | now |
|---|---|---|
| `TARGET_BITS` | 18 | 15 |
| `FLOOR_BITS` | 15 | 12 |
| `MEAN_FLOOR_BITS` | 19 | 16 |
| `MIN_PEER_BITS` | 18 | 15 |

15 stays the bar because it is also TikFusion's own floor. 12 not 15 for the hard
floor: a plain re-encode alone scores 1–3 bits, so a 15 floor would fail good
copies and burn a regeneration loop. `variant_mcp/server.py` now imports the
engine target instead of carrying its own 18.

The 24-bit `TARGET_BITS` *regenerate* trigger and the 19-bit mean valve are
unchanged in shape; only the weakest-position lines moved.

## The wider sample

Five fresh sources off 4K LaCie footage, 10 copies each, engine defaults,
`--auto-tune`, moderate CPU:

| source | length | peer min | peer p10 | peer median |
|---|---|---|---|---|
| A | 8s | 26 | 29 | 33 |
| B | 12s | 34 | 36 | 39 |
| C | 16s | 23 | 25 | 27 |
| D | 21s | 32 | 36 | 40 |
| E | 28s | 21 | 22 | 25 |

Zero pairs under 15 and zero under 12 anywhere. All 50 engine statuses `ok`, all
`preset_used=medium`, **zero escalations** — the new bar costs wall time, not
quality. Faces/captions untouched because no copy was pushed to strong.

Historical pack for contrast: worst 11, which is why 12 clears it — but only just.
