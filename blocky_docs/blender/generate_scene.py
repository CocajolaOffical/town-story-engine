"""Build one documentary scene from its JSON and render its frames (runs inside Blender).

    blender -b --python blocky_docs/blender/generate_scene.py -- <scene.json> <frames_dir>
            [--quality preview|final] [--res 1280x720] [--samples N] [--still SECONDS --out file.png]
            [--frames a-b] [--engine eevee|cycles --device CPU|GPU]   (cycles: for the benchmark)

Resume: frames already on disk (f_0001.png ...) are kept and skipped, so a stopped render continues where it
stopped. Between frames the memory is checked; above the critical level Blender stops with exit code 75 and
the render engine runs it again later. A run log goes to <frames_dir>/render_log.json.

Scene JSON (written by src/scene_generator.py; every field is described there):
  id, duration, fps, environment {id, variant}, lighting (preset or {preset, ...overrides}),
  characters [ {id, ref, at, face, moves[], actions[]} | {id, ref: [...], formation{rows, cols, spacing},
               at, face, moves[], actions[], extras[]} ],
  camera {preset, subject, ...options}, props [ {kind, at, rot} ], effects [ "rain" | {javelins} ],
  labels [ {text, at, size, color} ]
"""
import json
import math
import os
import random
import sys
import time

import bpy
from mathutils import Vector

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
sys.path.insert(0, os.path.join(os.path.dirname(HERE), "scripts"))
import animate_character as anim  # noqa: E402
import camera_rig  # noqa: E402
import generate_character as gc  # noqa: E402
import generate_environment as ge  # noqa: E402
import lighting  # noqa: E402
import render_settings  # noqa: E402
import voxel  # noqa: E402
from voxel import Grid  # noqa: E402


class SceneError(Exception):
    pass


