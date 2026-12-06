"""Make every pin land on its exact second (tutorial step 4), WITHOUT blending frames (tutorial lesson 1).

    python pins/retime.py <clip dir>                   every clip: clips/<id>_raw.mp4 -> clips/<id>.mp4 + retime.json

The video model hits each pin, but a little early or late. This finds each pin inside the clip (the frame that looks
most like the pin picture, searched near where it should be and kept in order), then stretches or squeezes time
between pins so pin n is shown exactly at its second.

The new timeline is built ONLY from whole real frames: a frame is shown twice (slow down) or skipped (speed up).
Two frames are never mixed together. In the tutorial, mixing frames made the video smeared and measurably about
25 % less moving than the reference; pins/measure.py checks for it.
"""
import json
import os
import subprocess
import sys

import cv2
import numpy as np

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)


# ---- video in / out -------------------------------------------------------------------------------------------
def read_video(path):
    cap = cv2.VideoCapture(path)
    fps = cap.get(cv2.CAP_PROP_FPS) or 24.0
    frames = []
    while True:
        ok, f = cap.read()
        if not ok:
            break
        frames.append(f)
    cap.release()
    if not frames:
        raise RuntimeError("could not read any frames from " + path)
    return frames, float(fps)


def write_video(frames, fps, path, crf=16):
    h, w = frames[0].shape[:2]
    p = subprocess.Popen(["ffmpeg", "-y", "-loglevel", "error", "-f", "rawvideo", "-pix_fmt", "bgr24",
                          "-s", "%dx%d" % (w, h), "-r", str(fps), "-i", "-", "-an", "-c:v", "libx264",
                          "-crf", str(crf), "-preset", "medium", "-pix_fmt", "yuv420p", path], stdin=subprocess.PIPE)
    for f in frames:
        p.stdin.write(np.ascontiguousarray(f).tobytes())
    p.stdin.close()
    if p.wait():
        raise RuntimeError("ffmpeg could not write " + path)


# ---- finding pins ---------------------------------------------------------------------------------------------
def signature(img, size=(48, 84)):
    g = cv2.cvtColor(img, cv2.COLOR_BGR2GRAY) if img.ndim == 3 else img
    g = cv2.resize(g, size, interpolation=cv2.INTER_AREA).astype(np.float32).ravel()
    g -= g.mean()
    return g / (np.linalg.norm(g) + 1e-6)


def find_pins(frames, pins, times, fps, window=1.5):
    """-> list of source frame indices, one per pin, strictly increasing, best total likeness.
    Each pin is searched within +-window s of its planned time (whole clip if nothing fits)."""
    sf = np.stack([signature(f) for f in frames])
    n = len(frames)
    sims = []
    for img, t in zip(pins, times):
        s = sf @ signature(img)
        lo, hi = max(0, int((t - window) * fps)), min(n, int((t + window) * fps) + 1)
        mask = np.full(n, -np.inf)
        mask[lo:hi] = 0 if hi > lo else -np.inf
        if hi <= lo:
            mask[:] = 0
        sims.append(s + mask)
    # dynamic programming: choose i_0 < i_1 < ... maximising the summed likeness
    k = len(pins)
    best = np.full((k, n), -np.inf)
    back = np.zeros((k, n), int)
    best[0] = sims[0]
    for j in range(1, k):
        run_max, run_arg = -np.inf, -1
        for i in range(n):
            if i > 0 and best[j - 1][i - 1] > run_max:
                run_max, run_arg = best[j - 1][i - 1], i - 1
            if run_arg >= 0:
                best[j][i] = run_max + sims[j][i]
                back[j][i] = run_arg
    idx = [int(np.argmax(best[-1]))]
    if not np.isfinite(best[-1][idx[0]]):
        raise RuntimeError("could not place the pins in order (more pins than frames?)")
    for j in range(k - 1, 0, -1):
        idx.append(int(back[j][idx[-1]]))
    return idx[::-1]


def time_map(found_src, target_s, n_src, src_fps, n_out, out_fps):
    """-> for every output frame, the index of the REAL source frame to show (ints only, never a mix).
    Piecewise linear through the anchors (planned second -> frame where the pin really is)."""
    anchors = [(round(t * out_fps), s) for t, s in zip(target_s, found_src)]
    anchors = sorted({a: b for a, b in anchors}.items())
    if anchors[0][0] > 0:
        anchors.insert(0, (0, max(0, anchors[0][1] - round(anchors[0][0] * src_fps / out_fps))))
    if anchors[-1][0] < n_out - 1:
        a, b = anchors[-1]
        anchors.append((n_out - 1, min(n_src - 1, b + round((n_out - 1 - a) * src_fps / out_fps))))
    xs, ys = zip(*anchors)
    src = np.interp(np.arange(n_out), xs, ys)
    return [int(min(n_src - 1, max(0, round(v)))) for v in src]


def retime_clip(raw, pin_paths, times, seconds, out_fps, out_path):
    frames, fps = read_video(raw)
    pins = [cv2.imread(p) for p in pin_paths]
    found = find_pins(frames, pins, times, fps)
    n_out = int(round(seconds * out_fps))
    m = time_map(found, times, len(frames), fps, n_out, out_fps)
    write_video([frames[i] for i in m], out_fps, out_path)
    return {"src_fps": fps, "src_frames": len(frames), "out_fps": out_fps, "out_frames": n_out,
            "pins": [{"t": t, "found_at_s": round(f / fps, 3), "error_before_ms": round((f / fps - t) * 1000)}
                     for t, f in zip(times, found)],
            "map": m}


def main():
    if len(sys.argv) < 2:
        sys.exit(__doc__)
    d = sys.argv[1]
    import plan_shots as P
    from generate import pin_path
    plan = P.load(os.path.join(d, "shots.json"))
    report = {}
    for c in plan["clips"]:
        raw = os.path.join(d, "clips", c["id"] + "_raw.mp4")
        if not os.path.exists(raw):
            sys.exit("no %s yet: make the clips first" % os.path.relpath(raw))
        ps = sorted(c["pins"], key=lambda p: p["t"])
        r = retime_clip(raw, [pin_path(d, c, i) for i in range(len(ps))], [p["t"] for p in ps], c["seconds"],
                        plan.get("fps", 24), os.path.join(d, "clips", c["id"] + ".mp4"))
        report[c["id"]] = r
        print("  %s: pins were off by %s ms -> now on their seconds" %
              (c["id"], ", ".join("%+d" % p["error_before_ms"] for p in r["pins"])))
    json.dump(report, open(os.path.join(d, "retime.json"), "w"), indent=1)


if __name__ == "__main__":
    main()
