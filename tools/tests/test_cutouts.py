"""Checks for the comic style (free 2D characters). No Blender needed except the last check (skipped without it).

    python tools/tests/test_cutouts.py
"""
import glob
import json
import math
import os
import sys

import numpy as np
from PIL import Image

ROOT = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
sys.path[:0] = [os.path.join(ROOT, "tools"), os.path.join(ROOT, "bounce", "core"), os.path.join(ROOT, "bounce", "tools"),
                os.path.join(ROOT, "bounce", "camera"), os.path.join(ROOT, "bounce", "moves")]
import cutout_cast as CC  # noqa: E402

fails = []


def check(ok, what):
    print(("  PASS  " if ok else "  FAIL  ") + what)
    if not ok:
        fails.append(what)


def picture_ok(path):
    """Transparent corners, some ink (near-black) pixels, and a real drawing (not empty)."""
    a = np.asarray(Image.open(path).convert("RGBA"))
    corners = [a[0, 0, 3], a[0, -1, 3], a[-1, 0, 3], a[-1, -1, 3]]
    solid = a[..., 3] > 200
    ink = solid & (a[..., :3].max(axis=2) < 60)
    return max(corners) == 0 and solid.mean() > 0.05 and ink.sum() > 50


names = sorted(os.path.basename(os.path.dirname(p)) for p in glob.glob(os.path.join(CC.AV, "*", "avatar.json")))
CC.ensure(names)

# 1. every character: 5 views x 6 parts, transparent background, ink outline
bad = []
for n in names:
    for v in CC.VIEWS:
        for p in CC.PARTS:
            f = os.path.join(CC.OUT, n, v, p + ".png")
            if not os.path.exists(f) or not picture_ok(f):
                bad.append(f)
check(not bad, "all %d characters x %d views x %d parts drawn, transparent, inked (%d bad%s)" %
      (len(names), len(CC.VIEWS), len(CC.PARTS), len(bad), (": " + bad[0]) if bad else ""))

# 2. faces: the same names as the 3D faces, so face swaps work unchanged
want = sorted(os.path.basename(f)[:-4] for f in glob.glob(os.path.join(ROOT, "assets", "generated", "faces", "*.png")))
have = sorted(os.path.basename(f)[:-4] for f in glob.glob(os.path.join(CC.OUT, "faces", "*.png")))
check(want == have, "faces: %d emotions, same names as assets/generated/faces" % len(have))
a = np.asarray(Image.open(os.path.join(CC.OUT, "faces", "happy.png")))
check(a[0, 0, 3] == 0 and (a[..., 3] > 200).sum() > 100, "a face picture is transparent around the features")

# 3. spec.json + meta.json
specs = [json.load(open(os.path.join(CC.OUT, n, "spec.json"))) for n in names]
check(all(s["skin"].startswith("#") and len(s["shirt"]) == 7 for s in specs), "every spec.json has hex colours")
meta = json.load(open(os.path.join(CC.OUT, names[0], "meta.json")))
check(meta["version"] == CC.VERSION and set(meta["cards"]) == set(CC.PARTS), "meta.json: version and card sizes")
by = {s["name"]: s for s in specs}
if "santa" in by:
    check(by["santa"]["beard"] == "full", "santa gets a beard (read from his 3D accessories)")
if "lunchlady" in by:
    check(by["lunchlady"]["hat"] == "chef", "the lunch lady gets a chef hat")
if "mrsclaus" in by:
    check(by["mrsclaus"]["glasses"] is True, "Mrs Claus gets glasses")

# 4. a hand-edited spec is kept (auto: false) and redrawn with the new colour
n = names[0]
sp = os.path.join(CC.OUT, n, "spec.json")
orig = open(sp).read()
try:
    s = json.loads(orig)
    s.update(auto=False, shirt="#00ff00")
    json.dump(s, open(sp, "w"))
    CC.build(n, redo=True)
    s2 = json.load(open(sp))
    t = np.asarray(Image.open(os.path.join(CC.OUT, n, "front", "Torso.png")).convert("RGB")).reshape(-1, 3)
    check(s2["shirt"] == "#00ff00" and ((t[:, 1] > 230) & (t[:, 0] < 30)).sum() > 1000,
          "a hand-edited spec.json is kept and used (--redo)")
finally:
    open(sp, "w").write(orig)
    CC.build(n, redo=True)

# 5. the bake carries the style; the default bake does not change
import anim  # noqa: E402
S = anim.Scene("t", duration=0.5)
S.actor("a", avatar=names[0])
check("chars" not in S.bake(12), "default bake has no 'chars' key (3D characters, unchanged)")
S.chars = "cutout"
check(S.bake(12).get("chars") == "cutout", "comic bake says chars = cutout")

# 6. comic camera rules
import shot_check  # noqa: E402


class Cam:
    def __init__(self, kind="shot", el=0.0, dist=10.0, fov=40.0):
        self.info = dict(kind=kind, frame=dict(el=el, dist=dist, fov=fov))


S1 = anim.Scene("r", duration=6.0)
S1.cuts = [(0.0, Cam()), (3.0, Cam())]
m = shot_check.comic_rules([S1])
check(len(m) == 5, "rules fire: 2 long shots + no top-down, over-the-shoulder, extreme close-up (%d)" % len(m))
S2 = anim.Scene("r", duration=6.0)
S2.cuts = [(0.0, Cam(el=78)), (2.0, Cam(kind="ots")), (4.0, Cam(dist=5.0, fov=40))]
check(shot_check.comic_rules([S2]) == [], "rules quiet when every shot type is there and shots are <= 2 s")

# 7. the view the renderer picks (needs Blender's Python: skipped without it)
try:
    sys.path.insert(0, os.path.join(ROOT, "blender"))
    import cutout_import as CI
except Exception:
    print("  SKIP  view choice (Blender's bpy not importable here)")
else:
    vi = lambda cam, yaw: CI.view_index(cam, (0, 0, 0), math.radians(yaw))[0]   # noqa: E731
    check(vi((0, 10, 3), 0) == 0, "camera in front -> front card")
    check(vi((10, 0, 3), 0) == 2, "camera on the actor's right -> right side card")
    check(vi((0, -10, 3), 0) == 4, "camera behind -> back card")
    check(vi((-10, 0, 3), 0) == 6, "camera on the left -> left side (mirrored) card")
    check(vi((0, 10, 3), 90) == 2, "actor turned left 90 deg, camera at +y -> sees the right side")

print("\n%s: %d failure(s)" % ("OK" if not fails else "FAILED", len(fails)))
sys.exit(1 if fails else 0)
