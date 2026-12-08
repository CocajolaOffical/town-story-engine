"""Voxel characters with a real armature (runs inside Blender).

    build(spec, name)  ->  armature object (the mesh is its child, skinned with an Armature modifier)

A character is made from its registry file (blocky_docs/assets/characters/<id>.json, checked by
src/character_generator.py), so every scene rebuilds the SAME person: same proportions, colours and kit.
Proportions (voxels of 0.062 m, the character faces +Y, origin between the feet):

    legs  z 0..11  (leg.L x -4..-1, leg.R x 0..3)      torso z 12..20 (x -4..3, y -2..1)
    arms  z 10..20 (arm.L x -7..-5, arm.R x 4..6)      head  z 21..28 (x -4..3, y -4..3; face on +Y)

Bones: root, torso, head, arm.L, arm.R, leg.L, leg.R. Rest rolls are set so that, for every bone,
+X rotation swings it forward (limbs) or bends it forward (torso, head); see animate_character.py.

Standalone (a lineup picture of every registered character, to check the look):
    blender -b --python blocky_docs/blender/generate_character.py -- lineup <out.png> [--res 1280x720]
"""
import json
import math
import os
import sys
import zlib

import bpy
from mathutils import Vector

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import voxel  # noqa: E402
from voxel import Grid, hex_lin, mix, shade  # noqa: E402

V = 0.062                       # voxel size (m)
HERE = os.path.dirname(os.path.abspath(__file__))
REG = os.path.join(os.path.dirname(HERE), "assets", "characters")
GROUPS = ["root", "torso", "head", "arm.L", "arm.R", "leg.L", "leg.R"]
G = {n: i for i, n in enumerate(GROUPS)}

BONES = {   # name: (head, tail, parent) in voxel units
    "root": ((0, 0, 0), (0, 0, 3), None),
    "torso": ((0, 0, 12), (0, 0, 21), "root"),
    "head": ((0, 0, 21), (0, 0, 28), "torso"),
    "arm.L": ((-5.5, 0, 19.5), (-5.5, 0, 10), "torso"),
    "arm.R": ((5.5, 0, 19.5), (5.5, 0, 10), "torso"),
    "leg.L": ((-2, 0, 12), (-2, 0, 0), "root"),
    "leg.R": ((2, 0, 12), (2, 0, 0), "root"),
}


def load_spec(cid):
    p = os.path.join(REG, cid + ".json")
    with open(p) as f:
        return json.load(f)


def _h(i, j, k, s=0):
    """Stable pseudo-random 0..1 per voxel (patterns that don't change between renders)."""
    x = math.sin(i * 12.9898 + j * 78.233 + k * 37.719 + s * 4.581) * 43758.5453
    return x - math.floor(x)


