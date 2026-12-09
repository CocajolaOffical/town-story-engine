"""Free tests for the pinned-keyframe tools (no Kie.ai key, no network).

    python pins/tests/test_pins.py

1. plan_shots: the demo plan passes; broken plans are caught (gap > 2 s, action gap > 0.5 s, > 9 images,
   missing camera angles, unknown character, bad length).
2. retime: a synthetic "AI clip" whose pins come 0.3-0.6 s late is fixed so every pin lands within 1 frame of its
   second, and the output is made only of real source frames.
3. measure: the retimed clip passes; a frame-BLENDED retime of the same clip is caught (blended share up, the
   tutorial's smear bug).
4. kie: the spend limit refuses a job before anything is sent.
"""
import copy
import json
import os
import sys
import tempfile

import cv2
import numpy as np

T = os.path.dirname(os.path.abspath(__file__))
PINS = os.path.dirname(T)
ROOT = os.path.dirname(PINS)
sys.path.insert(0, PINS)
import plan_shots as P  # noqa: E402
import retime as R  # noqa: E402
import measure as M  # noqa: E402

DEMO = os.path.join(ROOT, "examples", "pin_demo", "shots.json")
ok_count = 0


def ok(cond, msg):
    global ok_count
    if not cond:
        raise AssertionError(msg)
    ok_count += 1
    print("  ok  " + msg)


# ---- 1. plan checks -------------------------------------------------------------------------------------------
def test_plan():
    plan = P.load(DEMO)
    err, warn = P.check(plan)
    ok(not err, "demo plan passes the camera rules (%d warnings)" % len(warn))

    bad = copy.deepcopy(plan)
    bad["clips"][0]["pins"] = [p for p in bad["clips"][0]["pins"] if p["t"] != 2.0]     # 4 s hole
    ok(any("no pin between" in e for e in P.check(bad)[0]), "a gap over 2 s is caught")

    bad = copy.deepcopy(plan)
    bad["clips"][0]["action"] = True
    ok(any("action clip" in e for e in P.check(bad)[0]), "an action clip with pins 2 s apart is caught")

    bad = copy.deepcopy(plan)
    bad["clips"][0]["pins"] = [dict(bad["clips"][0]["pins"][i % 6], t=i * 1.0) for i in range(11)]
    ok(any("at most 9" in e for e in P.check(bad)[0]), "more than 9 images in one clip is caught")

    bad = copy.deepcopy(plan)
    for p in bad["clips"][0]["pins"]:
        if p["angle"] == "eyes":
            p["angle"] = "close"
    ok(any("'eyes' shot" in e for e in P.check(bad)[0]), "a video with no push-into-the-eyes shot is caught")

    bad = copy.deepcopy(plan)
    bad["clips"][0]["pins"][1]["characters"] = ["ghost"]
    ok(any("ghost" in e for e in P.check(bad)[0]), "a character with no description is caught")

    bad = copy.deepcopy(plan)
    bad["clips"][0]["seconds"] = 20
    ok(any("4 to 15" in e for e in P.check(bad)[0]), "a clip longer than the video model allows is caught")

    pr = P.clip_prompt(plan, plan["clips"][0])
    ok("image 1 at 0.0 s" in pr and "image 6 at 10.0 s" in pr, "clip prompt says which image lands at which second")
    ok("Image 7 is the character sheet of keeper" in pr, "clip prompt numbers the character sheet after the pins")
    i1, i2 = pr.find("turns the lamp on"), pr.find("blinks back")
    ok(0 < i1 < i2, "clip prompt keeps cause before effect")


# ---- 2/3. retime + measure on a synthetic clip ----------------------------------------------------------------
W, H, SEC, FPS = 270, 480, 8, 24
rng = np.random.default_rng(7)
WORLD = cv2.GaussianBlur((rng.random((H + 200, 3 * W)) * 255).astype(np.uint8), (0, 0), 3)
WORLD = cv2.cvtColor(WORLD, cv2.COLOR_GRAY2BGR)


