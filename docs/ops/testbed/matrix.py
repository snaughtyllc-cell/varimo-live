import itertools, json, os, sys
sys.path.insert(0, "/Users/jefftingling/varimo-diagnosis-20261114/repo")
from variant_maker.uniqueness import bits_vs
from variant_maker.probe import probe
folder = sys.argv[1]
paths = sorted(os.path.join(folder, f) for f in os.listdir(folder) if f.endswith(".mp4") and not f.endswith(".qr.mp4"))
params = {}
mf = os.path.join(folder, "manifest.json")
if os.path.exists(mf):
    for v in json.load(open(mf)).get("variants", []):
        n = v.get("file") or v.get("filename")
        if n: params[os.path.join(folder, n)] = {"video": v.get("video")}
info = {p: probe(p, hash_content=False) for p in paths}
for p in paths:
    d = info[p]
    prm = (params.get(p) or {}).get("video") or {}
    print(f"{os.path.basename(p)} {d.width}x{d.height} {d.fps} dur={d.duration_s:.2f} "
          f"trim={prm.get('trim_s')} sp={prm.get('speed')} crop={prm.get('crop')} crf={prm.get('crf')}")
print("---")
rows = []
for a, b in itertools.combinations(paths, 2):
    v = bits_vs(a, b, params_a=params.get(a), params_b=params.get(b))
    rows.append((v, os.path.basename(a), os.path.basename(b)))
rows.sort()
for v, a, b in rows:
    flag = "  <<" if v < 24 else ""
    print(f"{v:3d} {a} {b}{flag}")