def _pattern(spec, base_hex):
    base = hex_lin(base_hex)
    pat = spec.get("tunic_pattern", "plain")
    if pat == "leopard":
        dark, mid = hex_lin("#3b2414"), shade(base, 0.75)

        def f(i, j, k):
            h = _h(i // 2, j // 2, k // 2, 7)
            return dark if h < 0.16 else (mid if h < 0.3 else base)
        return f
    if pat == "stripes":
        alt = hex_lin(spec.get("pattern_color", "#d8cba8"))
        return lambda i, j, k: alt if k % 3 == 0 else base
    if pat == "fur":
        return lambda i, j, k: shade(base, 0.7 + 0.5 * _h(i, j, k, 3))
    return lambda i, j, k: base


def _torso(g, s):
    tunic = _pattern(s, s.get("tunic", "#8a6a4a"))
    armor = s.get("armor", "none")
    met = hex_lin(s.get("armor_color", "#8f9296"))
    g.box(-4, 3, -2, 1, 12, 20, tunic, G["torso"])
    if armor == "segmentata":       # bands of plate over the chest and back
        def seg(i, j, k):
            return shade(met, 0.55) if k % 2 == 0 else met
        g.box(-4, 3, -2, 1, 15, 20, seg, G["torso"], mat=1)
    elif armor == "mail":
        g.box(-4, 3, -2, 1, 14, 20, lambda i, j, k: shade(met, 0.7 + 0.45 * _h(i, j, k, 5)), G["torso"], jitter=0, mat=1)
    elif armor == "cuirass":        # moulded bronze, with leather strips (pteruges) below
        g.box(-4, 3, -2, 1, 14, 20, met, G["torso"], mat=1)
        g.put(-1, 2, 18, shade(met, 1.2), G["torso"], mat=1); g.put(0, 2, 18, shade(met, 1.2), G["torso"], mat=1)
        for i in range(-4, 4):
            for j in (-2, 1):
                if i % 2 == 0:
                    g.box(i, i, j, j, 12, 13, "#6a3f22", G["torso"])
    if s.get("toga"):
        white, band = hex_lin(s.get("toga_color", "#e9e4d6")), hex_lin(s.get("toga_band", "#5b2a6e"))
        g.box(-4, 3, -2, 1, 12, 20, white, G["torso"])
        for k in range(12, 21):     # the band runs from the left shoulder across the chest
            i = -4 + (20 - k)
            for j in (-2, 1):
                if -4 <= i <= 3:
                    g.put(i, j, k, band, G["torso"])
        g.box(-4, -1, -3, -3, 13, 20, white, G["torso"])    # drape over the left shoulder, front and back
        g.box(-4, -1, 2, 2, 13, 20, white, G["torso"])
    belt = s.get("belt", "#4a2e1a")
    if belt:
        g.box(-4, 3, -2, 1, 12, 12, belt, G["torso"])
        if s.get("buckle"):
            g.put(0, 2, 12, s["buckle"], G["torso"], mat=1)
    if s.get("cloak"):
        c = hex_lin(s["cloak"])
        g.box(-4, 3, -3, -3, 6, 20, lambda i, j, k: shade(c, 0.85 + 0.25 * _h(i, j, k, 9)), G["torso"], jitter=0)
        g.box(-4, 3, -2, 1, 21, 21, shade(c, 0.9), G["torso"])     # the cloak's collar on the shoulders
        if s.get("fur_collar"):
            g.box(-5, 4, -3, 2, 20, 21, lambda i, j, k: shade(hex_lin(s["fur_collar"]), 0.7 + 0.5 * _h(i, j, k, 4)),
                  G["torso"], jitter=0)


def _legs(g, s):
    skin = hex_lin(s["skin"])
    trousers = s.get("legs", "bare") == "trousers"
    tc = hex_lin(s.get("trouser_color", "#5c4a36"))
    shoe = hex_lin(s.get("shoes", "#3e2716"))
    skirt = _pattern(s, s.get("tunic", "#8a6a4a"))
    for nm, x0 in (("leg.L", -4), ("leg.R", 0)):
        gi = G[nm]
        g.box(x0, x0 + 3, -2, 1, 0, 1, shoe, gi)
        if trousers:
            g.box(x0, x0 + 3, -2, 1, 2, 11, tc, gi)
            g.box(x0, x0 + 3, -2, 1, 3, 3, shade(tc, 0.7), gi)          # leg wraps
        else:
            g.box(x0, x0 + 3, -2, 1, 2, 7, skin, gi)
            g.box(x0, x0 + 3, -2, 1, 2, 3, shade(shoe, 1.15), gi)       # sandal straps
        if s.get("toga"):
            g.box(x0, x0 + 3, -2, 1, 3, 11, hex_lin(s.get("toga_color", "#e9e4d6")), gi)
        elif not trousers:
            g.box(x0, x0 + 3, -2, 1, 8, 11, skirt, gi)                  # tunic skirt


def _arms(g, s):
    skin = hex_lin(s["skin"])
    sleeve = _pattern(s, s.get("tunic", "#8a6a4a"))
    armor = s.get("armor", "none")
    met = hex_lin(s.get("armor_color", "#8f9296"))
    long_sleeves = s.get("sleeves", "short") == "long"
    for nm, x0 in (("arm.L", -7), ("arm.R", 4)):
        gi = G[nm]
        g.box(x0, x0 + 2, -2, 1, 10, 11, skin, gi)                       # hand
        g.box(x0, x0 + 2, -2, 1, 12, 15, sleeve if long_sleeves else skin, gi)
        g.box(x0, x0 + 2, -2, 1, 16, 20, sleeve, gi)
        if s.get("toga") and nm == "arm.L":
            g.box(x0, x0 + 2, -2, 1, 12, 20, hex_lin(s.get("toga_color", "#e9e4d6")), gi)
        if armor == "segmentata":
            g.box(x0, x0 + 2, -2, 1, 17, 20, lambda i, j, k: shade(met, 0.55) if k % 2 else met, gi, mat=1)
        elif armor in ("mail", "cuirass"):
            g.box(x0, x0 + 2, -2, 1, 18, 20, met, gi, mat=1)
        if s.get("bracers"):
            g.box(x0, x0 + 2, -2, 1, 12, 13, s["bracers"], gi)


def _head(g, s):
    gi = G["head"]
    skin = hex_lin(s["skin"])
    hair = hex_lin(s.get("hair", "#3a2618"))
    g.box(-4, 3, -4, 3, 21, 28, skin, gi)
    # face (front = +Y = row j=3)
    eye_w, eye = hex_lin("#f2efe8"), hex_lin(s.get("eyes", "#2a1c12"))
    for x in (-3, 1):
        g.put(x, 3, 24, eye_w, gi, jitter=0); g.put(x + 1, 3, 24, eye, gi, jitter=0)
    brow = shade(hair, 0.8)
    for x in (-3, -2, 1, 2):
        g.put(x, 3, 25, brow, gi)
    g.put(-1, 3, 23, shade(skin, 0.85), gi); g.put(0, 3, 23, shade(skin, 0.85), gi)       # nose shadow
    g.box(-1, 0, 4, 4, 23, 24, shade(skin, 0.95), gi)                                   # nose
    g.put(-1, 3, 22, "#6b2a24", gi); g.put(0, 3, 22, "#6b2a24", gi)                      # mouth
    style = s.get("hair_style", "short")
    if style != "bald":
        g.box(-4, 3, -4, 3, 28, 28, hair, gi)
        g.box(-4, 3, -4, -4, 23, 28, hair, gi)
        g.box(-4, -4, -4, 1, 25, 28, hair, gi); g.box(3, 3, -4, 1, 25, 28, hair, gi)
        g.box(-4, 3, 3, 3, 27, 27, hair, gi)                                            # fringe
        if style == "long":
            g.box(-4, 3, -5, -5, 18, 28, hair, gi)
            g.box(-5, -5, -4, 0, 20, 28, hair, gi); g.box(4, 4, -4, 0, 20, 28, hair, gi)
        if style == "topknot":                 # the "Suebian knot" worn by some Germanic men
            g.box(2, 4, -2, 0, 27, 29, hair, gi)
            g.box(3, 5, -2, 0, 29, 30, hair, gi)
    beard = s.get("beard")
    if beard:
        bc = hex_lin(s.get("beard_color", s.get("hair", "#3a2618")))
        g.box(-4, -4, -1, 3, 21, 23, bc, gi); g.box(3, 3, -1, 3, 21, 23, bc, gi)
        g.box(-4, 3, 3, 3, 21, 21, bc, gi)
        g.put(-2, 3, 22, bc, gi); g.put(1, 3, 22, bc, gi); g.put(-3, 3, 22, bc, gi); g.put(2, 3, 22, bc, gi)
        if beard == "full":
            g.box(-3, 2, 4, 4, 20, 21, bc, gi)
            g.box(-2, 1, 4, 4, 19, 19, bc, gi)
        g.put(-2, 3, 23, bc, gi); g.put(1, 3, 23, bc, gi)                                # moustache
    helm = s.get("helmet", "none")
    met = hex_lin(s.get("helmet_color", "#9a9da1"))
    crest = hex_lin(s.get("crest", "#b22218"))
    if helm in ("galea", "general"):
        g.box(-5, 4, -5, 4, 28, 29, met, gi, mat=1)
        g.box(-5, 4, -5, -5, 22, 28, met, gi, mat=1)                                   # back
        g.box(-6, 5, -7, -6, 21, 22, met, gi, mat=1)                                   # neck guard
        g.box(-5, -5, -5, 4, 26, 28, met, gi, mat=1); g.box(4, 4, -5, 4, 26, 28, met, gi, mat=1)
        g.box(-5, -5, 1, 3, 21, 25, met, gi, mat=1); g.box(4, 4, 1, 3, 21, 25, met, gi, mat=1)   # cheek guards
        g.box(-5, 4, 4, 4, 28, 28, shade(met, 1.15), gi, mat=1)                         # brow ridge
        if helm == "galea":
            g.box(-1, 0, -5, 3, 30, 31, crest, gi)                                     # front-to-back crest
        else:
            g.box(-6, 5, -1, 0, 30, 32, crest, gi)                                     # an officer's crest, side to side
    if s.get("wreath"):
        lc = hex_lin(s.get("wreath_color", "#5f7a2e"))
        for (i, j) in [(-5, y) for y in range(-4, 4)] + [(4, y) for y in range(-4, 4)] + [(x, -5) for x in range(-4, 4)]:
            g.put(i, j, 26 + (1 if (i + j) % 2 else 0), lc, gi)


def _kit(g, s):
    """What the character carries: shields on the left arm, weapons and standards in the right hand."""
    sh = s.get("shield", "none")
    sc = hex_lin(s.get("shield_color", "#9e2820"))
    gL, gR = G["arm.L"], G["arm.R"]
    if sh == "scutum":       # tall curved rectangle, held on the outside of the left arm
        for k in range(5, 22):
            for j in range(-4, 5):
                i = -8 - (1 if abs(j) <= 2 else 0)
                col = sc
                if k in (5, 21) or j in (-4, 4):
                    col = hex_lin("#c9a447")               # bronze rim
                g.put(i, j, k, col, gL, mat=1 if col != sc else 0)
        g.box(-10, -10, -1, 0, 12, 14, "#c9a447", gL, mat=1)                  # boss
        for k in (9, 17):
            g.box(-9, -9, -3, 3, k, k, shade(sc, 1.3), gL)                      # painted lines
    elif sh == "round":
        for j in range(-5, 6):
            for k in range(7, 20):
                if (j * j) / 30.0 + ((k - 13) ** 2) / 42.0 <= 1:
                    g.put(-8, j, k, sc if (j + k) % 5 else shade(sc, 0.75), gL)
        g.box(-9, -9, -1, 0, 12, 13, "#7d7f82", gL, mat=1)
    w = s.get("weapon", "none")
    if w in ("pilum", "spear", "framea"):
        wood = hex_lin("#6d4a2a")
        top = 30 if w == "pilum" else 32
        g.box(5, 5, 2, 2, 2, top, wood, gR)                                     # shaft in the right fist
        g.box(5, 5, 2, 2, top + 1, top + (6 if w == "pilum" else 3), "#a7aaae", gR, mat=1)
        if w != "pilum":
            g.box(4, 6, 2, 2, top + 1, top + 1, "#a7aaae", gR, mat=1)
    elif w == "gladius":
        g.box(7, 7, -1, 0, 12, 16, "#5a3a22", G["torso"])                       # sheathed on the right hip
    elif w == "eagle":           # the legion's eagle standard (aquila)
        g.box(5, 5, 2, 2, 0, 34, "#6d4a2a", gR)
        gold = "#d6aa3c"
        g.box(4, 6, 1, 3, 35, 36, gold, gR, mat=1)
        g.box(1, 9, 2, 2, 37, 38, gold, gR, mat=1)                              # wings
        g.box(2, 8, 2, 2, 39, 39, gold, gR, mat=1)
        g.box(5, 5, 2, 3, 38, 40, gold, gR, mat=1)                              # head
    elif w == "scroll":
        g.box(4, 6, 2, 3, 10, 10, "#e2d6b0", gR)
    elif w == "torch":
        g.box(5, 5, 2, 2, 8, 18, "#5a3a22", gR)
        g.box(4, 6, 1, 3, 19, 21, "#ffae3a", gR, jitter=0.2, mat=2)


def build_grid(spec):
    g = Grid(jitter=spec.get("jitter", 0.06), seed=zlib.crc32(spec["id"].encode()) % 1000)
    _legs(g, spec)
    _torso(g, spec)
    _arms(g, spec)
    _head(g, spec)
    _kit(g, spec)
    return g


_CACHE = {}


def build(spec, name, collection=None, scale=None):
    """Make the character; returns its armature object. Meshes are shared between copies of the same spec."""
    coll = collection or bpy.context.scene.collection
    sc = scale or spec.get("scale", 1.0)
    key = spec["id"]
    if key not in _CACHE:
        g = build_grid(spec)
        _CACHE[key] = g
    g = _CACHE[key]
    amt = bpy.data.armatures.get("rig_" + key)
    if amt is None:
        amt = bpy.data.armatures.new("rig_" + key)
        tmp = bpy.data.objects.new("tmp_rig", amt)
        bpy.context.scene.collection.objects.link(tmp)
        bpy.context.view_layer.objects.active = tmp
        bpy.ops.object.mode_set(mode="EDIT")
        ebs = {}
        for bn, (h, t, par) in BONES.items():
            eb = amt.edit_bones.new(bn)
            eb.head = Vector(h) * V
            eb.tail = Vector(t) * V
            eb.align_roll((0, 1, 0))
            ebs[bn] = eb
        for bn, (h, t, par) in BONES.items():
            if par:
                ebs[bn].parent = ebs[par]
        bpy.ops.object.mode_set(mode="OBJECT")
        bpy.data.objects.remove(tmp)
    me = bpy.data.meshes.get("body_" + key)
    arm_ob = bpy.data.objects.new(name, amt)
    coll.objects.link(arm_ob)
    arm_ob.scale = (sc, sc, sc)
    if me is None:
        body = g.to_object("body_" + key, V, groups=GROUPS, collection=coll)
        body.data.name = "body_" + key
    else:
        body = bpy.data.objects.new(name + "_body", me)
        coll.objects.link(body)
    voxel.add_vertex_groups(body)
    body.name = name + "_body"
    body.parent = arm_ob
    mod = body.modifiers.new("rig", "ARMATURE")
    mod.object = arm_ob
    bpy.context.view_layer.update()          # the pose exists only after an update
    for pb in arm_ob.pose.bones:
        pb.rotation_mode = "XYZ"
    arm_ob["character"] = key
    arm_ob["display_name"] = spec.get("name", key)
    return arm_ob


def lineup(out, res=(1280, 720)):
    import lighting
    import camera_rig
    bpy.ops.wm.read_factory_settings(use_empty=True)
    ids = sorted(f[:-5] for f in os.listdir(REG) if f.endswith(".json"))
    xs = [(i - (len(ids) - 1) / 2) * 1.6 for i in range(len(ids))]
    for cid, x in zip(ids, xs):
        a = build(load_spec(cid), cid)
        a.location = (x, 0, 0)
        a.rotation_euler = (0, 0, math.radians(200))
    import generate_environment as ge
    ge.ground_plate((-12, 12), (-6, 10), "#5a6b38")
    lighting.apply("golden_fog")
    cam = camera_rig.make_camera()
    cam.location = (0, -9.5 if len(ids) > 3 else -7, 1.6)
    camera_rig.look_at(cam, (0, 0, 1.0))
    sc = bpy.context.scene
    sc.render.resolution_x, sc.render.resolution_y = res
    sc.render.filepath = out
    bpy.ops.render.render(write_still=True)


if __name__ == "__main__" and "--" in sys.argv:
    a = sys.argv[sys.argv.index("--") + 1:]
    if a and a[0] == "lineup":
        import render_settings
        res = tuple(int(x) for x in (a[a.index("--res") + 1] if "--res" in a else "1280x720").split("x"))
        bpy.ops.wm.read_factory_settings(use_empty=True)
        lineup(os.path.abspath(a[1]), res)
