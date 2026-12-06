"""Blender side of the "comic" style: a flat 2D puppet with the same joints as the 3D Roblox character.

import_cutout(avatar_dir, cut_dir, name) returns the same rig dict as rbx_import.import_avatar ('root', 'joints',
'parts', 'collection', ...), so the renderer poses it exactly like the 3D one: rotate a joint empty, the cards on
that part follow. The pictures come from tools/cutout_cast.py (assets/cutouts/<avatar>/<view>/<Part>.png).

Each part has 8 flat cards around it (every 45 degrees: front, front-right, right, back-right, back, ...); the
left-side ones show the right-side pictures mirrored. update(rig, cam_pos, loc, yaw, joints, vis) shows only the
card set facing the camera, and leans the whole puppet back a little when the camera looks down on it (top-down
shots), so it never turns into a thin line. The face is its own card (one image node, swapped like the 3D faces).
"""
import json
import math
import os

import bpy
from mathutils import Quaternion, Vector

from rbx_import import conv, _empty

VIEW_OF = {0: ("front", False), 1: ("q3", False), 2: ("side", False), 3: ("q3back", False), 4: ("back", False),
           5: ("q3back", True), 6: ("side", True), 7: ("q3", True)}   # card k faces k*45 deg toward the actor's right
NUDGE = {"Head": 0.06, "Torso": 0.0, "Left Arm": 0.03, "Right Arm": 0.03, "Left Leg": -0.03, "Right Leg": -0.03}
CENTRE = {"Head": (0.0, 0.2)}                    # part centre on its card (studs from the card centre), else (0, 0)
FACE_UP = -0.08                                  # face centre below the head centre (studs)


def _mat(name, image_path, brightness=1.0):
    """Flat comic material: the picture's colour, unlit (a toon look), see-through where the picture is."""
    m = bpy.data.materials.get(name)
    if m:
        return m
    m = bpy.data.materials.new(name)
    m.use_nodes = True
    nt = m.node_tree
    N, L = nt.nodes, nt.links.new
    for n in list(N):
        N.remove(n)
    tex = N.new("ShaderNodeTexImage")
    tex.image = bpy.data.images.load(image_path, check_existing=True) if image_path else None
    tex.interpolation = "Linear"
    tex.extension = "CLIP"
    em = N.new("ShaderNodeEmission")
    em.inputs["Strength"].default_value = brightness
    tr = N.new("ShaderNodeBsdfTransparent")
    mix = N.new("ShaderNodeMixShader")
    out = N.new("ShaderNodeOutputMaterial")
    L(tex.outputs["Color"], em.inputs["Color"])
    L(tex.outputs["Alpha"], mix.inputs["Fac"])
    L(tr.outputs[0], mix.inputs[1])
    L(em.outputs[0], mix.inputs[2])
    L(mix.outputs[0], out.inputs["Surface"])
    for attr, val in (("surface_render_method", "DITHERED"), ("blend_method", "HASHED"),
                      ("use_transparent_shadow", True), ("shadow_method", "HASHED")):
        try:
            setattr(m, attr, val)
        except Exception:
            pass
    return m


def _card(name, col, w, h, k, centre_xz, nudge, mirror, mat, parent, picture_shift=0.0):
    """A w x h plane facing direction k*45 deg (in the actor's frame), seen un-mirrored from that direction."""
    a = math.radians(45 * k)
    n = Vector((math.sin(a), math.cos(a), 0.0))            # k=0 faces +Y (the actor's front), k=2 faces +X (right)
    right = Vector((-math.cos(a), math.sin(a), 0.0))        # the picture's right as seen from the camera at n
    up = Vector((0, 0, 1))
    cx, cz = centre_xz
    c = n * nudge + right * (cx + picture_shift) + up * cz
    verts = [c - right * w / 2 - up * h / 2, c + right * w / 2 - up * h / 2,
             c + right * w / 2 + up * h / 2, c - right * w / 2 + up * h / 2]
    me = bpy.data.meshes.new(name)
    me.from_pydata([tuple(v) for v in verts], [], [(0, 1, 2, 3)])
    uv = me.uv_layers.new(name="UVMap")
    us = (1, 0, 0, 1) if mirror else (0, 1, 1, 0)
    for i, loop in enumerate(me.loops):
        uv.data[loop.index].uv = (us[loop.vertex_index], (0, 0, 1, 1)[loop.vertex_index])
    me.materials.append(mat)
    me.update()
    ob = bpy.data.objects.new(name, me)
    col.objects.link(ob)
    ob.parent = parent
    ob.visible_shadow = True
    return ob


