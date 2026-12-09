"""Voxel building blocks shared by every Blender module (runs inside Blender).

A `Grid` holds coloured voxels on an integer lattice; `Grid.to_object()` turns it into ONE mesh with only the
outside faces (hidden faces between touching voxels are removed), a per-face colour attribute ("Col") and,
optionally, vertex groups (used to skin characters to their armature). Every voxel object shares the
materials made by `materials()`, which also carry the scene's distance fog, so a whole set costs one shader.
"""
import math
import random

import bpy
import numpy as np


def hex_lin(h):
    """'#rrggbb' -> linear RGB floats (Blender colour attributes are linear)."""
    h = h.lstrip("#")
    c = [int(h[i:i + 2], 16) / 255.0 for i in (0, 2, 4)]
    return tuple(x / 12.92 if x <= 0.04045 else ((x + 0.055) / 1.055) ** 2.4 for x in c)


def mix(a, b, t):
    return tuple(x + (y - x) * t for x, y in zip(a, b))


def shade(c, k):
    return tuple(max(0.0, min(1.0, x * k)) for x in c)


class Grid:
    """Sparse voxel grid: {(i, j, k): (rgb, group)}. Colours are linear RGB tuples or '#hex' strings."""

    def __init__(self, jitter=0.08, seed=1):
        self.v = {}
        self.jitter = jitter
        self.rng = random.Random(seed)

    def put(self, i, j, k, col, group=0, jitter=None, mat=0):
        """mat: 0 matte, 1 metal, 2 glowing (see MAT_ORDER)."""
        if isinstance(col, str):
            col = hex_lin(col)
        jt = self.jitter if jitter is None else jitter
        if jt:
            col = shade(col, 1.0 + self.rng.uniform(-jt, jt))
        self.v[(int(i), int(j), int(k))] = (col, group, mat)

    def box(self, x0, x1, y0, y1, z0, z1, col, group=0, jitter=None, mat=0):
        """Inclusive box. col may be a function (i, j, k) -> colour."""
        for i in range(x0, x1 + 1):
            for j in range(y0, y1 + 1):
                for k in range(z0, z1 + 1):
                    self.put(i, j, k, col(i, j, k) if callable(col) else col, group, jitter, mat)

    def ball(self, cx, cy, cz, r, col, group=0, holes=0.0, squash=1.0, jitter=None, mat=0):
        ri = int(math.ceil(r))
        for i in range(-ri, ri + 1):
            for j in range(-ri, ri + 1):
                for k in range(-ri, ri + 1):
                    if i * i + j * j + (k / squash) ** 2 <= r * r and self.rng.random() >= holes:
                        self.put(cx + i, cy + j, cz + k, col(i, j, k) if callable(col) else col, group, jitter, mat)

    def remove(self, i, j, k):
        self.v.pop((i, j, k), None)

    def has(self, i, j, k):
        return (i, j, k) in self.v

    def to_object(self, name, size, origin=(0, 0, 0), groups=None, collection=None):
        me = build_mesh(name, self.v, size, origin, groups)
        for m in MAT_ORDER:
            me.materials.append(materials()[m])
        ob = bpy.data.objects.new(name, me)
        (collection or bpy.context.scene.collection).objects.link(ob)
        return ob


# the 6 face directions and their 4 corners (counter-clockwise seen from outside)
_DIRS = [
    ((1, 0, 0), [(1, 0, 0), (1, 1, 0), (1, 1, 1), (1, 0, 1)]),
    ((-1, 0, 0), [(0, 0, 0), (0, 0, 1), (0, 1, 1), (0, 1, 0)]),
    ((0, 1, 0), [(0, 1, 0), (0, 1, 1), (1, 1, 1), (1, 1, 0)]),
    ((0, -1, 0), [(0, 0, 0), (1, 0, 0), (1, 0, 1), (0, 0, 1)]),
    ((0, 0, 1), [(0, 0, 1), (1, 0, 1), (1, 1, 1), (0, 1, 1)]),
    ((0, 0, -1), [(0, 0, 0), (0, 1, 0), (1, 1, 0), (1, 0, 0)]),
]
# a little baked shading per face direction: tops bright, bottoms dark (reads well even in flat light)
_FACE_TONE = [0.93, 0.93, 0.96, 0.96, 1.0, 0.7]