def scene(u):
    """u in 0..1: the camera pans across the world and a white ball rises. Every u gives a different picture."""
    x = int(u * (WORLD.shape[1] - W))
    y = int(u * 200)
    f = WORLD[y:y + H, x:x + W].copy()
    cv2.circle(f, (W // 2, int(H * (0.8 - 0.6 * u))), 30, (255, 255, 255), -1)
    return f


def test_retime_and_measure():
    tmp = tempfile.mkdtemp()
    n = SEC * FPS
    # the "AI clip": same motion but late (u = s^1.6): the pin for 4.0 s shows up around 4.6 s
    raw = [scene((i / (n - 1)) ** 1.6) for i in range(n)]
    times = [0.0, 2.0, 4.0, 6.0, 8.0]
    pins = [scene(t / SEC) for t in times]
    raw_path = os.path.join(tmp, "c1_raw.mp4")
    R.write_video(raw, FPS, raw_path)
    pin_paths = []
    for i, p in enumerate(pins):
        pin_paths.append(os.path.join(tmp, "p%d.png" % i))
        cv2.imwrite(pin_paths[-1], p)

    frames, fps = R.read_video(raw_path)
    found = R.find_pins(frames, pins, times, fps)
    late = [round((f / fps - t) * 1000) for f, t in zip(found, times)]
    ok(max(late) > 300, "synthetic clip really is late before retime (%s ms)" % late)

    out_path = os.path.join(tmp, "c1.mp4")
    rep = R.retime_clip(raw_path, pin_paths, times, SEC, FPS, out_path)
    m = rep["map"]
    ok(all(isinstance(i, int) and 0 <= i < len(frames) for i in m), "every output frame is one real source frame")
    ok(len(m) == n, "output has exactly %d frames (%d s at %d fps)" % (n, SEC, FPS))

    r = M.measure_clip(raw_path, out_path, pin_paths, times)
    lim = 1000 / FPS
    ok(max(abs(e) for e in r["pin_error_ms"]) <= lim + 1,
       "after retime every pin is within 1 frame of its second (%s ms)" % r["pin_error_ms"])
    ok(r["blended"] <= 0.02, "retimed clip has no blended frames (%.1f %%)" % (100 * r["blended"]))
    ok(r["motion_ratio"] >= 0.9, "retimed clip keeps its motion (x%.2f)" % r["motion_ratio"])
    ok(r["sharp_ratio"] >= 0.9, "retimed clip keeps its sharpness (x%.2f)" % r["sharp_ratio"])
    ok(r["pass"], "measure says PASS for the good retime")

    # the tutorial's bug: a retime that MIXES neighbouring frames instead of picking real ones
    src = np.interp(np.arange(n), [round(t * FPS) if t < SEC else n - 1 for t in times], found)
    blended = []
    for s in src:
        a, b = int(np.floor(s)), min(len(frames) - 1, int(np.floor(s)) + 1)
        w = s - a
        if 0.2 < w < 0.8:
            blended.append(cv2.addWeighted(frames[a], 0.5, frames[b], 0.5, 0))
        else:
            blended.append(frames[int(round(s))])
    bpath = os.path.join(tmp, "c1_blend.mp4")
    R.write_video(blended, FPS, bpath)
    rb = M.measure_clip(raw_path, bpath, pin_paths, times)
    ok(rb["blended"] > 0.1, "a frame-blending retime is caught (%.0f %% blended frames)" % (100 * rb["blended"]))
    ok(not rb["pass"], "measure says FAIL for the blended retime")


# ---- 4. spend limit -------------------------------------------------------------------------------------------
def test_spend_limit():
    import kie
    tmp = tempfile.mkdtemp()
    ledger = os.path.join(tmp, "cost.json")
    json.dump({"jobs": [{"task": "x", "usd": 4.8}]}, open(ledger, "w"))
    k = kie.Kie(ledger=ledger, max_usd=5, key="test-not-a-real-key")
    sent = []
    k._req = lambda *a, **kw: sent.append(a) or {"code": 200, "data": {"taskId": "t"}}
    try:
        k.create("minimax-h3/reference-to-video", {}, est_usd=0.44, label="clip c1")
        ok(False, "spend limit")
    except kie.KieError as e:
        ok("limit $5.00" in str(e) and not sent, "a job that would pass max_usd is refused before it is sent")
    k.create("nano-banana-2-1", {}, est_usd=0.02, label="pin")
    ok(len(sent) == 1, "a job under the limit is sent")


if __name__ == "__main__":
    test_plan()
    test_retime_and_measure()
    test_spend_limit()
    print("all %d checks passed" % ok_count)