def build_scene(sc):
    """Everything except rendering. Returns a context dict (actors, anchors, subject functions)."""
    bpy.ops.wm.read_factory_settings(use_empty=True)
    fps = sc.get("fps", 24)
    frames = int(round(sc["duration"] * fps))
    bpy.context.scene.frame_start, bpy.context.scene.frame_end = 1, frames
    env = sc["environment"]
    info = ge.build(env["id"], env.get("variant"))
    anchors = info["anchors"]
    hf = info["height"]
    lt = sc.get("lighting") or info["lighting"]
    if isinstance(lt, str):
        lighting.apply(lt)
    else:
        lt = dict(lt)
        lighting.apply(lt.pop("preset", info["lighting"]), lt)
    for ob in bpy.data.objects:               # fires flicker
        if ob.type == "LIGHT" and ob.data.type == "POINT":
            lighting.flicker(ob, frames, ob.data.energy, seed=hash(ob.name) % 100)
    ctx = {"fps": fps, "frames": frames, "anchors": anchors, "height": hf, "actors": {}, "groups": {}, "info": info}

    def P(v, t=0.0, z=None):
        """A point from an anchor name, an actor id (its head), 'actor:+dx,+dy' or [x, y(, z)]."""
        if isinstance(v, str):
            if v in anchors:
                a = Vector(anchors[v])
                return a if z is None else Vector((a.x, a.y, z))
            if v in ctx["actors"]:
                act = ctx["actors"][v]
                p = act.position(t)
                return Vector((p.x, p.y, hf(p.x, p.y) + (1.5 if z is None else z)))
            if v in ctx["groups"]:
                return ctx["groups"][v]["center"](t)
            raise SceneError("%s: unknown place or character %r (anchors: %s)" % (sc["id"], v, ", ".join(anchors)))
        v = list(v)
        if len(v) == 2:
            v.append(hf(v[0], v[1]) if z is None else z)
        return Vector(v)
    ctx["P"] = P

    seed = 0
    for ch in sc.get("characters", []):
        refs = ch["ref"] if isinstance(ch["ref"], list) else [ch["ref"]]
        specs = {r: gc.load_spec(r) for r in refs}
        for e in ch.get("extras", []):
            specs[e["ref"]] = gc.load_spec(e["ref"])
        base = P(ch["at"])
        face = ch.get("face", 0)
        if isinstance(face, str):
            tgt = P(face)
            face = (tgt.x - base.x, tgt.y - base.y)
        if "formation" in ch:
            fm = ch["formation"]
            slots = anim.formation("column", base, face, fm.get("rows", 4), fm.get("cols", 4),
                                   tuple(fm.get("spacing", (1.4, 1.7))), fm.get("jitter", 0.12), seed=len(ctx["groups"]))
            ang = anim.heading_angle(*face) if isinstance(face, (list, tuple)) else math.radians(face)
            right = Vector((math.cos(ang), math.sin(ang)))
            fwd = Vector((-math.sin(ang), math.cos(ang)))
            extras = {e["slot"]: e["ref"] for e in ch.get("extras", [])}
            members = []
            rng = random.Random(len(ctx["groups"]) + 5)
            for i, (dx, dy) in enumerate(slots):
                ref = extras.get(i, refs[i % len(refs)] if ch.get("mix") != "random" else rng.choice(refs))
                ob = gc.build(specs[ref], "%s_%02d" % (ch["id"], i))
                a = anim.Actor(ob, fps, seed=seed)
                seed += 1
                off = right * dx + fwd * dy
                a.place(base.xy + off, face)
                t = ch.get("start", 0.0) + rng.uniform(0, ch.get("start_spread", 0.0))
                for mv in ch.get("moves", []):
                    pts = [P(p).xy + off for p in (mv["to"] if isinstance(mv["to"], list) and mv["to"] and
                                                    isinstance(mv["to"][0], (list, str)) else [mv["to"]])]
                    t = a.move(pts, mv.get("t", t), mv.get("speed", 1.3) * rng.uniform(0.97, 1.03), mv.get("gait", "walk"))
                _actions(a, ch.get("actions", []), P, rng, sc)
                members.append(a)

            def center(t, members=members):
                ps = [m.position(t) for m in members]
                c = sum(ps, Vector((0, 0))) / len(ps)
                return Vector((c.x, c.y, hf(c.x, c.y)))
            ctx["groups"][ch["id"]] = {"members": members, "center": center,
                                       "heading": lambda t, m=members[0]: m.velocity(t).to_3d()}
        else:
            ob = gc.build(specs[refs[0]], ch["id"])
            a = anim.Actor(ob, fps, seed=seed)
            seed += 1
            a.place(base.xy, face)
            t = ch.get("start", 0.0)
            for mv in ch.get("moves", []):
                pts = [P(p).xy for p in (mv["to"] if isinstance(mv["to"], list) and mv["to"] and
                                         isinstance(mv["to"][0], (list, str)) else [mv["to"]])]
                t = a.move(pts, mv.get("t", t), mv.get("speed", 1.3), mv.get("gait", "walk"))
            ctx["actors"][ch["id"]] = a
            ctx["_pending"] = ctx.get("_pending", []) + [(a, ch)]
    for a, ch in ctx.pop("_pending", []):           # actions may refer to other actors: resolve after all exist
        _actions(a, ch.get("actions", []), P, random.Random(3), sc)
    t0 = time.time()
    for a in ctx["actors"].values():
        a.bake(frames, hf, step=1)
    for g in ctx["groups"].values():
        for a in g["members"]:
            a.bake(frames, hf, step=2)
    ctx["bake_seconds"] = round(time.time() - t0, 1)
    for pr in sc.get("props", []):
        prop(pr, P)
    for ef in sc.get("effects", []) + info.get("effects", []):
        effect(ef, ctx, sc)
    for lab in sc.get("labels", []):
        ge.text_label(lab["text"], tuple(P(lab["at"], z=lab.get("z", 2.0))), lab.get("size", 0.5),
                      lab.get("color", "#f4ecd8"), bpy.context.scene.collection)
    camera(sc, ctx)
    return ctx


def _actions(a, acts, P, rng, sc):
    for ac in acts:
        o = {k: v for k, v in ac.items() if k not in ("do", "from", "to", "spread", "blend")}
        if "at" in o:
            o["at"] = tuple(P(o["at"], z=o.get("at_z")))
        sp = rng.uniform(0, ac.get("spread", 0.0))
        if not hasattr(a, "_a_" + ac["do"]):
            raise SceneError("%s: unknown action %r" % (sc["id"], ac["do"]))
        a.act(ac["do"], ac.get("from", 0.0) + sp, ac.get("to", sc["duration"]) + sp, ac.get("blend", 0.35), **o)