def build_mesh(name, vox, size, origin=(0, 0, 0), groups=None):
    """vox: {(i,j,k): (rgb, group, mat)} -> bpy mesh (outer faces only). groups: list of vertex-group names."""
    me = bpy.data.meshes.new(name)
    if not vox:
        return me
    keys = np.array(list(vox.keys()), dtype=np.int64)
    vals = list(vox.values())
    cols = np.array([v[0] for v in vals], dtype=np.float32)
    grp = np.array([v[1] for v in vals], dtype=np.int32)
    mat = np.array([v[2] for v in vals], dtype=np.int32)
    lo = keys.min(0) - 1
    shp = keys.max(0) - lo + 2
    occ = np.zeros(shp, dtype=bool)
    idx = keys - lo
    occ[idx[:, 0], idx[:, 1], idx[:, 2]] = True
    verts, fcol, fgrp, fmat = [], [], [], []
    for (d, corners), tone in zip(_DIRS, _FACE_TONE):
        nb = idx + np.array(d)
        exposed = ~occ[nb[:, 0], nb[:, 1], nb[:, 2]]
        if not exposed.any():
            continue
        base = keys[exposed].astype(np.float32)
        quad = base[:, None, :] + np.array(corners, dtype=np.float32)[None, :, :]   # (F,4,3)
        verts.append(quad.reshape(-1, 3))
        fcol.append(cols[exposed] * tone)
        fgrp.append(grp[exposed])
        fmat.append(mat[exposed])
    V = np.concatenate(verts) * size + np.array(origin, dtype=np.float32)
    C = np.concatenate(fcol)
    G = np.concatenate(fgrp)
    M = np.concatenate(fmat)
    nf = len(C)
    me.vertices.add(len(V))
    me.vertices.foreach_set("co", V.astype(np.float32).ravel())
    me.loops.add(nf * 4)
    me.loops.foreach_set("vertex_index", np.arange(nf * 4, dtype=np.int32))
    me.polygons.add(nf)
    me.polygons.foreach_set("loop_start", np.arange(0, nf * 4, 4, dtype=np.int32))
    me.polygons.foreach_set("material_index", M.astype(np.int32))
    me.update(calc_edges=True)
    at = me.color_attributes.new("Col", "FLOAT_COLOR", "CORNER")
    rgba = np.concatenate([C, np.ones((nf, 1), np.float32)], 1)
    at.data.foreach_set("color", np.repeat(rgba, 4, axis=0).ravel())
    me["face_groups"] = G.tolist() if groups else []
    me["_groups"] = list(groups or [])
    return me


def add_vertex_groups(ob):
    """After build_mesh(..., groups): one vertex group per name, each vertex weighted 1 to its voxel's group.
    Vertex groups belong to the object, so call this for every object that uses the mesh."""
    me = ob.data
    names = list(me.get("_groups", []))
    G = np.array(me.get("face_groups", []), dtype=np.int32)
    for gi, nm in enumerate(names):
        vg = ob.vertex_groups.new(name=nm)
        faces = np.where(G == gi)[0]
        if len(faces):
            vi = (faces[:, None] * 4 + np.arange(4)[None, :]).ravel()
            vg.add(vi.tolist(), 1.0, "REPLACE")


# ---------------------------------------------------------------- materials + fog

_MATS = {}
MAT_ORDER = ["voxel", "voxel_metal", "voxel_emit"]
FOG = {"color": (0.6, 0.6, 0.65), "density": 0.02, "start": 8.0, "height": 0.0}


def _fog_factor(nt, x=-400):
    """Node chain: 1 - exp(-max(0, view_distance - start) * density)  -> returns the output socket."""
    n = nt.nodes
    cam = n.new("ShaderNodeCameraData"); cam.location = (x - 600, -300)
    sub = n.new("ShaderNodeMath"); sub.operation = "SUBTRACT"; sub.location = (x - 400, -300)
    sub.inputs[1].default_value = FOG["start"]; sub.name = "fog_start"
    mx = n.new("ShaderNodeMath"); mx.operation = "MAXIMUM"; mx.inputs[1].default_value = 0.0; mx.location = (x - 250, -300)
    mul = n.new("ShaderNodeMath"); mul.operation = "MULTIPLY"; mul.location = (x - 100, -300)
    mul.inputs[1].default_value = -FOG["density"]; mul.name = "fog_density"
    ex = n.new("ShaderNodeMath"); ex.operation = "EXPONENT"; ex.location = (x + 50, -300)
    inv = n.new("ShaderNodeMath"); inv.operation = "SUBTRACT"; inv.inputs[0].default_value = 1.0; inv.location = (x + 200, -300)
    l = nt.links
    l.new(cam.outputs["View Distance"], sub.inputs[0])
    l.new(sub.outputs[0], mx.inputs[0])
    l.new(mx.outputs[0], mul.inputs[0])
    l.new(mul.outputs[0], ex.inputs[0])
    l.new(ex.outputs[0], inv.inputs[1])
    return inv.outputs[0]


