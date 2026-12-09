"""Voxel environments (runs inside Blender).

    build(env_id, variant=None) -> {"anchors": {name: (x, y, z)}, "rain_center": ..., "lights": [...]}

Each environment is described by a registry file, blocky_docs/assets/environments/<id>.json:
    {"id", "builder", "description", "params": {...}, "anchors": {name: [x, y, z]}, "variants": {...}}
The builder makes the set from its params (same seed -> same set, every time), so a place looks the same in
every scene that uses it. Anchors are the named spots scenes refer to ("road_start", "hill_top", ...).

Builders: forest_road (forest, muddy road, optional hill + rampart, bog, puddles), roman_camp,
rome_terrace (night, marble, city below), map_table (schematic relief map with 3D labels).
Trees are built once per kind and reused as linked duplicates (cheap in memory and time).

Standalone check (one still of a set):
    blender -b --python blocky_docs/blender/generate_environment.py -- <env_id> <out.png> [--variant v]
"""
import json
import math
import os
import random
import sys

import bpy
import numpy as np
from mathutils import Vector

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import voxel  # noqa: E402
from voxel import Grid, hex_lin, shade, mix  # noqa: E402

HERE = os.path.dirname(os.path.abspath(__file__))
REG = os.path.join(os.path.dirname(HERE), "assets", "environments")

PALETTES = {
    "autumn": ["#4f6b2a", "#5d7a2f", "#6e8a34", "#8a8f2e", "#b07a26", "#c28a2c", "#9c5a1e", "#466226"],
    "summer": ["#3f6424", "#4b7228", "#56802c", "#3a5a22", "#62893a"],
    "dark": ["#2f4a22", "#35532a", "#2a4020", "#3b5a2c", "#4a5e2a"],
    "conifer": ["#22402a", "#2a4a2e", "#1f3a26", "#2f5232"],
}


def load(env_id):
    with open(os.path.join(REG, env_id + ".json")) as f:
        return json.load(f)


# ---------------------------------------------------------------- noise + helpers

def value_noise(shape, scale, seed):
    """Smooth 2D noise in -1..1 on a grid of `shape` cells, features about `scale` cells wide."""
    r = np.random.default_rng(seed)
    gx, gy = int(shape[0] / scale) + 3, int(shape[1] / scale) + 3
    g = r.uniform(-1, 1, (gx, gy))
    xs = np.arange(shape[0]) / scale
    ys = np.arange(shape[1]) / scale
    x0, y0 = np.floor(xs).astype(int), np.floor(ys).astype(int)
    fx, fy = xs - x0, ys - y0
    fx, fy = fx * fx * (3 - 2 * fx), fy * fy * (3 - 2 * fy)
    a = g[x0][:, y0]; b = g[x0 + 1][:, y0]; c = g[x0][:, y0 + 1]; d = g[x0 + 1][:, y0 + 1]
    FX, FY = fx[:, None], fy[None, :]
    return a * (1 - FX) * (1 - FY) + b * FX * (1 - FY) + c * (1 - FX) * FY + d * FX * FY


def smoothstep(e0, e1, x):
    t = np.clip((x - e0) / (e1 - e0), 0, 1)
    return t * t * (3 - 2 * t)


def ground_plate(xr, yr, col, z=0.0, size=0.5):
    """A flat voxel ground (used by the character lineup)."""
    g = Grid(jitter=0.1)
    for i in range(int(xr[0] / size), int(xr[1] / size)):
        for j in range(int(yr[0] / size), int(yr[1] / size)):
            g.put(i, j, -1, col)
    return g.to_object("ground", size, (0, 0, z))


# ---------------------------------------------------------------- vegetation + props (built once, instanced)

_KINDS = {}


def _kind(name, maker, *args):
    if name not in _KINDS:
        g = maker(*args)
        ob = g.to_object("kind_" + name, args[0] if isinstance(args[0], float) else 0.18,
                         collection=_hidden())
        _KINDS[name] = ob
    return _KINDS[name]


def _hidden():
    c = bpy.data.collections.get("_library")
    if c is None:
        c = bpy.data.collections.new("_library")
        bpy.context.scene.collection.children.link(c)
        c.hide_render = True
        c.hide_viewport = True
    return c


def broadleaf(size, seed, palette, height=26):
    """Oak/beech-like tree: trunk, a few branches, a lumpy crown with gaps."""
    r = random.Random(seed)
    g = Grid(jitter=0.12, seed=seed)
    bark = hex_lin("#4a3424")
    h = height + r.randint(-5, 5)
    g.box(-1, 0, -1, 0, 0, h, lambda i, j, k: shade(bark, 0.8 + 0.4 * r.random()))
    g.box(-2, 1, -2, 1, 0, 1, bark)                     # root flare
    leaves = [hex_lin(c) for c in PALETTES[palette]]
    blobs = [(0, 0, h + 2, 7.5)]
    for _ in range(5):
        a = r.uniform(0, 6.28)
        rr = r.uniform(3, 6)
        blobs.append((int(math.cos(a) * rr), int(math.sin(a) * rr), h + r.randint(-4, 3), r.uniform(4.5, 6.5)))
    for (bx, by, bz, br) in blobs[1:]:                   # branches toward each blob
        n = max(abs(bx), abs(by), 1)
        for s in range(n + 1):
            g.put(round(bx * s / n), round(by * s / n), bz - 3 + round(2 * s / n), bark)
    for (bx, by, bz, br) in blobs:
        base = r.choice(leaves)

        def col(i, j, k, base=base):
            return r.choice(leaves) if r.random() < 0.35 else shade(base, 0.85 + 0.1 * k / br)
        g.ball(bx, by, bz, br, col, holes=0.12, squash=0.8)
    return g


