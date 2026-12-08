"""Cinematic camera presets (runs inside Blender).

    shoot(preset, frames, fps, subject, **opts)

`subject(t)` returns the point to look at (a mathutils Vector) at time t seconds, so a camera can follow a
moving character or a marching column. The camera always aims at an empty ("cam_target") through a Track-To
constraint, and that empty is also the depth-of-field focus, so focus follows the subject.

Presets (scene JSON "camera": {"preset": ..., options}):
  establishing  high and wide, slowly descending and pushing in            (dist 30, height 14)
  wide          a wide shot with a slow drift                               (dist 14)
  medium        waist-up framing, gentle push                               (dist 4.2)
  close         head-and-shoulders, long lens, shallow focus                (dist 2.0)
  tracking      moves alongside a moving subject at its speed               (side left|right, dist 6)
  dolly_in / dolly_out   a straight move toward / away from the subject
  orbit         circles the subject                                         (degrees 40)
  crane_up      rises from low to high while looking at the subject
  low_angle     low, looking up: power, menace
  over_shoulder behind one character, framing another                       (from: point)
Common options: az (degrees, direction the camera looks FROM, 0 = from the front/+Y of the set),
dist, height, lens (mm), fstop, handheld (0..1 shake), ease (true), start/end (0..1 of the shot).
"""
import math
import random

import bpy
from mathutils import Vector

SIZES = {"establishing": 30, "wide": 14, "medium": 4.2, "close": 2.0}
LENS = {"establishing": 28, "wide": 32, "medium": 40, "close": 65, "tracking": 35, "low_angle": 28,
        "over_shoulder": 45, "orbit": 35, "crane_up": 30, "dolly_in": 40, "dolly_out": 35}


def make_camera(lens=35):
    sc = bpy.context.scene
    cam = bpy.data.objects.get("camera")
    if cam is None:
        cd = bpy.data.cameras.new("camera")
        cam = bpy.data.objects.new("camera", cd)
        sc.collection.objects.link(cam)
    cam.data.lens = lens
    cam.data.sensor_width = 36
    cam.data.clip_start = 0.1
    cam.data.clip_end = 600
    sc.camera = cam
    return cam


def look_at(cam, point):
    d = Vector(point) - cam.location
    cam.rotation_euler = d.to_track_quat("-Z", "Y").to_euler()


def _target():
    t = bpy.data.objects.get("cam_target")
    if t is None:
        t = bpy.data.objects.new("cam_target", None)
        bpy.context.scene.collection.objects.link(t)
    return t


def _ease(x):
    x = max(0.0, min(1.0, x))
    return x * x * (3 - 2 * x)


def _dir(az_deg):
    a = math.radians(az_deg)
    return Vector((math.sin(a), math.cos(a), 0))      # az 0: camera stands on +Y looking toward -Y


def _noise(seed):
    r = random.Random(seed)
    ph = [r.uniform(0, 6.28) for _ in range(9)]

    def f(t):
        return Vector((sum(math.sin(t * w + ph[i]) / (i + 1) for i, w in enumerate((1.3, 2.9, 5.1))),
                       sum(math.sin(t * w + ph[3 + i]) / (i + 1) for i, w in enumerate((1.1, 2.3, 4.7))),
                       sum(math.sin(t * w + ph[6 + i]) / (i + 1) for i, w in enumerate((1.7, 3.1, 6.3)))))
    return f


