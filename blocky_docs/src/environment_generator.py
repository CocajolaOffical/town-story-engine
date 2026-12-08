"""Environment registry: every place comes from assets/environments/<id>.json (built in Blender by
blender/generate_environment.py from the file's builder + params, so a place is identical in every scene).

Checks: the builder exists, variants name real lighting presets, anchors are well formed, and the places a
scene refers to (anchors) exist.

    python blocky_docs/src/environment_generator.py list | check
"""
import os
import re
import sys

from common import ASSETS, BLENDER_DIR, Stop, read_json

REG = os.path.join(ASSETS, "environments")


def _blender_names(fname, pattern):
    with open(os.path.join(BLENDER_DIR, fname)) as f:
        return set(re.findall(pattern, f.read()))


def builders():
    txt = open(os.path.join(BLENDER_DIR, "generate_environment.py")).read()
    m = re.search(r"BUILDERS = \{(.+?)\}", txt, re.S)
    return set(re.findall(r'"(\w+)":', m.group(1)))


def lighting_presets():
    txt = open(os.path.join(BLENDER_DIR, "lighting.py")).read()
    return set(re.findall(r'^    "(\w+)": dict\(', txt, re.M))


def ids():
    return sorted(f[:-5] for f in os.listdir(REG) if f.endswith(".json"))


def load(eid):
    p = os.path.join(REG, eid + ".json")
    if not os.path.exists(p):
        raise Stop("no environment %r (have: %s)" % (eid, ", ".join(ids())))
    return read_json(p)


def validate(spec):
    probs = []
    eid = spec.get("id")
    if spec.get("builder") not in builders():
        probs.append("%s: unknown builder %r" % (eid, spec.get("builder")))
    lp = lighting_presets()
    if spec.get("lighting") and spec["lighting"] not in lp:
        probs.append("%s: unknown lighting %r" % (eid, spec["lighting"]))
    for v, d in spec.get("variants", {}).items():
        if d.get("lighting") and d["lighting"] not in lp:
            probs.append("%s/%s: unknown lighting %r" % (eid, v, d["lighting"]))
    for k, a in spec.get("anchors", {}).items():
        if not (isinstance(a, list) and len(a) in (2, 3)):
            probs.append("%s: anchor %s must be [x, y] or [x, y, z]" % (eid, k))
    return probs


def check_all():
    probs = []
    for e in ids():
        probs += validate(load(e))
    return probs


def check_scene(sc):
    """Problems with a scene's environment reference and the anchors it names."""
    env = sc.get("environment") or {}
    probs = []
    if env.get("id") not in ids():
        return ["%s: unknown environment %r" % (sc["id"], env.get("id"))]
    spec = load(env["id"])
    if env.get("variant") and env["variant"] not in spec.get("variants", {}):
        probs.append("%s: environment %s has no variant %r (has: %s)" % (sc["id"], env["id"], env["variant"],
                                                                       ", ".join(spec.get("variants", {}))))
    names = set(spec.get("anchors", {})) | {c["id"] for c in sc.get("characters", [])}

    def walk(v):
        if isinstance(v, str) and not v.endswith("%") and not re.match(r"^[\d.]+$", v):
            yield v
        elif isinstance(v, dict):
            for k, x in v.items():
                if k in ("at", "to", "from", "subject", "face"):
                    yield from walk(x)
        elif isinstance(v, list):
            for x in v:
                yield from walk(x)
    refs = set()
    for part in ("characters", "props", "effects", "camera", "labels"):
        refs |= set(walk(sc.get(part)))
    for r in sorted(refs):
        if r not in names:
            probs.append("%s: %r is neither an anchor of %s nor a character of the scene" % (sc["id"], r, env["id"]))
    return probs


if __name__ == "__main__":
    if sys.argv[1:2] == ["list"]:
        for e in ids():
            s = load(e)
            print("%-14s variants: %-30s %s" % (e, ", ".join(s.get("variants", {})), s.get("description", "")[:70]))
    else:
        pr = check_all()
        print("\n".join(pr) if pr else "environments: %d valid" % len(ids()))
        sys.exit(1 if pr else 0)