def conifer(size, seed, height=44):
    r = random.Random(seed)
    g = Grid(jitter=0.1, seed=seed)
    h = height + r.randint(-6, 6)
    g.box(-1, 0, -1, 0, 0, h, "#3f2c1f")
    leaves = [hex_lin(c) for c in PALETTES["conifer"]]
    for k in range(10, h + 3):
        rad = (h + 3 - k) * 0.22 + (1.3 if (k % 4 < 2 and k < h - 3) else 0)
        ri = int(rad)
        for i in range(-ri, ri + 1):
            for j in range(-ri, ri + 1):
                if i * i + j * j <= rad * rad and r.random() > 0.15:
                    g.put(i, j, k, r.choice(leaves))
    return g


def dead_tree(size, seed, height=30):
    r = random.Random(seed)
    g = Grid(jitter=0.12, seed=seed)
    grey = hex_lin("#5b5148")
    h = height + r.randint(-6, 4)
    g.box(-1, 0, -1, 0, 0, h, grey)
    for _ in range(6):
        k = r.randint(h // 3, h)
        a = r.uniform(0, 6.28)
        for s in range(1, r.randint(4, 9)):
            g.put(round(math.cos(a) * s), round(math.sin(a) * s), k + s // 2, grey)
    return g


def bush(size, seed, palette):
    r = random.Random(seed)
    g = Grid(jitter=0.12, seed=seed)
    leaves = [hex_lin(c) for c in PALETTES[palette]]
    for _ in range(3):
        g.ball(r.randint(-2, 2), r.randint(-2, 2), r.randint(1, 3), r.uniform(2.2, 3.5),
               lambda i, j, k: r.choice(leaves), holes=0.15)
    return g


def fern(size, seed):
    r = random.Random(seed)
    g = Grid(jitter=0.15, seed=seed)
    c = hex_lin("#5f7d2e")
    for a in range(7):
        ang = a * 0.9 + r.random()
        for s in range(1, 6):
            g.put(round(math.cos(ang) * s), round(math.sin(ang) * s), int(3 - abs(s - 2.5) * 0.8), shade(c, 0.8 + r.random() * 0.4))
    return g


def rock(size, seed):
    r = random.Random(seed)
    g = Grid(jitter=0.1, seed=seed)
    c = hex_lin(r.choice(["#6f6d66", "#7b776c", "#5f5d58"]))
    g.ball(0, 0, 0, r.uniform(2.5, 4), lambda i, j, k: shade(c, 0.85 + 0.3 * r.random()) if k < 2 else
           shade(hex_lin("#5a6b34"), 0.9 + 0.2 * r.random()) if r.random() < 0.3 else c, squash=0.6)
    return g


def log(size, seed):
    r = random.Random(seed)
    g = Grid(jitter=0.1, seed=seed)
    L = r.randint(14, 22)
    g.box(0, L, -1, 1, 0, 2, lambda i, j, k: shade(hex_lin("#4f3a28"), 0.8 + 0.4 * r.random()))
    g.box(0, 0, -1, 1, 0, 2, "#8a6a48"); g.box(L, L, -1, 1, 0, 2, "#8a6a48")
    return g


def reeds(size, seed):
    r = random.Random(seed)
    g = Grid(jitter=0.15, seed=seed)
    for _ in range(9):
        x, y = r.randint(-3, 3), r.randint(-3, 3)
        h = r.randint(4, 9)
        g.box(x, x, y, y, 0, h, r.choice(["#6f7a3a", "#8a8a4a", "#5d6a32"]))
    return g


# ---------------------------------------------------------------- terrain

def terrain(hfun, colfun, xr, yr, size, name="terrain", depth=3):
    """Column voxels from a height function (metres). colfun(x, y, h, top) -> colour."""
    g = Grid(jitter=0.09)
    nx, ny = int((xr[1] - xr[0]) / size), int((yr[1] - yr[0]) / size)
    X = xr[0] + (np.arange(nx) + 0.5) * size
    Y = yr[0] + (np.arange(ny) + 0.5) * size
    H = hfun(X[:, None], Y[None, :])
    L = np.round(H / size).astype(int)
    i0, j0 = int(round(xr[0] / size)), int(round(yr[0] / size))
    for a in range(nx):
        for b in range(ny):
            top = L[a, b]
            nb = min(L[max(a - 1, 0), b], L[min(a + 1, nx - 1), b], L[a, max(b - 1, 0)], L[a, min(b + 1, ny - 1)])
            for k in range(min(top - depth, nb - 1), top + 1):
                g.put(i0 + a, j0 + b, k, colfun(X[a], Y[b], H[a, b], k == top))
    ob = g.to_object(name, size)
    return ob, (lambda x, y: float(hfun(np.array([[x]]), np.array([[y]]))[0, 0]))


def scatter(kinds, pts, hf, coll, seed, scale=(0.85, 1.2)):
    r = random.Random(seed)
    out = []
    for (x, y) in pts:
        src = r.choice(kinds)
        out.append(voxel.instance(src, src.name + "_i", (x, y, hf(x, y) - 0.05), r.uniform(0, 6.28),
                                  r.uniform(*scale), coll))
    return out


def poisson(xr, yr, spacing, keep, seed, tries=30000):
    r = random.Random(seed)
    pts = []
    cell = spacing / math.sqrt(2)
    grid = {}
    for _ in range(tries):
        x, y = r.uniform(*xr), r.uniform(*yr)
        if not keep(x, y):
            continue
        ci, cj = int(x // cell), int(y // cell)
        ok = True
        for di in (-2, -1, 0, 1, 2):
            for dj in (-2, -1, 0, 1, 2):
                q = grid.get((ci + di, cj + dj))
                if q and (q[0] - x) ** 2 + (q[1] - y) ** 2 < spacing * spacing:
                    ok = False
                    break
            if not ok:
                break
        if ok:
            grid[(ci, cj)] = (x, y)
            pts.append((x, y))
    return pts


# ---------------------------------------------------------------- builders

def road_x(y, p):
    return p.get("road_amp", 3.0) * math.sin(y / p.get("road_wave", 25.0))


def forest_road(p, variant):
    seed = p.get("seed", 4)
    coll = voxel.collection("set")
    xr, yr = tuple(p.get("x_range", (-45, 45))), tuple(p.get("y_range", (-70, 70)))
    ts = p.get("terrain_voxel", 0.4)
    amp, wave = p.get("road_amp", 3.0), p.get("road_wave", 25.0)
    hill = p.get("hill", 0.0)
    bog = p.get("bog", False)
    wet = variant in ("rain", "storm", "aftermath")
    nz = value_noise((int((xr[1] - xr[0]) / ts), int((yr[1] - yr[0]) / ts)), 18, seed)
    nz2 = value_noise(nz.shape, 5, seed + 1)

    def hfun(X, Y):
        ix = np.clip(((X - xr[0]) / ts).astype(int), 0, nz.shape[0] - 1)
        iy = np.clip(((Y - yr[0]) / ts).astype(int), 0, nz.shape[1] - 1)
        base = 0.9 * nz[ix, iy] + 0.25 * nz2[ix, iy]
        rx = amp * np.sin(Y / wave)
        d = X - rx
        road = smoothstep(2.4, 5.5, np.abs(d))                       # flat road, 0 in the middle
        h = base * road
        if hill:
            h = h + hill * smoothstep(6.0, 22.0, d)
            ramp_d = np.abs(d - p.get("rampart_offset", 11.0))
            h = h + 1.3 * (ramp_d < 0.9) * (np.abs(Y) < p.get("rampart_len", 40) / 2)
        if bog:
            h = h - 0.9 * smoothstep(-5.0, -11.0, d)
        return h

    mud, mud2 = hex_lin("#4a3a2a"), hex_lin("#5c4630")
    grass = [hex_lin(c) for c in ("#4f6b2c", "#5a7530", "#46612a", "#61702f")]
    if variant in ("autumn", "golden"):
        grass += [hex_lin("#7a6a2c"), hex_lin("#8a5a26")]
    sand = hex_lin("#8a7a5a")
    rng = random.Random(seed)

    def colfun(x, y, h, top):
        d = x - amp * math.sin(y / wave)
        if not top:
            return shade(mud, 0.7)
        if abs(d) < 2.6:
            c = mud2 if rng.random() < 0.3 else mud
            return shade(c, 0.75) if wet else c
        if abs(d) < 3.6:
            return mix(mud, rng.choice(grass), 0.5)
        if hill and abs(d - p.get("rampart_offset", 11.0)) < 0.9 and abs(y) < p.get("rampart_len", 40) / 2:
            return sand
        if bog and d < -6 and h < -0.3:
            return hex_lin("#3a3a26")
        c = rng.choice(grass)
        return shade(c, 0.8) if wet else c

    ter, hf = terrain(hfun, colfun, xr, yr, ts)
    ter.users_collection[0].objects.unlink(ter)
    coll.objects.link(ter)
    pal = p.get("palette", "autumn")
    kinds = [_kind("oak%d_%s" % (i, pal), broadleaf, 0.18, seed * 10 + i, pal) for i in range(4)]
    kinds += [_kind("spruce%d" % i, conifer, 0.18, seed * 20 + i) for i in range(2)]
    if bog or variant == "aftermath":
        kinds_dead = [_kind("dead%d" % i, dead_tree, 0.18, seed * 30 + i) for i in range(2)]
    else:
        kinds_dead = []

    def keep_tree(x, y):
        d = x - road_x(y, p)
        if abs(d) < 4.2:
            return False
        if hill and abs(d - p.get("rampart_offset", 11.0)) < 2.2 and abs(y) < p.get("rampart_len", 40) / 2 + 1:
            return False
        if bog and d < -7 and hfun(np.array([[x]]), np.array([[y]]))[0, 0] < -0.4:
            return False
        return True
    pts = poisson(xr, yr, p.get("tree_spacing", 4.2), keep_tree, seed)
    scatter(kinds, pts, hf, coll, seed)
    if kinds_dead:
        bog_pts = poisson((xr[0], -8), yr, 9, lambda x, y: x - road_x(y, p) < -8, seed + 5)
        scatter(kinds_dead, bog_pts, hf, coll, seed + 5)
    small = [_kind("bush%d_%s" % (i, pal), bush, 0.18, seed * 40 + i, pal) for i in range(3)]
    small += [_kind("fern%d" % i, fern, 0.18, seed * 50 + i) for i in range(2)]
    small += [_kind("rock%d" % i, rock, 0.18, seed * 60 + i) for i in range(2)]
    pts = poisson(xr, yr, 2.6, lambda x, y: abs(x - road_x(y, p)) > 3.2, seed + 2)
    scatter(small, pts, hf, coll, seed + 2, (0.7, 1.3))
    logs = [_kind("log%d" % i, log, 0.18, seed * 70 + i) for i in range(2)]
    pts = poisson(xr, yr, 14, lambda x, y: abs(x - road_x(y, p)) > 4, seed + 3)
    scatter(logs, pts, hf, coll, seed + 3)
    if hill:     # a wattle fence along the top of the rampart (the reported Germanic fortifications)
        g = Grid(jitter=0.15, seed=seed)
        off, half = p.get("rampart_offset", 11.0), p.get("rampart_len", 40) / 2
        fs = 0.15
        for yy in np.arange(-half, half, fs):
            x = road_x(yy, p) + off - 0.6
            z = hf(x, yy) + 0.0
            for k in range(0, 9):
                if int(yy / fs) % 6 == 0 or k in (3, 4, 6, 7):
                    g.put(round(x / fs), round(yy / fs), round(z / fs) + k, "#6a5236" if k % 2 else "#57432c")
        ob = g.to_object("wattle", fs)
        ob.users_collection[0].objects.unlink(ob); coll.objects.link(ob)
    if bog or wet:
        _water_planes(p, hf, coll, wet, bog, xr, yr)
    if variant == "aftermath":
        _debris(p, hf, coll, seed)
    return {"height": hf}


def _water_planes(p, hf, coll, wet, bog, xr, yr):
    mats = voxel.materials()
    if bog:
        bpy.ops.mesh.primitive_plane_add(size=1)
        w = bpy.context.active_object
        w.name = "bog_water"
        w.scale = ((xr[1] - xr[0]) / 2, (yr[1] - yr[0]), 1)
        w.location = (xr[0] / 2 - 6, 0, -0.55)
        w.data.materials.append(mats["water"])
        for c in w.users_collection:
            c.objects.unlink(w)
        coll.objects.link(w)
        reed = [_kind("reeds%d" % i, reeds, 0.18, 90 + i) for i in range(2)]
        pts = poisson((xr[0], -6), yr, 3.0, lambda x, y: x - road_x(y, p) < -7, 77)
        scatter(reed, pts, lambda x, y: -0.6, coll, 77)
    if wet:          # puddles in the road ruts
        r = random.Random(5)
        for i in range(40):
            y = r.uniform(*yr)
            x = road_x(y, p) + r.choice((-1.1, 1.1)) + r.uniform(-0.3, 0.3)
            bpy.ops.mesh.primitive_plane_add(size=1)
            w = bpy.context.active_object
            w.name = "puddle"
            w.scale = (r.uniform(0.5, 1.0), r.uniform(1.0, 3.0), 1)
            w.location = (x, y, hf(x, y) + 0.21)
            w.data.materials.append(mats["water"])
            for c in w.users_collection:
                c.objects.unlink(w)
            coll.objects.link(w)


def _debris(p, hf, coll, seed):
    """Aftermath (non-graphic): dropped shields, broken spears, an abandoned eagle standard in the mud."""
    r = random.Random(seed + 9)
    g = Grid(jitter=0.1, seed=seed)
    s = 0.062
    for n in range(14):
        y = r.uniform(-14, 14)
        x = road_x(y, p) + r.uniform(-2.5, 2.5)
        z = hf(x, y) + 0.2
        i0, j0, k0 = round(x / s), round(y / s), round(z / s)
        if n % 2 == 0:     # a scutum lying flat
            for i in range(-4, 5):
                for j in range(-8, 9):
                    g.put(i0 + i, j0 + j, k0, "#c9a447" if abs(j) == 8 or abs(i) == 4 else "#8a2820", mat=0)
        else:              # a broken spear shaft
            a = r.uniform(0, 3.14)
            for t in range(18):
                g.put(i0 + round(math.cos(a) * t), j0 + round(math.sin(a) * t), k0, "#6d4a2a")
    ob = g.to_object("debris", s)
    ob.users_collection[0].objects.unlink(ob); coll.objects.link(ob)


def roman_camp(p, variant):
    seed = p.get("seed", 7)
    coll = voxel.collection("set")
    ts = 0.4
    xr, yr = (-60, 60), (-60, 60)
    nz = value_noise((300, 300), 25, seed)
    river_y = p.get("river_y", 34.0)

    def hfun(X, Y):
        ix = np.clip(((X - xr[0]) / ts).astype(int), 0, 299)
        iy = np.clip(((Y - yr[0]) / ts).astype(int), 0, 299)
        inside = (np.abs(X) < 24) & (np.abs(Y) < 24)
        h = 0.6 * nz[ix, iy] * (1 - inside * 0.85)
        h = h - 1.4 * smoothstep(river_y - 6, river_y, Y)
        return h
    rng = random.Random(seed)
    grass = [hex_lin(c) for c in ("#5c7a32", "#678436", "#52702c")]
    dirt = hex_lin("#7a6142")

    def colfun(x, y, h, top):
        if not top:
            return hex_lin("#4a3a2a")
        if abs(x) < 22 and abs(y) < 22 and (abs(x) < 2 or abs(y) < 2):
            return dirt                     # the camp's two main streets
        if abs(x) < 23 and abs(y) < 23 and rng.random() < 0.4:
            return mix(dirt, rng.choice(grass), 0.5)
        if y > river_y - 3:
            return hex_lin("#6b6a4a")
        return rng.choice(grass)
    ter, hf = terrain(hfun, colfun, xr, yr, ts)
    ter.users_collection[0].objects.unlink(ter); coll.objects.link(ter)
    # river
    bpy.ops.mesh.primitive_plane_add(size=1)
    w = bpy.context.active_object
    w.scale = (120, 22, 1); w.location = (0, river_y + 14, -0.9)
    w.data.materials.append(voxel.materials()["water"])
    for c in w.users_collection:
        c.objects.unlink(w)
    coll.objects.link(w)
    # palisade: pointed logs around a 48 m square, gate on the south side (-Y)
    s = 0.15
    g = Grid(jitter=0.12, seed=seed)
    half = 24
    wood = [hex_lin("#7a5a3a"), hex_lin("#6a4c30"), hex_lin("#86643f")]
    for side in range(4):
        for t in np.arange(-half, half, 0.3):
            x, y = [(t, -half), (half, t), (t, half), (-half, t)][side]
            if side == 0 and abs(t) < 3:
                continue                         # gate gap
            i0, j0 = round(x / s), round(y / s)
            c = rng.choice(wood)
            hgt = 20 + rng.randint(0, 2)
            g.box(i0, i0 + 1, j0, j0 + 1, -2, hgt, c)
            g.put(i0, j0, hgt + 1, c)
    for gx in (-4.5, 3.0):                       # gate towers
        i0, j0 = round(gx / s), round(-half / s)
        g.box(i0, i0 + 10, j0 - 5, j0 + 5, -2, 34, lambda i, j, k: rng.choice(wood) if (i + k) % 7 else hex_lin("#4e3a26"))
        g.box(i0 - 1, i0 + 11, j0 - 6, j0 + 6, 35, 36, "#5a4330")
        g.box(i0 - 1, i0 + 11, j0 - 6, j0 - 6, 37, 39, "#6a4c30"); g.box(i0 - 1, i0 + 11, j0 + 6, j0 + 6, 37, 39, "#6a4c30")
    ob = g.to_object("palisade", s)
    ob.users_collection[0].objects.unlink(ob); coll.objects.link(ob)
    # tents (contubernium tents of leather), in rows
    tent = _kind("tent", _tent_grid, 0.15, seed)
    big = _kind("praetorium", _tent_grid, 0.15, seed + 1, 1.8, "#c9b48a", "#8c2a22")
    for row in range(-3, 4):
        for col in (-5, -4, -3, 3, 4, 5):
            x, y = col * 3.6, row * 5.2 + 2
            if abs(y) < 4:
                continue
            voxel.instance(tent, "tent_i", (x, y, hf(x, y)), 0, 1.0, coll)
    voxel.instance(big, "praetorium_i", (0, 12, hf(0, 12)), 0, 1.0, coll)
    # standards and a fire
    std = _kind("vexillum", _vexillum_grid, 0.062, seed)
    for x in (-2.2, 2.2):
        voxel.instance(std, "std_i", (x, 8.3, hf(x, 8.3)), 0, 1.0, coll)
    fire = _kind("campfire", _fire_grid, 0.1, seed)
    for (x, y) in p.get("fires", [(-6, -6), (7, 5)]):
        voxel.instance(fire, "fire_i", (x, y, hf(x, y)), 0, 1.0, coll)
        import lighting
        lighting.point_light((x, y, hf(x, y) + 0.8), power=120, radius=0.4)
    crates = _kind("crate", _crate_grid, 0.1, seed)
    r = random.Random(seed)
    for _ in range(14):
        x, y = r.uniform(-20, 20), r.uniform(-20, 20)
        if abs(x) > 3 and abs(y) > 3:
            voxel.instance(crates, "crate_i", (x, y, hf(x, y)), r.uniform(0, 6), 1.0, coll)
    # forest beyond the walls
    pal = p.get("palette", "summer")
    kinds = [_kind("oak%d_%s" % (i, pal), broadleaf, 0.18, seed * 10 + i, pal) for i in range(3)]
    kinds += [_kind("spruce%d" % i, conifer, 0.18, seed * 20 + i) for i in range(2)]
    pts = poisson((-60, 60), (-60, river_y - 4), 5.5, lambda x, y: max(abs(x), abs(y)) > 31, seed)
    scatter(kinds, pts, hf, coll, seed)
    return {"height": hf}


def _tent_grid(size, seed, scale=1.0, col="#b8a27a", trim="#6d4a2a"):
    g = Grid(jitter=0.08, seed=seed)
    W, L = int(9 * scale), int(14 * scale)
    c = hex_lin(col)
    for k in range(0, W + 1):
        for j in range(0, L):
            for side in (-1, 1):
                i = side * (W - k)
                g.put(i, j - L // 2, k, shade(c, 0.9 if side < 0 else 1.0) if j % 5 else hex_lin(trim))
    g.box(0, 0, -L // 2 - 1, L // 2, W + 1, W + 1, trim)
    g.box(-1, 1, -L // 2 - 1, -L // 2 - 1, 0, 3, "#2a2018")      # dark doorway
    return g


def _vexillum_grid(size, seed):
    g = Grid(jitter=0.06, seed=seed)
    g.box(0, 0, 0, 0, 0, 44, "#6d4a2a")
    g.box(-8, 8, 0, 0, 43, 43, "#6d4a2a")
    g.box(-7, 7, 0, 0, 28, 42, lambda i, j, k: hex_lin("#d8b04a") if k in (28, 42) or abs(i) == 7 else hex_lin("#a3241c"))
    g.box(-2, 2, 1, 1, 33, 37, "#d8b04a", mat=1)
    return g


def _fire_grid(size, seed):
    r = random.Random(seed)
    g = Grid(jitter=0.2, seed=seed)
    for a in range(8):
        ang = a * 0.785
        g.put(round(math.cos(ang) * 3), round(math.sin(ang) * 3), 0, "#6a6660")
    g.box(-2, 2, -1, 1, 0, 0, "#4a3020"); g.box(-1, 1, -2, 2, 1, 1, "#4a3020")
    for _ in range(40):
        i, j = r.randint(-2, 2), r.randint(-2, 2)
        k = r.randint(1, 7 - abs(i) - abs(j))
        g.put(i, j, k, r.choice(["#ff8a1e", "#ffb53a", "#ff6a10", "#ffd36a"]), mat=2)
    return g


def _crate_grid(size, seed):
    g = Grid(jitter=0.1, seed=seed)
    g.box(0, 6, 0, 5, 0, 5, lambda i, j, k: hex_lin("#5a4026") if i in (0, 6) or k in (0, 5) else hex_lin("#8a6840"))
    return g


def rome_terrace(p, variant):
    seed = p.get("seed", 11)
    coll = voxel.collection("set")
    r = random.Random(seed)
    s = 0.25
    g = Grid(jitter=0.05, seed=seed)
    marble = [hex_lin("#d9d2c2"), hex_lin("#cfc6b4"), hex_lin("#e4dccb")]
    # terrace floor 22 x 16 m, checker of marble
    for i in range(-44, 44):
        for j in range(-32, 32):
            c = marble[(i // 4 + j // 4) % 2]
            g.put(i, j, -1, c)
            g.put(i, j, -2, c)
    # columns along the back and the sides
    for (cx, cy) in [(x, 30) for x in range(-40, 41, 10)] + [(-42, y) for y in range(-20, 30, 10)] + [(42, y) for y in range(-20, 30, 10)]:
        for k in range(0, 34):
            rad = 1.6 if 2 < k < 31 else 2.4
            for i in range(-3, 4):
                for j in range(-3, 4):
                    if i * i + j * j <= rad * rad + 0.5:
                        flute = (math.atan2(j, i) * 4 / math.pi) % 2 < 1
                        g.put(cx + i, cy + j, k, shade(marble[0], 0.92 if flute and 2 < k < 31 else 1.0))
    g.box(-44, 44, 27, 33, 34, 36, marble[1])                    # architrave on the back columns
    g.box(-44, 44, 26, 26, 35, 35, "#b89a5a", mat=1)            # a gilded line
    # balustrade at the front edge
    for i in range(-44, 44):
        if i % 3 == 0:
            g.box(i, i, -33, -33, 0, 3, marble[2])
    g.box(-44, 43, -34, -32, 4, 4, marble[1])
    # red hangings between back columns
    for x in range(-35, 36, 10):
        g.box(x - 2, x + 2, 29, 29, 8, 30, lambda i, j, k: hex_lin("#7a1a18") if (i + k) % 9 else hex_lin("#c9a447"))
    ob = g.to_object("terrace", s)
    ob.users_collection[0].objects.unlink(ob); coll.objects.link(ob)
    # braziers with fire and light
    br = _kind("brazier", _brazier_grid, 0.1, seed)
    import lighting
    for (x, y) in [(-6, 2), (6, 2), (-9, 14), (9, 14)]:
        voxel.instance(br, "brazier_i", (x, y, 0), 0, 1.0, coll)
        lo = lighting.point_light((x, y, 1.7), power=260, radius=0.5)
        lo["flicker"] = True
    # the city below: blocks with terracotta roofs and lit windows, a temple
    cg = Grid(jitter=0.12, seed=seed + 1)
    cs = 0.6
    for _ in range(420):
        x, y = r.uniform(-120, 120), r.uniform(-150, -14)
        w, l, h = r.randint(3, 8), r.randint(3, 8), r.randint(3, 9)
        i0, j0 = int(x / cs), int(y / cs)
        z0 = int(-18 / cs) + int((-y - 14) * 0.02)
        wall = r.choice(["#c8b89a", "#b8a07a", "#d2c4a6", "#a88c6a"])
        cg.box(i0, i0 + w, j0, j0 + l, z0, z0 + h, lambda i, j, k: hex_lin("#ffb35a") if (r.random() < 0.06 and k > z0 + 1)
               else hex_lin(wall), mat=0)
        cg.box(i0, i0 + w, j0, j0 + l, z0 + h + 1, z0 + h + 1, r.choice(["#9c4a2a", "#8a3e24", "#a8552e"]))
    ob = cg.to_object("city", cs)
    ob.users_collection[0].objects.unlink(ob); coll.objects.link(ob)
    # lit windows: separate glowing voxels scattered over the city
    wg = Grid(jitter=0.3, seed=seed + 2)
    for _ in range(500):
        x, y = r.uniform(-120, 120), r.uniform(-150, -16)
        wg.put(int(x / cs), int(y / cs), int(-18 / cs) + r.randint(1, 6), "#ffae4a", mat=2)
    ob = wg.to_object("windows", cs)
    ob.users_collection[0].objects.unlink(ob); coll.objects.link(ob)
    return {"height": lambda x, y: 0.0}


def _brazier_grid(size, seed):
    r = random.Random(seed)
    g = Grid(jitter=0.1, seed=seed)
    g.box(-1, 1, -1, 1, 0, 1, "#3a3a3a", mat=1)
    g.box(0, 0, 0, 0, 2, 12, "#5a4a3a", mat=1)
    g.box(-3, 3, -3, 3, 13, 14, "#7a5a2a", mat=1)
    for _ in range(50):
        i, j = r.randint(-2, 2), r.randint(-2, 2)
        k = r.randint(15, 22 - abs(i) - abs(j))
        g.put(i, j, k, r.choice(["#ff8a1e", "#ffb53a", "#ff6a10", "#ffd36a"]), mat=2)
    return g


def map_table(p, variant):
    """A schematic relief map (not to scale): coast, Rhine, Weser and Elbe, Roman side vs Germania."""
    coll = voxel.collection("set")
    s = 0.25
    W, H = 64, 40
    g = Grid(jitter=0.07, seed=3)
    rhine = [(15, 0), (14, 8), (13, 14), (10, 20), (7, 26), (4, 31), (2, 35)]
    weser = [(31, 2), (31, 10), (29, 18), (28, 26), (27, 35)]
    elbe = [(52, 0), (50, 12), (46, 22), (42, 30), (40, 36)]
    lippe = [(14, 16), (20, 17), (26, 18)]

    def coast(x):
        return 34 + 2.0 * math.sin(x / 5.0)

    def near(path, x, y, w):
        for (a, b), (c, d) in zip(path, path[1:]):
            vx, vy = c - a, d - b
            t = max(0, min(1, ((x - a) * vx + (y - b) * vy) / (vx * vx + vy * vy)))
            if (a + t * vx - x) ** 2 + (b + t * vy - y) ** 2 < w * w:
                return True
        return False

    def rhine_x(y):
        for (a, b), (c, d) in zip(rhine, rhine[1:]):
            if b <= y <= d:
                return a + (c - a) * (y - b) / (d - b)
        return rhine[-1][0]
    nz = value_noise((W, H), 6, 5)
    for i in range(W):
        for j in range(H):
            x, y = i, j
            sea = y > coast(x)
            h = 0 if sea else 2 + int(max(0, nz[i, j]) * 3) + (2 if y < 6 else 0)
            if sea:
                col = hex_lin("#2f5f7a")
            elif x < rhine_x(y):
                col = shade(hex_lin("#b0735a"), 0.9 + 0.1 * nz[i, j])      # Roman side: terracotta
            else:
                col = shade(hex_lin("#5f8a3c"), 0.9 + 0.15 * nz[i, j])     # Germania: green, forested
            for k in range(0, h + 1):
                g.put(i, j, k, col)
            if not sea and x > rhine_x(y) + 2 and (i * 7 + j * 13) % 5 == 0 and h > 1:
                g.put(i, j, h + 1, "#3d6a2a")                               # little trees
    for path in (rhine, weser, elbe, lippe):
        for i in range(W):
            for j in range(H):
                if near(path, i, j, 0.75) and j < coast(i):
                    for k in range(0, 7):
                        g.remove(i, j, k)
                    g.put(i, j, 1, "#3a7aa6")
    # table frame
    for i in range(-2, W + 2):
        for j in range(-2, H + 2):
            if i < 0 or j < 0 or i >= W or j >= H:
                g.put(i, j, 3, "#5a3a22")
            g.put(i, j, -1, "#4a3020")
    ob = g.to_object("map", s, origin=(-W * s / 2, -H * s / 2, 0))
    ob.users_collection[0].objects.unlink(ob); coll.objects.link(ob)
    # markers: the battle and Varus's summer base (positions schematic)
    mk = Grid(jitter=0.05)
    for (mx, my, col) in [(22, 21, "#d8282a"), (29, 19, "#d8b04a")]:
        mk.box(mx * 4, mx * 4 + 2, my * 4, my * 4 + 2, 12, 30, col)
        mk.box(mx * 4 - 1, mx * 4 + 3, my * 4 - 1, my * 4 + 3, 31, 34, col)
    ob = mk.to_object("markers", s / 4, origin=(-W * s / 2, -H * s / 2, 0))
    ob.users_collection[0].objects.unlink(ob); coll.objects.link(ob)
    labels = p.get("labels", [])
    for lab in labels:
        text_label(lab["text"], ((lab["x"] - W / 2) * s, (lab["y"] - H / 2) * s, lab.get("z", 2.2)),
                   lab.get("size", 0.9), lab.get("color", "#f4ecd8"), coll)
    return {"height": lambda x, y: 0.0}


def text_label(text, loc, size, color, coll, flat=False):
    cu = bpy.data.curves.new("label", "FONT")
    cu.body = text
    cu.size = size
    cu.extrude = size * 0.08
    cu.align_x = "CENTER"
    cu.align_y = "CENTER"
    ob = bpy.data.objects.new("label_" + text[:12], cu)
    ob.location = loc
    ob.rotation_euler = (0 if flat else math.radians(70), 0, 0)
    m = bpy.data.materials.get("label_" + color) or bpy.data.materials.new("label_" + color)
    if hasattr(m, "use_nodes"):
        m.use_nodes = True
    nt = m.node_tree
    nt.nodes.clear()
    em = nt.nodes.new("ShaderNodeEmission")
    em.inputs["Color"].default_value = (*hex_lin(color), 1)
    em.inputs["Strength"].default_value = 1.6
    out = nt.nodes.new("ShaderNodeOutputMaterial")
    nt.links.new(em.outputs[0], out.inputs["Surface"])
    cu.materials.append(m)
    coll.objects.link(ob)
    return ob


BUILDERS = {"forest_road": forest_road, "roman_camp": roman_camp, "rome_terrace": rome_terrace, "map_table": map_table}


def build(env_id, variant=None):
    spec = load(env_id)
    v = variant or spec.get("default_variant", "default")
    params = dict(spec.get("params", {}))
    params.update(spec.get("variants", {}).get(v, {}).get("params", {}))
    info = BUILDERS[spec["builder"]](params, v)
    info["anchors"] = {k: tuple(a) for k, a in spec.get("anchors", {}).items()}
    hf = info["height"]
    for k, a in list(info["anchors"].items()):         # anchors given as [x, y] or [x, y, "ground"] sit on the ground
        if len(a) == 2 or (len(a) == 3 and a[2] == "ground"):
            info["anchors"][k] = (a[0], a[1], hf(a[0], a[1]))
    info["lighting"] = spec.get("variants", {}).get(v, {}).get("lighting", spec.get("lighting", "golden_fog"))
    info["effects"] = spec.get("variants", {}).get(v, {}).get("effects", [])
    info["variant"] = v
    info["params"] = params
    return info


def rain(center, frames, fps, count=2600, box=(30, 30, 14), seed=1):
    """Falling rain streaks in a box around `center` (one mesh, moved down and wrapped every frame)."""
    r = random.Random(seed)
    verts, faces = [], []
    H = box[2]
    for n in range(count):
        x, y, z = r.uniform(-box[0] / 2, box[0] / 2), r.uniform(-box[1] / 2, box[1] / 2), r.uniform(0, H)
        a = r.uniform(0, 3.14)
        dx, dy = math.cos(a) * 0.008, math.sin(a) * 0.008
        L = r.uniform(0.35, 0.6)
        for zz in (z, z + H):                    # two copies stacked: the pattern repeats every H metres
            b = len(verts)
            verts += [(x - dx, y - dy, zz), (x + dx, y + dy, zz), (x + dx + 0.06, y + dy, zz + L), (x - dx + 0.06, y - dy, zz + L)]
            faces.append((b, b + 1, b + 2, b + 3))
    me = bpy.data.meshes.new("rain")
    me.from_pydata(verts, [], faces)
    me.materials.append(voxel.materials()["rain"])
    ob = bpy.data.objects.new("rain", me)
    bpy.context.scene.collection.objects.link(ob)
    speed = 9.0
    for f in range(1, frames + 1):
        t = (f - 1) / fps
        ob.location = (center[0], center[1], center[2] - 2 - (t * speed) % H)
        ob.keyframe_insert("location", frame=f)
    return ob


if __name__ == "__main__" and "--" in sys.argv:
    a = sys.argv[sys.argv.index("--") + 1:]
    import lighting
    import camera_rig
    import render_settings
    bpy.ops.wm.read_factory_settings(use_empty=True)
    import time
    t0 = time.time()
    variant = a[a.index("--variant") + 1] if "--variant" in a else None
    info = build(a[0], variant)
    print("built in %.1f s" % (time.time() - t0))
    lighting.apply(info["lighting"])
    render_settings.apply("preview", (1280, 720), 24)
    cam = camera_rig.make_camera(30)
    anc = info["anchors"]
    tgt = Vector(anc.get("view_target", (0, 0, 1)))
    cam.location = Vector(anc.get("view_from", (12, -25, 8)))
    camera_rig.look_at(cam, tgt)
    bpy.context.scene.render.filepath = os.path.abspath(a[1])
    t0 = time.time()
    bpy.ops.render.render(write_still=True)
    print("rendered in %.1f s" % (time.time() - t0))
