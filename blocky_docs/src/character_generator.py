"""Character registry: every person in every video comes from assets/characters/<id>.json.

Why: the same character must look the same in every scene (and every video). Blender rebuilds each character
from its registry file (blender/generate_character.py), so consistency is guaranteed as long as the file is
valid and unchanged. This module validates the files, fingerprints them, and checks that a project uses the
same version of each character in all its scenes (a change mid-project is reported).

    python blocky_docs/src/character_generator.py list
    python blocky_docs/src/character_generator.py check
    python blocky_docs/src/character_generator.py new <id> --like legionary     (copy as a starting point)
"""
import hashlib
import json
import os
import re
import sys

from common import ASSETS, Stop, read_json, write_json

REG = os.path.join(ASSETS, "characters")
REQUIRED = ["id", "name", "skin"]
ENUMS = {
    "hair_style": {"short", "long", "bald", "topknot"},
    "beard": {None, "short", "full"},
    "armor": {"none", "segmentata", "mail", "cuirass"},
    "helmet": {"none", "galea", "general"},
    "shield": {"none", "scutum", "round"},
    "weapon": {"none", "pilum", "spear", "framea", "gladius", "eagle", "scroll", "torch"},
    "legs": {"bare", "trousers"},
    "tunic_pattern": {"plain", "leopard", "stripes", "fur"},
    "sleeves": {"short", "long"},
}
HEX = re.compile(r"^#[0-9a-fA-F]{6}$")


def ids():
    return sorted(f[:-5] for f in os.listdir(REG) if f.endswith(".json"))


def load(cid):
    p = os.path.join(REG, cid + ".json")
    if not os.path.exists(p):
        raise Stop("no character %r in the registry (have: %s)" % (cid, ", ".join(ids())))
    return read_json(p)


def fingerprint(spec):
    return hashlib.sha1(json.dumps(spec, sort_keys=True).encode()).hexdigest()[:10]


def validate(spec):
    probs = []
    cid = spec.get("id", "?")
    for k in REQUIRED:
        if not spec.get(k):
            probs.append("%s: missing %r" % (cid, k))
    for k, v in spec.items():
        if k in ENUMS and v not in ENUMS[k]:
            probs.append("%s: %s=%r (allowed: %s)" % (cid, k, v, ", ".join(str(x) for x in ENUMS[k])))
        if isinstance(v, str) and v.startswith("#") and not HEX.match(v):
            probs.append("%s: %s=%r is not a #rrggbb colour" % (cid, k, v))
    return probs


def check_all():
    probs = []
    for cid in ids():
        s = load(cid)
        if s.get("id") != cid:
            probs.append("%s.json: its id is %r" % (cid, s.get("id")))
        probs += validate(s)
    return probs


def consistency(scenes, manifest_path):
    """Record each character's fingerprint the first time a project uses it; report later changes."""
    man = read_json(manifest_path) if os.path.exists(manifest_path) else {}
    used = {}
    for sc in scenes:
        for ch in sc.get("characters", []):
            refs = ch["ref"] if isinstance(ch["ref"], list) else [ch["ref"]]
            refs += [e["ref"] for e in ch.get("extras", [])]
            for r in refs:
                used.setdefault(r, []).append(sc["id"])
    probs = []
    for r, scs in used.items():
        fp = fingerprint(load(r))
        old = man.get(r, {}).get("fingerprint")
        if old and old != fp:
            probs.append("character %r changed since this project's first render (scenes %s): re-render them all, "
                         "or restore the old file" % (r, ", ".join(sorted(set(man[r]["scenes"]) | set(scs)))))
        man[r] = {"fingerprint": old or fp, "scenes": sorted(set(scs))}
    write_json(manifest_path, man)
    return probs, used


def new(cid, like):
    p = os.path.join(REG, cid + ".json")
    if os.path.exists(p):
        raise Stop("%s already exists" % p)
    s = dict(load(like))
    s.update(id=cid, name=cid.replace("_", " ").title(), version=1)
    write_json(p, s)
    return p


if __name__ == "__main__":
    a = sys.argv[1:]
    if a[:1] == ["list"]:
        for c in ids():
            s = load(c)
            print("%-20s %-34s %s" % (c, s.get("name", ""), s.get("role", "")))
    elif a[:1] == ["new"]:
        print(new(a[1], a[a.index("--like") + 1] if "--like" in a else "legionary"))
    else:
        pr = check_all()
        print("\n".join(pr) if pr else "characters: %d valid" % len(ids()))
        sys.exit(1 if pr else 0)
