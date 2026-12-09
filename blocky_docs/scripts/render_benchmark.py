#!/usr/bin/env python3
"""Measure how fast THIS machine renders a typical blocky scene, then recommend settings.

    python blocky_docs/scripts/render_benchmark.py [--frames 12] [--quick] [--cycles]
    (or: python blocky_docs/src/main.py benchmark ...)

The test scene: the forest road with a marching column of 16 voxel soldiers and a tracking camera (about what
an average documentary scene costs). Runs ONE Blender at a time:
  1. EEVEE preview  (profile preview size and samples)
  2. EEVEE final    (1920x1080, final samples)              skipped with --quick
  3. Cycles CPU and Cycles GPU (Metal / OptiX / CUDA) at 1280x720, 32 samples + denoiser     with --cycles
     (GPU is not assumed faster: both are measured)
  4. Encoders: every working H.264 encoder on the same frames (h264_videotoolbox vs libx264 on a Mac)
For each: seconds per frame (scene build time excluded), peak memory use, and the estimated time for a 60 s
and a 15 min video. Results: output/benchmark.json and a table on screen.
"""
import json
import os
import shutil
import subprocess
import sys
import threading
import time

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(HERE)
sys.path.insert(0, HERE)
sys.path.insert(0, os.path.join(ROOT, "src"))
import memory_manager  # noqa: E402


def bench_scene(frames, fps=24):
    return {"id": "benchmark", "duration": frames / fps, "fps": fps,
            "environment": {"id": "forest_road", "variant": "golden"},
            "characters": [{"id": "column", "ref": ["legionary"], "at": [-1.4, -8], "face": [0.1, 1],
                            "formation": {"rows": 4, "cols": 4, "spacing": [1.3, 1.6]},
                            "moves": [{"to": [[0.0, 0.0], [1.6, 14]], "speed": 1.2, "gait": "march"}]}],
            "camera": {"preset": "tracking", "subject": "column", "side": "right", "dist": 5, "height": 0.4,
                       "subject_height": 1.2, "lead": 3.0, "ahead": 3.0}}


class Peak:
    def __init__(self):
        self.peak, self.go = 0.0, True

    def run(self):
        while self.go:
            self.peak = max(self.peak, memory_manager.status()["percent"])
            time.sleep(1)


def run_one(name, blender, scene_json, outdir, extra):
    if os.path.isdir(outdir):
        shutil.rmtree(outdir)          # benchmark frames only (a scratch folder this script owns)
    pk = Peak()
    th = threading.Thread(target=pk.run, daemon=True)
    th.start()
    t0 = time.time()
    r = subprocess.run([blender, "-b", "--factory-startup", "-noaudio", "--python",
                        os.path.join(ROOT, "blender", "generate_scene.py"), "--", scene_json, outdir] + extra,
                       capture_output=True, text=True)
    wall = time.time() - t0
    pk.go = False
    th.join()
    log = os.path.join(outdir, "render_log.json")
    if r.returncode or not os.path.exists(log):
        return {"name": name, "ok": False, "error": (r.stdout + r.stderr)[-600:]}
    lg = json.load(open(log))
    return {"name": name, "ok": True, "seconds_per_frame": lg["seconds_per_frame"], "build_seconds": lg["build_seconds"],
            "wall_seconds": round(wall, 1), "peak_memory_percent": pk.peak, "settings": lg["settings"]}


def encoders(frames_dir, fps):
    out = []
    encs = subprocess.run(["ffmpeg", "-hide_banner", "-encoders"], capture_output=True, text=True).stdout
    for e, args in (("h264_videotoolbox", ["-c:v", "h264_videotoolbox", "-b:v", "8M"]),
                    ("libx264", ["-c:v", "libx264", "-preset", "medium", "-crf", "18"])):
        if e not in encs:
            continue
        dst = os.path.join(frames_dir, "enc_%s.mp4" % e)
        t0 = time.time()
        r = subprocess.run(["ffmpeg", "-y", "-v", "error", "-stream_loop", "9", "-framerate", str(fps), "-i",
                            os.path.join(frames_dir, "f_%04d.png")] + args + ["-pix_fmt", "yuv420p", dst],
                           capture_output=True, text=True)
        dt = time.time() - t0
        if r.returncode:
            out.append({"encoder": e, "ok": False, "error": r.stderr[-200:]})
        else:
            n = len([f for f in os.listdir(frames_dir) if f.startswith("f_")]) * 10
            out.append({"encoder": e, "ok": True, "frames_per_second": round(n / dt, 1), "mb": round(os.path.getsize(dst) / 1e6, 2)})
    return out


