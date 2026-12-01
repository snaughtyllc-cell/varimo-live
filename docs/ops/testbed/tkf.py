import itertools, os, re, sys
from collections import defaultdict
sys.path.insert(0, "/Users/jefftingling/varimo-diagnosis-20261114/repo")
from variant_maker.uniqueness import bits_vs
folder = sys.argv[1]
groups = defaultdict(list)
for f in os.listdir(folder):
    if not f.endswith(".mp4"): continue
    m = re.match(r"(b\d+)_v(\d+)", f)
    if m: groups[(m.group(1), m.group(2))].append(os.path.join(folder, f))
pool = []
for key, ps in sorted(groups.items()):
    vals = []
    for a, b in itertools.combinations(sorted(ps), 2):
        try: vals.append(bits_vs(a, b))
        except Exception: pass
    if vals:
        vals.sort(); pool += vals
        print(f"{key[0]:>4} copies={len(ps)} pairs={len(vals)} min={vals[0]:3d} med={vals[len(vals)//2]:3d}")
pool.sort(); n=len(pool)
print(f"POOLED pairs={n} min={pool[0]} p10={pool[int(n*0.1)]} median={pool[n//2]} mean={sum(pool)/n:.1f} max={pool[-1]}")
print("under19", sum(v<19 for v in pool), "under24", sum(v<24 for v in pool))
