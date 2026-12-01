import os, re, subprocess, sys
from concurrent.futures import ThreadPoolExecutor
FF = "/opt/homebrew/opt/ffmpeg-full/bin/"
def one(p):
    out = subprocess.run([FF+"ffmpeg","-hide_banner","-nostats","-i",p,"-map","0:a:0",
        "-af","astats=metadata=1:reset=0,ametadata=mode=print:file=-",
        "-f","null","-"], capture_output=True, text=True).stdout
    rms = [float(x) for x in re.findall(r"lavfi\.astats\.Overall\.RMS_level=(-?[\d.]+)", out)]
    # spectral centroid via aspectralstats frame log
    sp = subprocess.run([FF+"ffmpeg","-hide_banner","-nostats","-i",p,"-map","0:a:0",
        "-af","aspectralstats=measure=centroid,ametadata=mode=print:file=-","-f","null","-"],
        capture_output=True, text=True).stdout
    m = re.findall(r"centroid=([\d.eE+-]+)", sp)
    return os.path.basename(p), (sum(rms)/len(rms) if rms else None), \
           (sum(float(x) for x in m)/len(m) if m else None)
folder = sys.argv[1]
ps = sorted(os.path.join(folder,f) for f in os.listdir(folder) if f.endswith(".mp4") and not f.endswith(".qr.mp4"))
with ThreadPoolExecutor(4) as ex:
    rows = list(ex.map(one, ps))
for n, r, c in rows:
    print(f"{n:22} rms {r:.1f} dB  centroid {c:.0f} Hz" if c else f"{n:22} rms {r} dB  centroid n/a")
vals = [c for _,_,c in rows if c]
if vals: print(f"CENTROID SPREAD {max(vals)-min(vals):.0f} Hz")