def prop(pr, P):
    k = pr["kind"]
    at = P(pr["at"])
    if k == "eagle_standard":             # an abandoned eagle standard, leaning in the mud
        g = Grid(jitter=0.08)
        g.box(0, 0, 0, 0, 0, 34, "#6d4a2a")
        gold = "#d6aa3c"
        g.box(-1, 1, -1, 1, 35, 36, gold, mat=1)
        g.box(-4, 4, 0, 0, 37, 38, gold, mat=1)
        g.box(-3, 3, 0, 0, 39, 39, gold, mat=1)
        g.box(0, 0, 0, 1, 38, 40, gold, mat=1)
        ob = g.to_object("eagle_standard", 0.062)
        ob.location = at
        ob.rotation_euler = (math.radians(pr.get("tilt", 28)), 0, math.radians(pr.get("rot", 0)))
    elif k == "campfire":
        src = ge._kind("campfire", ge._fire_grid, 0.1, 1)
        voxel.instance(src, "fire", at, 0, 1.0)
        lighting.point_light(at + Vector((0, 0, 0.8)), power=120)
    else:
        raise SceneError("unknown prop %r" % k)


def effect(ef, ctx, sc):
    if ef == "rain" or (isinstance(ef, dict) and ef.get("kind") == "rain"):
        c = ctx["P"](sc["camera"].get("subject", "road_center")) if isinstance(sc["camera"].get("subject"), str) else Vector((0, 0, 0))
        ge.rain((c.x, c.y, c.z), ctx["frames"], ctx["fps"], count=(ef.get("count", 2600) if isinstance(ef, dict) else 2600))
    elif isinstance(ef, dict) and ef.get("kind") == "javelins":
        javelins(ef, ctx)
    else:
        raise SceneError("unknown effect %r" % (ef,))


def javelins(ef, ctx):
    """Javelins arcing from one place to another between t0 and t1 (no impacts shown)."""
    P, fps, frames = ctx["P"], ctx["fps"], ctx["frames"]
    a, b = P(ef["from"]), P(ef["to"])
    r = random.Random(ef.get("seed", 2))
    g = Grid(jitter=0.05)
    g.box(0, 0, -14, 12, 0, 0, "#6d4a2a")
    g.box(0, 0, 13, 16, 0, 0, "#a7aaae", mat=1)
    me_ob = g.to_object("javelin_src", 0.062)
    me_ob.hide_render = True
    for n in range(ef.get("count", 12)):
        ob = voxel.instance(me_ob, "javelin", (0, 0, -50))
        ob.hide_render = False
        t0 = r.uniform(ef.get("t0", 0.5), ef.get("t1", 3.0))
        dur = r.uniform(0.9, 1.3)
        s = a + Vector((r.uniform(-6, 6), r.uniform(-4, 4), 1.8))
        e = b + Vector((r.uniform(-5, 5), r.uniform(-6, 6), 0.3))
        hgt = r.uniform(3, 5)
        for f in range(1, frames + 1):
            t = (f - 1) / fps
            u = (t - t0) / dur
            if u < 0 or u > 1:
                ob.location = (0, 0, -50)
            else:
                p = s.lerp(e, u) + Vector((0, 0, 4 * hgt * u * (1 - u)))
                q = s.lerp(e, u + 0.02) + Vector((0, 0, 4 * hgt * (u + 0.02) * (1 - u - 0.02)))
                ob.location = p
                d = q - p
                ob.rotation_euler = d.to_track_quat("Y", "Z").to_euler()
            ob.keyframe_insert("location", frame=f)
            ob.keyframe_insert("rotation_euler", frame=f)


