"""Blender side of bounce/tools/thumb.py: posed characters -> transparent high-res PNGs (or a lineup sheet).

    blender -b --python bounce/tools/thumb_blender.py -- <job.json>
"""
import json
import math
import os
import sys

import bpy
from mathutils import Vector

HERE = os.path.dirname(os.path.abspath(__file__))
B = os.path.dirname(HERE)
ROOT = os.path.dirname(B)
sys.path.insert(0, os.path.join(ROOT, "blender"))
import rbx_import  # noqa: E402

job = json.load(open(sys.argv[sys.argv.index("--") + 1]))
FACES = os.path.join(ROOT, "assets", "generated", "faces")
ORDER = job.get("joint_order", {})

bpy.ops.wm.read_factory_settings(use_empty=True)
scene = bpy.context.scene
R = scene.render
if job["engine"] == "cycles":
    R.engine = "CYCLES"
    cy = scene.cycles
    cy.samples = job["samples"]
    cy.use_denoising = True
    cy.max_bounces, cy.diffuse_bounces, cy.glossy_bounces = 6, 3, 3
    cy.transparent_max_bounces = 16
    try:
        prefs = bpy.context.preferences.addons["cycles"].preferences
        for kind in ("OPTIX", "CUDA", "HIP", "ONEAPI", "METAL"):
            try:
                prefs.compute_device_type = kind
                prefs.get_devices()
                if any(d.type == kind for d in prefs.devices):
                    for d in prefs.devices:
                        d.use = d.type == kind
                    cy.device = "GPU"
                    print("DEVICE", kind)
                    break
            except Exception:
                continue
    except Exception as e:
        print("cpu render", e)
else:
    R.engine = "BLENDER_EEVEE"
    scene.eevee.taa_render_samples = job["samples"]
    for attr, val in (("use_raytracing", True), ("use_shadows", True), ("shadow_ray_count", 3),
                      ("shadow_step_count", 12), ("use_fast_gi", True)):
        try:
            setattr(scene.eevee, attr, val)
        except Exception:
            pass
R.film_transparent = True
R.image_settings.file_format = "PNG"
R.image_settings.color_mode = "RGBA"
R.image_settings.color_depth = "8"
R.resolution_percentage = 100
scene.view_settings.view_transform = "Standard"
scene.view_settings.look = "None"

# world: soft cool ambient (only lights the character; film is transparent)
world = bpy.data.worlds.new("w")
scene.world = world
world.use_nodes = True
bg = world.node_tree.nodes["Background"]
bg.inputs["Color"].default_value = (0.62, 0.68, 0.82, 1)
bg.inputs["Strength"].default_value = 0.55

cam = bpy.data.objects.new("cam", bpy.data.cameras.new("cam"))
scene.collection.objects.link(cam)
scene.camera = cam
cam.data.sensor_fit = "AUTO"
cam.data.sensor_width = 36.0
cam.data.clip_start = 0.1
cam.data.clip_end = 2000


def sun(name, energy, elev, az, angle=8.0, color=(1, 0.97, 0.92)):
    """az: degrees around the character (0 = the camera side, + = to camera-left)."""
    ld = bpy.data.lights.new(name, "SUN")
    ld.energy, ld.angle, ld.color = energy, math.radians(angle), color
    ob = bpy.data.objects.new(name, ld)
    scene.collection.objects.link(ob)
    return ob


def aim_light(ob, from_dir):
    ob.rotation_mode = "QUATERNION"
    ob.rotation_quaternion = (-Vector(from_dir)).to_track_quat("-Z", "Y")


def dir_from(fwd, az, elev):
    """Unit vector from the character toward a light/camera: fwd = character->camera horizontal direction."""
    f = Vector((fwd[0], fwd[1], 0)).normalized()
    a = math.radians(az)
    side = Vector((-f.y, f.x, 0))     # 90 deg counter-clockwise of f
    h = f * math.cos(a) + side * math.sin(a)
    e = math.radians(elev)
    return (h * math.cos(e) + Vector((0, 0, math.sin(e)))).normalized()


KEY = sun("key", 2.7, 0, 0, angle=6.0)
FILL = sun("fill", 0.7, 0, 0, angle=20.0, color=(0.85, 0.9, 1.0))
RIM_L = sun("rim_l", 3.2, 0, 0, angle=3.0, color=(1.0, 0.95, 0.9))
RIM_R = sun("rim_r", 2.6, 0, 0, angle=3.0, color=(0.85, 0.92, 1.0))


def light_for(fwd):
    aim_light(KEY, dir_from(fwd, 35, 42))
    aim_light(FILL, dir_from(fwd, -50, 12))
    aim_light(RIM_L, dir_from(fwd, 140, 30))
    aim_light(RIM_R, dir_from(fwd, -145, 28))


face_imgs = {}


def set_face(rig, fname):
    if not fname:
        return
    p = os.path.join(FACES, fname + ".png")
    if not os.path.exists(p):
        print("no face", p)
        return
    img = face_imgs.setdefault(fname, bpy.data.images.load(p, check_existing=True))
    for slot in rig["parts"]["Head"].material_slots:
        for n in slot.material.node_tree.nodes:
            if n.type == "TEX_IMAGE":
                n.image = img


