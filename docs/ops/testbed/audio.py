import json, os, re, subprocess, sys
from concurrent.futures import ThreadPoolExecutor
FF = "/opt/homebrew/opt/ffmpeg-full/bin/"
def stats(p):
    out = subprocess.run([FF+"ffmpeg","-hide_banner","-nostats","-i",p,"-map","0:a:0",
        "-af","ebur128=peak=true","-f","null","-"], capture_output=True, text=True).stderr
    lufs = re.findall(r"I:\s*(-?[\d.]+) LUFS", out)
    cent = subprocess.run([FF+"ffmpeg","-hide_banner","-nostats","-i",p,"-map","0:a:0",
        "-af","aspectralstats=measure=centroid,ametadata=print:file=-","-f","null","-"],
        capture_output=True, text=True).stdout
    cs = [float(x) for x in re.findall(r"lavfi\.aspectralstats\.centroid=([\d.]+)", cent)]
    dur = subprocess.run([FF+"ffprobe","-v","error","-show_entries","format=duration",
        "-of","csv=p=0",p], capture_output=True, text=True).stdout.strip()
    return {"f": os.path.basename(p), "lufs": float(lufs[-1]) if lufs else None,
            "centroid": sum(cs)/len(cs) if cs else None, "dur": float(dur or 0)}
folder = sys.argv[1]
paths = sorted(os.path.join(folder,f) for f in os.listdir(folder)
               if f.endswith(".mp4") and not f.endswith(".qr.mp4"))
with ThreadPoolExecutor(4) as ex: rows = list(ex.map(stats, paths))
for r in rows:
    c = f"{r['centroid']:.0f}" if r['centroid'] is not None else "n/a"
    print(f"{r['f']:22} {r['lufs']} LUFS  centroid {c} Hz  {r['dur']:.2f}s")
def spread(k):
    v=[r[k] for r in rows if r[k] is not None]
    return max(v)-min(v) if v else 0
print(f"SPREAD loudness {spread('lufs'):.2f} LU | centroid {spread('centroid'):.0f} Hz | "
      f"duration {max(r['dur'] for r in rows)-min(r['dur'] for r in rows):.2f}s")