def _with_fog(mat, shader_out):
    nt = mat.node_tree
    fac = _fog_factor(nt)
    em = nt.nodes.new("ShaderNodeEmission"); em.name = "fog_color"
    em.inputs["Color"].default_value = (*FOG["color"], 1)
    ms = nt.nodes.new("ShaderNodeMixShader")
    out = nt.nodes.new("ShaderNodeOutputMaterial")
    nt.links.new(fac, ms.inputs[0])
    nt.links.new(shader_out, ms.inputs[1])
    nt.links.new(em.outputs[0], ms.inputs[2])
    nt.links.new(ms.outputs[0], out.inputs["Surface"])


def _new_mat(name):
    m = bpy.data.materials.new(name)
    if hasattr(m, "use_nodes"):
        m.use_nodes = True
    m.node_tree.nodes.clear()
    return m


def materials():
    if _MATS and all(m.name in bpy.data.materials for m in _MATS.values()):
        return _MATS
    _MATS.clear()
    # voxel: colour from the attribute, matte
    m = _new_mat("voxel")
    nt = m.node_tree
    at = nt.nodes.new("ShaderNodeAttribute"); at.attribute_name = "Col"; at.attribute_type = "GEOMETRY"
    bs = nt.nodes.new("ShaderNodeBsdfPrincipled")
    bs.inputs["Roughness"].default_value = 0.85
    nt.links.new(at.outputs["Color"], bs.inputs["Base Color"])
    _with_fog(m, bs.outputs[0])
    _MATS["voxel"] = m
    # metal: same colours, shinier (helmets, armour, eagle)
    m = _new_mat("voxel_metal")
    nt = m.node_tree
    at = nt.nodes.new("ShaderNodeAttribute"); at.attribute_name = "Col"
    bs = nt.nodes.new("ShaderNodeBsdfPrincipled")
    bs.inputs["Roughness"].default_value = 0.35
    bs.inputs["Metallic"].default_value = 0.8
    nt.links.new(at.outputs["Color"], bs.inputs["Base Color"])
    _with_fog(m, bs.outputs[0])
    _MATS["voxel_metal"] = m
    # emit: fire, torches, lit windows (colour attribute glows)
    m = _new_mat("voxel_emit")
    nt = m.node_tree
    at = nt.nodes.new("ShaderNodeAttribute"); at.attribute_name = "Col"
    em = nt.nodes.new("ShaderNodeEmission"); em.inputs["Strength"].default_value = 2.5
    nt.links.new(at.outputs["Color"], em.inputs["Color"])
    out = nt.nodes.new("ShaderNodeOutputMaterial")
    nt.links.new(em.outputs[0], out.inputs["Surface"])
    _MATS["voxel_emit"] = m
    # water: dark, glossy
    m = _new_mat("water")
    nt = m.node_tree
    bs = nt.nodes.new("ShaderNodeBsdfPrincipled")
    bs.inputs["Base Color"].default_value = (0.02, 0.035, 0.03, 1)
    bs.inputs["Roughness"].default_value = 0.08
    _with_fog(m, bs.outputs[0])
    _MATS["water"] = m
    # rain streaks: faint, see-through
    m = _new_mat("rain")
    nt = m.node_tree
    em = nt.nodes.new("ShaderNodeEmission"); em.inputs["Color"].default_value = (0.7, 0.75, 0.8, 1)
    em.inputs["Strength"].default_value = 0.35
    tr = nt.nodes.new("ShaderNodeBsdfTransparent")
    ms = nt.nodes.new("ShaderNodeMixShader"); ms.inputs[0].default_value = 0.6
    out = nt.nodes.new("ShaderNodeOutputMaterial")
    nt.links.new(em.outputs[0], ms.inputs[1]); nt.links.new(tr.outputs[0], ms.inputs[2])
    nt.links.new(ms.outputs[0], out.inputs["Surface"])
    if hasattr(m, "surface_render_method"):
        m.surface_render_method = "BLENDED"
    _MATS["rain"] = m
    return _MATS


def set_fog(color, density, start):
    """Change the fog of every voxel material (call after materials())."""
    FOG.update(color=tuple(color), density=density, start=start)
    for m in materials().values():
        n = m.node_tree.nodes
        if "fog_color" in n:
            n["fog_color"].inputs["Color"].default_value = (*color, 1)
            n["fog_start"].inputs[1].default_value = start
            n["fog_density"].inputs[1].default_value = -density


def instance(src, name, loc, rot_z=0.0, scale=1.0, collection=None):
    """A linked duplicate (shares mesh data: cheap memory, one build)."""
    ob = bpy.data.objects.new(name, src.data)
    ob.location = loc
    ob.rotation_euler = (0, 0, rot_z)
    ob.scale = (scale, scale, scale)
    (collection or bpy.context.scene.collection).objects.link(ob)
    return ob


def collection(name):
    c = bpy.data.collections.get(name) or bpy.data.collections.new(name)
    if c.name not in bpy.context.scene.collection.children:
        bpy.context.scene.collection.children.link(c)
    return c