def main(argv=None):
    argv = list(sys.argv[1:] if argv is None else argv)
    from common import blender_cmd, load_config
    cfg = load_config()
    prof = cfg["profile"]["blender"]
    frames = int(argv[argv.index("--frames") + 1]) if "--frames" in argv else 12
    b = blender_cmd()
    work = os.path.join(ROOT, "output", "benchmark")
    os.makedirs(work, exist_ok=True)
    sj = os.path.join(work, "scene.json")
    json.dump(bench_scene(frames), open(sj, "w"), indent=1)
    pv = prof["preview"]
    pct = pv.get("percentage", 100) / 100.0
    runs = [("EEVEE preview", ["--quality", "preview", "--res", "%dx%d" % (int(pv["resolution_x"] * pct), int(pv["resolution_y"] * pct)),
                               "--samples", str(prof["quality"]["preview_samples"])]),
            ("EEVEE 720p review", ["--quality", "preview", "--res", "1280x720", "--samples", str(prof["quality"]["preview_samples"])])]
    if "--quick" not in argv:
        st = prof["standard"]
        runs.append(("EEVEE final 1080p", ["--quality", "final", "--res", "%dx%d" % (st["resolution_x"], st["resolution_y"]),
                                           "--samples", str(prof["quality"]["final_samples"])]))
    if "--cycles" in argv:
        runs.append(("Cycles CPU 720p", ["--engine", "cycles", "--device", "CPU", "--res", "1280x720", "--samples", "32"]))
        runs.append(("Cycles GPU 720p", ["--engine", "cycles", "--device", "GPU", "--res", "1280x720", "--samples", "32"]))
    results = []
    for name, extra in runs:
        print("benchmark: %s (%d frames)..." % (name, frames), flush=True)
        res = run_one(name, b, sj, os.path.join(work, name.replace(" ", "_")), extra)
        if res["ok"]:
            spf = res["seconds_per_frame"]
            res["estimate_60s_minutes"] = round(spf * 24 * 60 / 60, 1)
            res["estimate_15min_hours"] = round(spf * 24 * 900 / 3600, 1)
        results.append(res)
        print("   " + (("%.2f s/frame, peak memory %.0f%%, 60 s video ~%.0f min, 15 min video ~%.1f h"
                        % (res["seconds_per_frame"], res["peak_memory_percent"], res["estimate_60s_minutes"], res["estimate_15min_hours"]))
                       if res["ok"] else "FAILED: " + res["error"][-300:]), flush=True)
    ok = [r for r in results if r["ok"]]
    enc = encoders(os.path.join(work, ok[-1]["name"].replace(" ", "_")), 24) if ok else []
    for e in enc:
        print("encoder %-18s %s" % (e["encoder"], ("%.0f frames/s, %.1f MB" % (e["frames_per_second"], e["mb"])) if e["ok"] else "FAILED"))
    gpu = next((r for r in ok if r["name"].startswith("Cycles GPU")), None)
    cpu = next((r for r in ok if r["name"].startswith("Cycles CPU")), None)
    rec = {"engine": "EEVEE"}
    if gpu and cpu:
        rec["cycles_gpu_vs_cpu"] = round(cpu["seconds_per_frame"] / gpu["seconds_per_frame"], 2)
    good_enc = [e for e in enc if e["ok"]]
    if good_enc:
        rec["encoder"] = max(good_enc, key=lambda e: e["frames_per_second"])["encoder"]
    out = {"time": time.strftime("%Y-%m-%d %H:%M"), "profile": cfg["profile_name"], "frames": frames,
           "results": results, "encoders": enc, "recommendation": rec}
    json.dump(out, open(os.path.join(ROOT, "output", "benchmark.json"), "w"), indent=1)
    print("saved output/benchmark.json; recommendation: %s" % rec)
    return out


if __name__ == "__main__":
    main()
