"""Measure, don't guess (tutorial: "Don't ask Claude if it looks good. Make it measure. You can't fix an opinion,
you can fix a number.").

    python pins/measure.py <clip dir>          every clip: raw vs retimed -> measure.json + PASS/FAIL lines

Numbers per clip:
  sharpness   mean variance of the Laplacian (edge strength). Retimed / raw should stay >= 0.9.
  motion      mean optical-flow speed in pixels per SECOND (so 24 and 30 fps compare fairly). Retimed / raw should
              stay >= 0.9: the tutorial's frame-blending bug showed up as about 25 % less motion.
  blended     share of frames that look like a mix of their two neighbours (ghosting). Must be ~0.
  pin error   each pin found again in the RETIMED clip: how far (ms) from its planned second. Must be <= 1.5 frames.
The thresholds are my choices, not the tutorial's (it gives no numbers besides the 25 %).
"""
import json
import os
import sys

import cv2
import numpy as np

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
from retime import find_pins, read_video  # noqa: E402

LIMITS = {"sharp_ratio": 0.9, "motion_ratio": 0.9, "blended": 0.02, "pin_err_frames": 1.5}


def _grey(f, w):
    g = cv2.cvtColor(f, cv2.COLOR_BGR2GRAY)
    return cv2.resize(g, (w, int(w * g.shape[0] / g.shape[1])), interpolation=cv2.INTER_AREA)


def sharpness(frames, step=2):
    return float(np.mean([cv2.Laplacian(_grey(f, 540), cv2.CV_64F).var() for f in frames[::step]]))


def motion(frames, fps):
    g = [_grey(f, 270) for f in frames]
    mags = []
    for a, b in zip(g, g[1:]):
        flow = cv2.calcOpticalFlowFarneback(a, b, None, 0.5, 3, 15, 3, 5, 1.2, 0)
        mags.append(np.linalg.norm(flow, axis=2).mean())
    return float(np.mean(mags) * fps) if mags else 0.0


def blended_share(frames, min_change=2.0):
    """Share of frames that are a MIX of their neighbours. For each frame we build two guesses of the moment
    between its neighbours: the plain average (what a blend looks like: double edges) and the previous frame moved
    half way along the optical flow (what a real in-between frame looks like). A frame much closer to the plain
    average than to the moved one is a blend. Repeated frames and still moments are skipped (repeats are fine).
    A blend also has doubled, softer edges: a frame clearly less sharp than the sharpest real frame near it
    (within 2 frames) counts too. Either sign is enough."""
    g = [_grey(f, 270) for f in frames]
    sharp = [cv2.Laplacian(_grey(f, 540), cv2.CV_64F).var() for f in frames]
    h, w = g[0].shape
    gx, gy = np.meshgrid(np.arange(w, dtype=np.float32), np.arange(h, dtype=np.float32))
    hits, tested = 0, 0
    for i in range(1, len(g) - 1):
        p, c, n = g[i - 1], g[i], g[i + 1]
        pf, cf, nf = p.astype(np.float32), c.astype(np.float32), n.astype(np.float32)
        if np.abs(pf - nf).mean() < min_change or np.abs(cf - pf).mean() < 0.5 or np.abs(cf - nf).mean() < 0.5:
            continue
        tested += 1
        near = [sharp[j] for j in range(max(0, i - 2), min(len(g), i + 3)) if j != i]
        if sharp[i] < 0.8 * max(near):
            hits += 1
            continue
        flow = cv2.calcOpticalFlowFarneback(p, n, None, 0.5, 3, 15, 3, 5, 1.2, 0)
        mid = cv2.remap(pf, gx - 0.5 * flow[..., 0], gy - 0.5 * flow[..., 1], cv2.INTER_LINEAR,
                        borderMode=cv2.BORDER_REPLICATE)
        if np.abs(cf - (pf + nf) / 2).mean() < 0.6 * np.abs(cf - mid).mean():
            hits += 1
    return hits / max(1, tested)


def pin_errors(frames, fps, pin_imgs, times):
    found = find_pins(frames, pin_imgs, times, fps)
    return [round((f / fps - t) * 1000) for f, t in zip(found, times)]


def measure_clip(raw, out, pin_paths, times):
    rf, rfps = read_video(raw)
    of, ofps = read_video(out)
    pins = [cv2.imread(p) for p in pin_paths]
    r = {"sharpness_raw": sharpness(rf), "sharpness": sharpness(of),
         "motion_raw": motion(rf, rfps), "motion": motion(of, ofps),
         "blended": blended_share(of), "pin_error_ms": pin_errors(of, ofps, pins, times), "fps": ofps}
    r["sharp_ratio"] = r["sharpness"] / max(1e-6, r["sharpness_raw"])
    r["motion_ratio"] = r["motion"] / max(1e-6, r["motion_raw"])
    lim_ms = LIMITS["pin_err_frames"] * 1000 / ofps
    r["checks"] = {
        "sharpness kept": r["sharp_ratio"] >= LIMITS["sharp_ratio"],
        "motion kept (no smear)": r["motion_ratio"] >= LIMITS["motion_ratio"],
        "no blended frames": r["blended"] <= LIMITS["blended"],
        "pins on their second": max(abs(e) for e in r["pin_error_ms"]) <= lim_ms,
    }
    r["pass"] = all(r["checks"].values())
    return r


def main():
    if len(sys.argv) < 2:
        sys.exit(__doc__)
    d = sys.argv[1]
    import plan_shots as P
    from generate import pin_path
    plan = P.load(os.path.join(d, "shots.json"))
    rep, ok = {}, True
    for c in plan["clips"]:
        ps = sorted(c["pins"], key=lambda p: p["t"])
        r = measure_clip(os.path.join(d, "clips", c["id"] + "_raw.mp4"), os.path.join(d, "clips", c["id"] + ".mp4"),
                         [pin_path(d, c, i) for i in range(len(ps))], [p["t"] for p in ps])
        rep[c["id"]] = r
        ok &= r["pass"]
        print("  %s: sharpness x%.2f, motion x%.2f, blended %.1f %%, pin error %s ms -> %s"
              % (c["id"], r["sharp_ratio"], r["motion_ratio"], 100 * r["blended"],
                 "/".join("%+d" % e for e in r["pin_error_ms"]), "PASS" if r["pass"] else "FAIL"))
        for name, good in r["checks"].items():
            if not good:
                print("     FAIL: " + name)
    json.dump(rep, open(os.path.join(d, "measure.json"), "w"), indent=1)
    sys.exit(0 if ok else 1)


if __name__ == "__main__":
    main()
