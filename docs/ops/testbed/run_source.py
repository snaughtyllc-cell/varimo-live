import json, os, shutil, subprocess, sys, tempfile
from variant_maker import pipeline

src, out, count, motion = sys.argv[1], sys.argv[2], int(sys.argv[3]), sys.argv[4]
peers = json.load(open(sys.argv[5])) if len(sys.argv) > 5 else []

def probe(p):
    j = json.loads(subprocess.check_output(["ffprobe", "-v", "error", "-select_streams", "v:0",
        "-show_entries", "stream=r_frame_rate,avg_frame_rate,pix_fmt,color_transfer,color_primaries,"
        "color_space,color_range", "-of", "json", p]))
    return j["streams"][0]

s = probe(src)
fps = s.get("r_frame_rate") or "30/1"
proxy = os.path.join(tempfile.mkdtemp(prefix="vl-cfr-"), "src.mp4")
ten = "10" in (s.get("pix_fmt") or "")
tags = []
for k, opt in (("color_transfer", "-color_trc"), ("color_primaries", "-color_primaries"),
               ("color_space", "-colorspace"), ("color_range", "-color_range")):
    if s.get(k) and s[k] != "unknown":
        tags += [opt, s[k]]
vf = "scale=w='if(gte(ih,iw),min(1080,iw),min(1920,iw))':h=-2:flags=lanczos"
subprocess.run(["ffmpeg", "-y", "-v", "error", "-i", src, "-map", "0:v:0", "-map", "0:a:0?",
                "-vf", vf, "-fps_mode", "cfr", "-r", fps, "-c:v", "libx264", "-preset", "fast",
                "-crf", "14", "-pix_fmt", "yuv420p10le" if ten else "yuv420p", *tags,
                "-c:a", "aac", "-b:a", "192k", proxy], check=True)

cfg = {"input": proxy, "count": count, "preset": "medium", "platform": "reels",
       "quality_mode": "fast", "out": out, "rotate": "never", "flip": "never",
       "canvas_jitter": True, "audio_uniqueness": True, "us_metadata": True,
       "peer_gate": "enforce", "seed": 734121}
if motion == "off":
    cfg["motion"] = "off"
if peers:
    cfg["peer_paths"] = peers
try:
    m = pipeline.run(cfg)
finally:
    shutil.rmtree(os.path.dirname(proxy), ignore_errors=True)
print(json.dumps({"variants": len(m.variants),
                  "statuses": [v.status for v in m.variants]}))
