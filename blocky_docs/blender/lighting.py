"""Lighting presets (runs inside Blender): sun, sky gradient, ambient light and the matching distance fog.

    apply(name, overrides=None) -> dict of the values used

Every preset sets the fog colour to the sky's horizon colour, so far trees melt into the sky (the
"atmospheric depth" of the reference pictures). Presets live in PRESETS; a scene may override any value
with "lighting": {"preset": "golden_fog", "sun_strength": 3.0, ...}.
"""
import math

import bpy

import voxel

PRESETS = {
    # low warm sun through haze: the look of the forest reference picture
    "golden_fog": dict(sun_elev=14, sun_az=215, sun_color=(1.0, 0.66, 0.38), sun_strength=4.5, sun_angle=3,
                       horizon=(0.95, 0.6, 0.34), zenith=(0.3, 0.42, 0.62), world_strength=0.7,
                       fog_density=0.014, fog_start=14, exposure=0.0, fog_color=(0.82, 0.52, 0.3)),
    # soft grey daylight, heavy rain
    "overcast_rain": dict(sun_elev=48, sun_az=200, sun_color=(0.78, 0.83, 0.88), sun_strength=1.4, sun_angle=25,
                          horizon=(0.42, 0.47, 0.49), zenith=(0.22, 0.26, 0.29), world_strength=1.0,
                          fog_density=0.03, fog_start=7, exposure=0.1, fog_color=(0.34, 0.4, 0.41)),
    # darker storm for the ambush and the bog
    "storm_dark": dict(sun_elev=35, sun_az=160, sun_color=(0.62, 0.7, 0.8), sun_strength=1.1, sun_angle=30,
                       horizon=(0.27, 0.31, 0.33), zenith=(0.12, 0.14, 0.17), world_strength=0.9,
                       fog_density=0.038, fog_start=5, exposure=0.3, fog_color=(0.24, 0.28, 0.3)),
    # torch-lit night: blue moonlight, orange fires added by the set
    "night_torch": dict(sun_elev=40, sun_az=120, sun_color=(0.55, 0.65, 1.0), sun_strength=0.35, sun_angle=2,
                        horizon=(0.07, 0.08, 0.14), zenith=(0.015, 0.02, 0.05), world_strength=0.6,
                        fog_density=0.02, fog_start=12, exposure=0.6),
    # morning camp: cool shadows, warm light
    "morning_camp": dict(sun_elev=22, sun_az=110, sun_color=(1.0, 0.84, 0.66), sun_strength=3.6, sun_angle=3,
                         horizon=(0.78, 0.76, 0.72), zenith=(0.35, 0.5, 0.72), world_strength=0.8,
                         fog_density=0.006, fog_start=25, exposure=0.0, fog_color=(0.72, 0.72, 0.7)),
    # neutral studio light for map tables and infographics
    "map_studio": dict(sun_elev=55, sun_az=210, sun_color=(1.0, 0.95, 0.88), sun_strength=3.0, sun_angle=6,
                       horizon=(0.16, 0.15, 0.14), zenith=(0.05, 0.05, 0.06), world_strength=0.9,
                       fog_density=0.0, fog_start=50, exposure=0.0),
}


def _world(horizon, zenith, strength):
    w = bpy.data.worlds.get("sky") or bpy.data.worlds.new("sky")
    bpy.context.scene.world = w
    if hasattr(w, "use_nodes"):
        w.use_nodes = True
    nt = w.node_tree
    nt.nodes.clear()
    tc = nt.nodes.new("ShaderNodeTexCoord")
    sep = nt.nodes.new("ShaderNodeSeparateXYZ")
    ramp = nt.nodes.new("ShaderNodeValToRGB")
    ramp.color_ramp.elements[0].position = 0.5
    ramp.color_ramp.elements[0].color = (*horizon, 1)
    ramp.color_ramp.elements[1].position = 0.85
    ramp.color_ramp.elements[1].color = (*zenith, 1)
    mapr = nt.nodes.new("ShaderNodeMapRange")       # direction z (-1..1) -> 0..1
    mapr.inputs["From Min"].default_value = -1
    mapr.inputs["From Max"].default_value = 1
    bg = nt.nodes.new("ShaderNodeBackground")
    bg.inputs["Strength"].default_value = strength
    out = nt.nodes.new("ShaderNodeOutputWorld")
    nt.links.new(tc.outputs["Generated"], sep.inputs[0])
    nt.links.new(sep.outputs["Z"], mapr.inputs["Value"])
    nt.links.new(mapr.outputs["Result"], ramp.inputs["Fac"])
    nt.links.new(ramp.outputs["Color"], bg.inputs["Color"])
    nt.links.new(bg.outputs[0], out.inputs["Surface"])
    return w


def apply(name, overrides=None):
    p = dict(PRESETS[name])
    p.update(overrides or {})
    sc = bpy.context.scene
    for ob in [o for o in sc.objects if o.get("_sun")]:
        bpy.data.objects.remove(ob)
    sun = bpy.data.lights.new("sun", "SUN")
    sun.color = p["sun_color"]
    sun.energy = p["sun_strength"]
    sun.angle = math.radians(p["sun_angle"])
    if hasattr(sun, "use_shadow"):
        sun.use_shadow = True
    so = bpy.data.objects.new("sun", sun)
    so["_sun"] = True
    sc.collection.objects.link(so)
    el, az = math.radians(p["sun_elev"]), math.radians(p["sun_az"])
    so.rotation_euler = (math.pi / 2 - el, 0, az)
    _world(p["horizon"], p["zenith"], p["world_strength"])
    voxel.materials()
    voxel.set_fog(p.get("fog_color", p["horizon"]), p["fog_density"], p["fog_start"])
    sc.view_settings.exposure = p["exposure"]
    return p


def point_light(loc, color=(1.0, 0.55, 0.2), power=150, radius=0.3, name="fire"):
    li = bpy.data.lights.new(name, "POINT")
    li.color = color
    li.energy = power
    li.shadow_soft_size = radius
    ob = bpy.data.objects.new(name, li)
    ob.location = loc
    bpy.context.scene.collection.objects.link(ob)
    return ob


def flicker(light_ob, frames, base, seed=0):
    """Fire flicker: keyframe the light's power with smooth random wobble."""
    import random
    r = random.Random(seed)
    for f in range(1, frames + 1, 3):
        light_ob.data.energy = base * (0.75 + 0.5 * r.random())
        light_ob.data.keyframe_insert("energy", frame=f)