def camera(sc, ctx):
    cam = dict(sc["camera"])
    preset = cam.pop("preset")
    subj = cam.pop("subject", None)
    P = ctx["P"]
    heading = None
    aim = cam.pop("aim", None)          # a fixed point offset (dx, dy, dz) added to the subject
    key = subj if isinstance(subj, str) else None
    if key in ctx["actors"]:
        a = ctx["actors"][subj]
        zh = cam.pop("subject_height", 1.55)

        def subject(t):
            p = a.position(t)
            return Vector((p.x, p.y, ctx["height"](p.x, p.y) + zh))
        heading = lambda t: a.velocity(t).to_3d()
    elif key in ctx["groups"]:
        g = ctx["groups"][subj]
        zh = cam.pop("subject_height", 1.2)
        subject = lambda t: g["center"](t) + Vector((0, 0, zh))
        heading = g["heading"]
    else:
        pt = P(subj) if subj is not None else Vector((0, 0, 1))
        zh = cam.pop("subject_height", 0.0)
        subject = lambda t: pt + Vector((0, 0, zh))
    if aim:
        base_subject = subject
        subject = lambda t: base_subject(t) + Vector(aim)
    if "from" in cam:
        cam["from"] = tuple(P(cam["from"], z=0))
    cam = dict(cam, ground=ctx["height"])
    ctx["camera_desc"] = camera_rig.shoot(preset, ctx["frames"], ctx["fps"], subject, heading, **cam)


def _mem_ok():
    try:
        import memory_manager
        return memory_manager.status()["level"] != "critical"
    except Exception:
        return True


def render(sc, outdir, quality="preview", res=(1280, 720), samples=None, frange=None, engine="eevee", device="CPU"):
    os.makedirs(outdir, exist_ok=True)
    t0 = time.time()
    ctx = build_scene(sc)
    build_s = round(time.time() - t0, 1)
    if engine == "cycles":
        rs = render_settings.apply_cycles(res, ctx["fps"], samples or 32, device)
    else:
        rs = render_settings.apply(quality, res, ctx["fps"], samples)
    s = bpy.context.scene
    a, b = frange or (1, ctx["frames"])
    log = {"scene": sc["id"], "frames": ctx["frames"], "settings": rs, "build_seconds": build_s,
           "bake_seconds": ctx["bake_seconds"], "camera": ctx.get("camera_desc"), "rendered": [], "skipped": 0}
    times = []
    for f in range(a, b + 1):
        path = os.path.join(outdir, "f_%04d.png" % f)
        if os.path.exists(path) and os.path.getsize(path) > 2000:
            log["skipped"] += 1
            continue
        if not _mem_ok():
            log["stopped"] = "memory critical before frame %d" % f
            json.dump(log, open(os.path.join(outdir, "render_log.json"), "w"), indent=1)
            print("BLOCKY: memory critical, stopping cleanly (resume later)")
            sys.exit(75)
        tf = time.time()
        s.frame_set(f)
        s.render.filepath = path + ".tmp.png"
        bpy.ops.render.render(write_still=True)
        os.replace(path + ".tmp.png", path)            # a frame is only "done" once fully written
        times.append(time.time() - tf)
        print("BLOCKY: %s frame %d/%d %.1fs" % (sc["id"], f, ctx["frames"], times[-1]), flush=True)
    log["rendered"] = len(times)
    log["seconds_per_frame"] = round(sum(times) / len(times), 2) if times else None
    log["total_seconds"] = round(time.time() - t0, 1)
    json.dump(log, open(os.path.join(outdir, "render_log.json"), "w"), indent=1)
    return log


def still(sc, t, out, quality="preview", res=(1280, 720), samples=None):
    ctx = build_scene(sc)
    render_settings.apply(quality, res, ctx["fps"], samples)
    s = bpy.context.scene
    s.frame_set(min(ctx["frames"], int(round(t * ctx["fps"])) + 1))
    s.render.filepath = out
    bpy.ops.render.render(write_still=True)


if __name__ == "__main__":
    a = sys.argv[sys.argv.index("--") + 1:]

    def opt(n, d=None):
        return a[a.index(n) + 1] if n in a else d
    sc = json.load(open(a[0]))
    res = tuple(int(x) for x in opt("--res", "1280x720").split("x"))
    q = opt("--quality", "preview")
    smp = int(opt("--samples")) if opt("--samples") else None
    try:
        if opt("--still") is not None:
            still(sc, float(opt("--still")), os.path.abspath(opt("--out")), q, res, smp)
        else:
            fr = tuple(int(x) for x in opt("--frames").split("-")) if opt("--frames") else None
            render(sc, os.path.abspath(a[1]), q, res, smp, fr, opt("--engine", "eevee"), opt("--device", "CPU"))
    except SceneError as e:
        print("BLOCKY-ERROR: " + str(e))
        sys.exit(2)