def shoot(preset, frames, fps, subject, heading=None, **o):
    """Keyframe the camera for one shot. Returns a short description for the log."""
    cam = make_camera(o.get("lens", LENS.get(preset, 35)))
    tgt = _target()
    for c in list(cam.constraints):
        cam.constraints.remove(c)
    tc = cam.constraints.new("TRACK_TO")
    tc.target = tgt
    tc.track_axis = "TRACK_NEGATIVE_Z"
    tc.up_axis = "UP_Y"
    cam.rotation_euler = (0, 0, 0)
    az = o.get("az", 0.0)
    dist = o.get("dist", SIZES.get(preset, 6.0))
    height = o.get("height")
    shake = o.get("handheld", 0.0)
    nz = _noise(o.get("seed", 3))
    s0, s1 = o.get("start", 0.0), o.get("end", 1.0)
    aim_h = o.get("aim_height", 0.0)
    gz = o.get("ground")                    # ground height function (x, y) -> z, if the scene gives one

    def pose(t):
        """(camera location, target location) at time t."""
        u = t / max(1e-6, (frames - 1) / fps)
        k = _ease(s0 + (s1 - s0) * u) if o.get("ease", True) else s0 + (s1 - s0) * u
        p = Vector(subject(t)) + Vector((0, 0, aim_h))
        d = _dir(az)
        if preset == "establishing":
            h = height if height is not None else 14
            loc = p + d * dist * (1.3 - 0.3 * k) + Vector((0, 0, h * (1.35 - 0.35 * k)))
        elif preset in ("wide", "medium", "close"):
            dz = o.get("dz", {"wide": 3.0, "medium": 0.15, "close": 0.05}[preset])
            push = o.get("push", 0.08)
            loc = p + d * dist * (1 + push - push * 2 * k) + Vector((0, 0, dz))
        elif preset == "tracking":
            hv = Vector(heading(t)) if heading else Vector((0, 1, 0))
            hv.z = 0
            hv = hv.normalized() if hv.length else Vector((0, 1, 0))
            side = Vector((hv.y, -hv.x, 0)) * (1 if o.get("side", "right") == "right" else -1)
            lead = o.get("lead", 1.5)
            h = height if height is not None else 1.8
            loc = p + side * dist + hv * (o.get("ahead", 0.0)) + Vector((0, 0, h))
            p = p + hv * lead
        elif preset in ("dolly_in", "dolly_out"):
            h = height if height is not None else 1.7
            a, b = (dist * 1.6, dist) if preset == "dolly_in" else (dist, dist * 1.7)
            loc = p + d * (a + (b - a) * k) + Vector((0, 0, h))
        elif preset == "orbit":
            deg = o.get("degrees", 40)
            h = height if height is not None else 3.0
            loc = p + _dir(az - deg / 2 + deg * k) * dist + Vector((0, 0, h))
        elif preset == "crane_up":
            h0, h1 = o.get("from_height", 0.6), height if height is not None else 9
            loc = p + d * dist + Vector((0, 0, h0 + (h1 - h0) * k))
        elif preset == "low_angle":
            h = height if height is not None else 0.35
            loc = p + d * dist * (1.05 - 0.1 * k)
            loc.z = (gz(loc.x, loc.y) if gz else 0.0) + h
            loc.z = max(loc.z, 0.25)
        elif preset == "over_shoulder":
            fr = Vector(o["from"])
            back = (fr - p)
            back.z = 0
            back.normalize()
            right = Vector((back.y, -back.x, 0))
            loc = fr + back * o.get("back", 1.7) + right * o.get("shoulder", 0.85) + Vector((0, 0, o.get("height", 1.9)))
            loc += (p - fr) * 0.04 * k
        else:
            raise ValueError("unknown camera preset %r" % preset)
        if gz:                                  # never inside the terrain
            loc.z = max(loc.z, gz(loc.x, loc.y) + 0.3)
        if shake:
            loc = loc + nz(t * 1.6) * 0.05 * shake * max(1.0, dist / 6)
            p = p + nz(t * 1.3 + 40) * 0.03 * shake * max(1.0, dist / 6)
        return loc, p

    step = 2
    for f in list(range(1, frames + 1, step)) + [frames]:
        t = (f - 1) / fps
        loc, p = pose(t)
        cam.location = loc
        tgt.location = p
        cam.keyframe_insert("location", frame=f)
        tgt.keyframe_insert("location", frame=f)
    cd = cam.data
    fstop = o.get("fstop", {"close": 2.0, "medium": 2.8, "over_shoulder": 2.8}.get(preset, 0))
    cd.dof.use_dof = bool(fstop)
    if fstop:
        cd.dof.focus_object = tgt
        cd.dof.aperture_fstop = fstop
    return "%s az=%s dist=%.1f lens=%d" % (preset, az, dist, cd.lens)
