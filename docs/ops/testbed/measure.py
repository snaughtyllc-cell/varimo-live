import itertools, json, os, sys
sys.path.insert(0, "/Users/jefftingling/varimo-diagnosis-20261114/repo")
from variant_maker.uniqueness import bits_vs
from variant_maker.probe import probe

orig, folder, label = sys.argv[1], sys.argv[2], sys.argv[3]
paths = sorted(os.path.join(folder, f) for f in os.listdir(folder) if f.endswith(".mp4"))
params = {}
mf = os.path.join(folder, "manifest.json")
if os.path.exists(mf):
    try:
        mani = json.load(open(mf))
        for v in mani.get("variants", []):
            name = v.get("file") or v.get("filename")
            if name:
                params[os.path.join(folder, name)] = {"video": v.get("video")}
    except Exception as e:
        print("manifest read failed:", e)
pairs, vs_src = [], []
for p in paths:
    try:
        vs_src.append(bits_vs(orig, p, params_b=params.get(p)))
    except Exception as e:
        print("SRC FAIL", os.path.basename(p), e)
for a, b in itertools.combinations(paths, 2):
    try:
        pairs.append(bits_vs(a, b, params_a=params.get(a), params_b=params.get(b)))
    except Exception as e:
        print("PAIR FAIL", os.path.basename(a), os.path.basename(b), e)
def stats(xs):
    xs = sorted(xs)
    if not xs: return {}
    n = len(xs)
    return {"n": n, "min": xs[0], "p10": xs[max(0, int(n*0.1)-1)], "median": xs[n//2],
            "mean": round(sum(xs)/n, 1), "max": xs[-1],
            "under24": sum(1 for x in xs if x < 24), "under19": sum(1 for x in xs if x < 19)}
out = {"label": label, "copies": len(paths), "vs_source": stats(vs_src), "peer_pairs": stats(pairs)}
print(json.dumps(out, indent=1))
json.dump(out, open(f"/Users/jefftingling/varimo-diagnosis-20261114/testbed/logs/{label}.json", "w"), indent=1)
