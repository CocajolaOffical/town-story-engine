"""Camera planning and checks (the moves themselves are made in Blender by blender/camera_rig.py).

Presets: establishing, wide, medium, close, tracking, dolly_in, dolly_out, orbit, crane_up, low_angle,
over_shoulder (read from the Blender module). This module:
  - fills in a camera when a scene has none, by section (hook: establishing; climax: low_angle/tracking...);
  - checks presets and subjects;
  - checks shot variety across the video: the same preset on the same subject twice in a row is reported,
    and long runs without a close or medium shot are flagged (documentaries need faces, not only wides).
"""
import os
import re

from common import BLENDER_DIR

_SRC = open(os.path.join(BLENDER_DIR, "camera_rig.py")).read()
PRESETS = sorted(set(re.findall(r'preset == "(\w+)"', _SRC)) |
                 {w for grp in re.findall(r'preset in \(([^)]*)\)', _SRC) for w in re.findall(r'"(\w+)"', grp)})

DEFAULTS = {
    "hook": {"preset": "establishing"},
    "context": {"preset": "medium"},
    "investigation": {"preset": "tracking"},
    "climax": {"preset": "low_angle", "handheld": 0.5},
    "ending": {"preset": "crane_up"},
}


def default_for(sc):
    cam = dict(DEFAULTS.get(sc.get("section"), {"preset": "wide"}))
    chars = sc.get("characters", [])
    if chars:
        cam["subject"] = chars[0]["id"]
    return cam


def check(sc, anchors):
    cam = sc.get("camera") or {}
    probs = []
    if cam.get("preset") not in PRESETS:
        probs.append("%s: unknown camera preset %r (have: %s)" % (sc["id"], cam.get("preset"), ", ".join(PRESETS)))
    if cam.get("preset") == "over_shoulder" and "from" not in cam:
        probs.append("%s: over_shoulder needs 'from' (whose shoulder)" % sc["id"])
    if cam.get("preset") == "tracking":
        subj = cam.get("subject")
        moving = any(c["id"] == subj and c.get("moves") for c in sc.get("characters", []))
        if not moving:
            probs.append("%s: a tracking shot needs a moving subject" % sc["id"])
    return probs


def variety(scenes):
    probs = []
    prev = None
    for sc in scenes:
        cam = sc.get("camera", {})
        key = (cam.get("preset"), str(cam.get("subject")), sc.get("environment", {}).get("id"))
        if prev and key == prev:
            probs.append("%s: same shot as the scene before (%s on %s)" % (sc["id"], key[0], key[1]))
        prev = key
    run = 0
    for sc in scenes:
        p = sc.get("camera", {}).get("preset")
        run = 0 if p in ("medium", "close", "over_shoulder", "dolly_in") else run + sc.get("duration", 6)
        if run > 45:
            probs.append("%s: no medium or close shot for %d s" % (sc["id"], run))
            run = 0
    return probs