def build(name, st, loc=(0, 0)):
    adir = os.path.join(ROOT, "assets", "avatars_classic", st["avatar"])
    rig = rbx_import.import_avatar(adir, name)
    r = rig["root"]
    r.rotation_mode = "XYZ"
    r.location = (loc[0], loc[1], st.get("z", 0.0))
    r.rotation_euler = (0, 0, st["yaw"])
    for part, e in st["joints"].items():
        j = rig["joints"].get(part)
        if j is None:
            continue
        j.rotation_mode = ORDER.get(part, "XYZ")
        j.rotation_euler = e
    set_face(rig, st.get("face"))
    for ob in rig["collection"].objects:
        if ob.type == "MESH":
            for poly in ob.data.polygons:
                poly.use_smooth = False
    return rig


def mesh_points(rig, zmin=None):
    bpy.context.view_layer.update()
    dg = bpy.context.evaluated_depsgraph_get()
    pts = []
    for ob in rig["collection"].objects:
        if ob.type != "MESH" or ob.hide_render:
            continue
        ev = ob.evaluated_get(dg)
        me = ev.to_mesh()
        mw = ob.matrix_world
        for v in me.vertices:
            w = mw @ v.co
            if zmin is None or w.z >= zmin:
                pts.append(w)
        ev.to_mesh_clear()
    return pts


def frame(pts, view_dir, lens, margin):
    """Point the camera along -view_dir at the points and fit them, then back off by `margin` (fraction)."""
    c = sum(pts, Vector()) / len(pts)
    cam.data.lens = lens
    cam.location = c + view_dir * 50
    cam.rotation_mode = "QUATERNION"
    cam.rotation_quaternion = (-view_dir).to_track_quat("-Z", "Y")
    bpy.context.view_layer.update()
    flat = [x for p in pts for x in p]
    loc, _ = cam.camera_fit_coords(bpy.context.evaluated_depsgraph_get(), flat)
    loc = Vector(loc)
    d = (loc - c).dot(view_dir)
    cam.location = loc + view_dir * d * margin


def render(path):
    R.filepath = path
    bpy.ops.render.render(write_still=True)
    print("WROTE", path)


if job["mode"] == "lineup":
    names = list(job["chars"])
    cols = max(1, min(9, len(names)))
    for i, n in enumerate(names):
        x, z = (i % cols) * 4.2, -(i // cols) * 9.0
        st = dict(job["chars"][n], yaw=0.0, z=z)
        rig = build(n, st, (x, 0))
        t = bpy.data.curves.new(n + "_t", "FONT")
        t.body, t.align_x, t.size = n, "CENTER", 0.75
        to = bpy.data.objects.new(n + "_t", t)
        scene.collection.objects.link(to)
        to.location = (x, 0.5, z - 1.0)
        to.rotation_euler = (math.radians(90), 0, math.radians(180))
        m = bpy.data.materials.new(n + "_tm")
        m.diffuse_color = (0, 0, 0, 1)
        to.data.materials.append(m)
    R.film_transparent = False
    bg.inputs["Strength"].default_value = 1.0
    bg.inputs["Color"].default_value = (0.8, 0.8, 0.8, 1)
    rows = (len(names) + cols - 1) // cols
    cam.data.type = "ORTHO"
    w, h = cols * 4.2, rows * 9.0
    R.resolution_x, R.resolution_y = 2400, int(2400 * h / w * 1.05)
    cam.data.ortho_scale = w * 1.05
    cam.location = ((cols - 1) * 4.2 / 2, 40, -(rows - 1) * 9.0 / 2 + 2.0)
    cam.rotation_mode = "XYZ"
    cam.rotation_euler = (math.radians(90), 0, math.radians(180))
    light_for((0, 1))
    render(os.path.join(job["out"], "lineup.png"))
else:
    rigs = {n: build(n, st) for n, st in job["chars"].items()}
    for n, st in job["chars"].items():
        for m, rg in rigs.items():
            for ob in rg["collection"].objects:
                ob.hide_render = m != n
        # camera on the world +Y side (the character faces +Y at yaw 0); body yaw turns it off-square
        fwd = dir_from((0, 1), st.get("cam_az", 0.0), 0)
        light_for(fwd)
        rig = rigs[n]
        res = job["res"]
        # full body: 3:4 portrait, camera a touch below chest height looking slightly up (heroic)
        R.resolution_x, R.resolution_y = int(res * 0.75), res
        frame(mesh_points(rig), dir_from(fwd, 0, 4), 85, 0.07)
        render(os.path.join(job["out"], n + "_full.png"))
        # close: waist up, square, for the thumbnail crop
        R.resolution_x = R.resolution_y = res
        hip = rig["joints"]["Torso"].matrix_world.translation.z - 1.0
        frame(mesh_points(rig, zmin=hip - 0.3), dir_from(fwd, 0, 2), 85, 0.06)
        render(os.path.join(job["out"], n + "_close.png"))
print("THUMBS DONE")
