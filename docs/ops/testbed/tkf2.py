import itertools, os, re, sys
from collections import defaultdict
sys.path.insert(0, "/Users/jefftingling/varimo-diagnosis-20261114/repo")
from variant_maker.uniqueness import bits_vs
folder = os.path.expanduser("~/Desktop/tikfusion test")
groups = defaultdict(list)
for f in sorted(os.listdir(folder)):
    if not f.endswith(".mp4"): continue
    stem = re.sub(r"^b\d+_v\d+_", "", f)
    stem = re.sub(r"_[0-9a-f]{6}\.mp4$", "", stem)
    groups[stem].append(os.path.join(folder, f))
groups = {k: v[:10] for k, v in groups.items() if len(v) >= 3}
pool = []
for stem, ps in sorted(groups.items(), key=lambda kv: -len(kv[1])):
    vals = []
    for a, b in itertools.combinations(ps, 2):
        try: vals.append(bits_vs(a, b))
        except Exception: pass
    if vals:
        vals.sort(); pool += vals
        print(f"{len(ps):3d} copies pairs={len(vals):4d} min={vals[0]:3d} med={vals[len(vals)//2]:3d} | {stem[:54]}")
pool.sort(); n = len(pool)
print(f"\nPOOLED pairs={n} min={pool[0]} p10={pool[int(n*0.1)]} median={pool[n//2]} mean={sum(pool)/n:.1f} max={pool[-1]}")
print("under19", sum(v < 19 for v in pool), "under24", sum(v < 24 for v in pool))
