"""Two things the coarse look gate cannot see: full-res structural fidelity and
high-frequency energy. Grain shows up as HF energy the source does not have.

ssim  : proper SSIM at 360 wide, crop-matched to the variant. 1.0 = identical.
hf    : mean abs detail (frame minus its own gblur 2.0), as a ratio to the source.
        1.00 = same texture as the source; 1.30 = 30% more grit than the source.
"""
import json, subprocess, sys

src, variant = sys.argv[1], sys.argv[2]
video = json.loads(sys.argv[3]) if len(sys.argv) > 3 else {}
keep = float(video.get("crop_keep") or 1.0)
x0 = float(video.get("crop_x_frac", 0.5)); y0 = float(video.get("crop_y_frac", 0.5))
crop = (f"crop=iw*{keep:.4f}:ih*{keep:.4f}:(iw-iw*{keep:.4f})*{x0:.4f}:"
        f"(ih-ih*{keep:.4f})*{y0:.4f},") if keep < 0.999 else ""

def run(args):
    r = subprocess.run(args, capture_output=True, text=True)
    return r.stderr + r.stdout

ssim_err = run(["ffmpeg", "-hide_banner", "-i", variant, "-i", src, "-lavfi",
    f"[1:v]{crop}scale=360:-2,setpts=PTS-STARTPTS[b];"
    f"[0:v]scale=360:-2,setpts=PTS-STARTPTS[a];[a][b]ssim", "-f", "null", "-"])
ssim = None
for line in ssim_err.splitlines():
    if "SSIM" in line and "All:" in line:
        ssim = float(line.rsplit("All:", 1)[1].strip().split()[0])

def hf(path):
    out = run(["ffmpeg", "-hide_banner", "-t", "2", "-i", path, "-lavfi",
        "[0:v]split[x][y];[y]gblur=sigma=2.0[z];[x][z]blend=all_mode=difference,"
        "signalstats,metadata=print:file=-", "-f", "null", "-"])
    vals = [float(l.split("=")[1]) for l in out.splitlines()
            if "lavfi.signalstats.YAVG" in l]
    return sum(vals) / len(vals) if vals else None

try:
    hf_src = hf(src); hf_var = hf(variant)
except Exception:
    hf_src = hf_var = None
print(json.dumps({
    "ssim": round(ssim, 4) if ssim is not None else None,
    "hf_ratio": round(hf_var / hf_src, 3) if hf_src and hf_var else None,
}))