def import_cutout(avatar_dir, cut_dir, faces_dir, name=None, brightness=1.0):
    data = json.load(open(os.path.join(avatar_dir, "avatar.json")))
    meta = json.load(open(os.path.join(cut_dir, "meta.json")))
    name = name or data["name"]
    col = bpy.data.collections.new(name)
    bpy.context.scene.collection.children.link(col)
    root = _empty(name + "_root", col, 1.0)
    lean = _empty(name + "_lean", col, 0.5)                  # tips the puppet back for top-down shots
    lean.parent = root
    lean.rotation_mode = "QUATERNION"
    parts, joints, cards = {}, {}, {}
    order = sorted(data["parts"], key=lambda k: data["parts"][k]["parent"] is not None)
    for pname in order:
        p = data["parts"][pname]
        joint = _empty("%s_%s_joint" % (name, pname), col)
        ob = _empty("%s_%s" % (name, pname), col, 0.2)       # stands where the 3D part's centre is
        if p["parent"] is None:
            joint.parent = lean
            joint.location = conv(p["center"]) + Vector((0, 0, 3.0))
            ob.parent = joint
        else:
            joint.parent = parts[p["parent"]]
            joint.location = conv(p["pivot"])
            ob.parent = joint
            ob.location = conv(p["center"]) - conv(p["pivot"])
        parts[pname], joints[pname] = ob, joint
        if pname not in meta["cards"]:
            continue
        w, h = meta["cards"][pname][:2]
        cx, cy = CENTRE.get(pname, (0.0, 0.0))
        cards[pname] = []
        for k in range(8):
            view, mirror = VIEW_OF[k]
            mat = _mat("%s_%s_%s" % (os.path.basename(cut_dir), view, pname),
                       os.path.join(cut_dir, view, pname + ".png"), brightness)
            cards[pname].append(_card("%s_%s_c%d" % (name, pname, k), col, w, h, k, (-cx, -cy), NUDGE.get(pname, 0),
                                      mirror, mat, ob))
    # the face: one material (one image node) on three cards (front, front-right, front-left)
    fw, fh = meta.get("face", (1.5, 1.0))
    neutral = os.path.join(faces_dir, "neutral.png")
    fmat = _mat("%s_face" % name, neutral if os.path.exists(neutral) else None, brightness)
    fnode = next(n for n in fmat.node_tree.nodes if n.type == "TEX_IMAGE")
    face_cards = {}
    if "Head" in parts:
        for k, shift, squeeze in ((0, 0.0, 1.0), (1, 0.22, 0.8), (7, -0.22, 0.8)):
            face_cards[k] = _card("%s_face_c%d" % (name, k), col, fw * squeeze, fh, k, (0.0, FACE_UP),
                                  NUDGE["Head"] + 0.04, k == 7, fmat, parts["Head"], picture_shift=shift)
    return dict(root=root, joints=joints, parts=parts, collection=col, height=data.get("height", 1.0),
                type=data.get("rig", "R6"), root_part=data.get("root_part", "Torso"), data=data,
                cutout=dict(cards=cards, faces=face_cards, lean=lean), face_node=(fnode, fnode.image))


def view_index(cam_pos, loc, yaw):
    """Which of the 8 cards faces the camera: 0 = front, 2 = the actor's right side, 4 = back, 6 = left side."""
    d = Vector(cam_pos) - Vector(loc)
    lx = d.x * math.cos(-yaw) - d.y * math.sin(-yaw)          # camera direction in the actor's own frame
    ly = d.x * math.sin(-yaw) + d.y * math.cos(-yaw)
    a = math.degrees(math.atan2(lx, ly))                    # 0 = in front, +90 = on the actor's right
    return int(round(a / 45.0)) % 8, (lx, ly, d.z)


def update(rig, cam_pos, loc, yaw, joints, vis):
    """Per frame: show the facing cards (and the face if the front is toward us), lean back for top-down shots."""
    cu = rig["cutout"]
    k, (lx, ly, dz) = view_index(cam_pos, loc, yaw)
    twist = (joints.get("Torso") or (0, 0, 0))[2]                 # a turned torso / head picks its own view
    k_body = view_index(cam_pos, loc, yaw + twist)[0]
    k_head = view_index(cam_pos, loc, yaw + twist + (joints.get("Head") or (0, 0, 0))[2])[0]
    for pname, cs in cu["cards"].items():
        kk = k_head if pname == "Head" else k_body
        for i, ob in enumerate(cs):
            ob.hide_render = (not vis) or i != kk
    for i, ob in cu["faces"].items():
        ob.hide_render = (not vis) or i != k_head
    # lean: only while standing upright (a fallen or lying puppet keeps its pose)
    tor = joints.get("Torso") or (0, 0, 0)
    upright = max(abs(tor[0]), abs(tor[1])) < 0.5
    horiz = math.hypot(lx, ly)
    el = math.degrees(math.atan2(dz - 3.0, max(horiz, 1e-3)))
    ang = min(55.0, 0.8 * (el - 20.0)) if (upright and el > 20.0 and horiz > 1e-3) else 0.0
    if ang > 0:
        dx, dy = lx / horiz, ly / horiz
        cu["lean"].rotation_quaternion = Quaternion(Vector((dy, -dx, 0.0)), math.radians(ang))
    else:
        cu["lean"].rotation_quaternion = (1, 0, 0, 0)
    return k
