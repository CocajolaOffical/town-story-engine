"""Animation planning and checks (the motion itself is made in Blender by blender/animate_character.py).

Knows the available actions (walk/march/run/sneak gaits for moves; talk, point, salute, raise, throw,
shield_up, brace, cheer, look, nod, sit, kneel, stagger, despair, lament, idle for actions) by reading the
Blender module, so the two never disagree.

resolve_times(scene, duration): turns "40%" into seconds once the scene's length is known.
check(scene): every action exists, timings sit inside the scene, moves use a known gait, characters exist.
"""
import os
import re

from common import BLENDER_DIR
import character_generator

_SRC = open(os.path.join(BLENDER_DIR, "animate_character.py")).read()
ACTIONS = sorted(set(re.findall(r"def _a_(\w+)\(", _SRC)))
GAITS = sorted(set(re.findall(r'^    "(\w+)": \(', _SRC, re.M)))


def _t(v, dur):
    if isinstance(v, str) and v.endswith("%"):
        return round(float(v[:-1]) / 100.0 * dur, 3)
    return v


def resolve_times(sc, dur):
    """Return a copy of the scene's characters/effects/text/sfx with percentages turned into seconds."""
    def fix(d, keys):
        for k in keys:
            if k in d:
                d[k] = _t(d[k], dur)
    for ch in sc.get("characters", []):
        fix(ch, ("start",))
        for a in ch.get("actions", []):
            fix(a, ("from", "to"))
        for m in ch.get("moves", []):
            fix(m, ("t",))
    for e in sc.get("effects", []):
        if isinstance(e, dict):
            fix(e, ("t0", "t1"))
    for x in sc.get("text", []):
        fix(x, ("at", "dur"))
    sc["sfx"] = [[s[0], _t(s[1], dur)] + list(s[2:]) for s in sc.get("sfx", [])]
    return sc


def check(sc):
    probs = []
    dur = sc.get("duration", 1e9)
    have = set(character_generator.ids())
    ids = set()
    for ch in sc.get("characters", []):
        if ch.get("id") in ids:
            probs.append("%s: two characters called %r" % (sc["id"], ch.get("id")))
        ids.add(ch.get("id"))
        refs = ch["ref"] if isinstance(ch["ref"], list) else [ch["ref"]]
        refs += [e["ref"] for e in ch.get("extras", [])]
        for r in refs:
            if r not in have:
                probs.append("%s: %s uses unknown character %r" % (sc["id"], ch["id"], r))
        for a in ch.get("actions", []):
            if a.get("do") not in ACTIONS:
                probs.append("%s: %s: unknown action %r (have: %s)" % (sc["id"], ch["id"], a.get("do"), ", ".join(ACTIONS)))
            f, t = a.get("from", 0), a.get("to", dur)
            if isinstance(f, (int, float)) and isinstance(t, (int, float)):
                if f < 0 or t > dur + 0.01 or t <= f:
                    probs.append("%s: %s: action %s runs %.1f-%.1f s outside the scene (0-%.1f s)"
                                 % (sc["id"], ch["id"], a.get("do"), f, t, dur))
            if a.get("do") in ("point", "throw", "look") and "at" not in a:
                probs.append("%s: %s: %s needs 'at'" % (sc["id"], ch["id"], a["do"]))
        for m in ch.get("moves", []):
            if m.get("gait", "walk") not in GAITS:
                probs.append("%s: %s: unknown gait %r (have: %s)" % (sc["id"], ch["id"], m.get("gait"), ", ".join(GAITS)))
    return probs
