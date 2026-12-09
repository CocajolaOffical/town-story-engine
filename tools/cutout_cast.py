"""Draw the cast as flat 2D comic puppets ("comic" style): ink outlines, flat colours, one cel-shade band.

    python tools/cutout_cast.py                 every character in assets/avatars_classic (skips up-to-date ones)
    python tools/cutout_cast.py ben mia --redo  only these, drawn again
    python tools/cutout_cast.py --lineup        also writes assets/cutouts/lineup.png (everyone, 4 views)

For each character, the six pieces the R6 rig already animates (Head, Torso, Left/Right Arm, Left/Right Leg) are drawn
in 5 views: front, q3 (three-quarter, the character's right side turned toward us), side (right profile, nose to the
right of the picture), q3back and back. The left-side views are the same pictures mirrored (blender/cutout_import.py
does that). Faces are separate pictures (one per emotion, the same names as assets/generated/faces), so face swaps
and talking work like with the 3D cast.

Colours come from the 3D character automatically (assets/avatars_classic/<name>: skin, shirt, sleeves, pants, shoes,
hair, hat, glasses, beard) and are saved in assets/cutouts/<name>/spec.json. Edit that file to change a character
(colours as "#rrggbb", hair "short" | "long" | "none", hat "none" | "cap" | "beanie" | "santa" | "chef" | "rain" |
"helmet" | "hat"), then run this again with the name and --redo; a hand-edited spec.json is kept ("auto": false).

Output: assets/cutouts/<name>/<view>/<Part>.png + meta.json (card sizes in studs), assets/cutouts/faces/<emotion>.png.
"""
import argparse
import glob
import json
import math
import os
import sys

import numpy as np
from PIL import Image, ImageDraw

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
AV = os.path.join(ROOT, "assets", "avatars_classic")
OUT = os.path.join(ROOT, "assets", "cutouts")
VERSION = 2                      # bump when the drawing changes, so old pictures are redrawn
PX = 128                         # pixels per stud in the saved pictures
SS = 2                           # drawn at 2x, then shrunk (smooth edges)
INK = (20, 18, 24, 255)
VIEWS = ("front", "q3", "side", "q3back", "back")
PARTS = ("Head", "Torso", "Left Arm", "Right Arm", "Left Leg", "Right Leg")
EMOTIONS = ("angry", "blank", "blushing", "cry", "dizzy", "evil", "furious", "grin", "happy", "joy", "love",
            "neutral", "pain", "sad", "scream", "shock", "sleep", "smug", "sob", "sus", "talk", "teary", "terror",
            "worried")
# card size (studs, width x height) and where the part's centre sits on the card (studs from the card centre, +y up)
CARD = {"Head": (2.5, 2.9, 0.0, 0.2), "Torso": (2.3, 2.3, 0.0, 0.0), "Arm": (1.25, 2.3, 0.0, 0.0),
        "Leg": (1.5, 2.3, 0.0, 0.0)}
FACE_CARD = (1.5, 1.0)           # face picture size in studs; centred 0.08 below the head centre


# ---- colours ---------------------------------------------------------------------------------------------------
def hx(c):
    return "#%02x%02x%02x" % tuple(int(v) for v in c[:3])


def rgb(h):
    h = h.lstrip("#")
    return tuple(int(h[i:i + 2], 16) for i in (0, 2, 4))


def shade(c, k):
    """k < 1 darker, > 1 lighter (keeps the hue)."""
    c = rgb(c) if isinstance(c, str) else c
    if k <= 1:
        return tuple(int(v * k) for v in c[:3]) + (255,)
    return tuple(int(v + (255 - v) * (k - 1)) for v in c[:3]) + (255,)


def _median(pixels):
    p = np.asarray(pixels, dtype=np.float32)
    if len(p) == 0:
        return (128, 128, 128)
    if p.shape[1] == 4:
        p = p[p[:, 3] > 128][:, :3]
        if len(p) == 0:
            return (128, 128, 128)
    q = (p // 24).astype(int)                       # most common colour bucket, then its mean (not a muddy average)
    keys, inv, counts = np.unique(q[:, 0] * 10000 + q[:, 1] * 100 + q[:, 2], return_inverse=True, return_counts=True)
    return tuple(int(v) for v in p[inv.ravel() == np.argmax(counts)].mean(axis=0))


def _face_regions(part):
    """UV boxes of a part's box faces by direction (Roblox space: -z = front, +x = right)."""
    v, uv = np.array(part["verts"]), np.array(part["uvs"])
    out = {}
    for f in part["faces"]:
        a, b, c = (v[i] for i in f)
        n = np.cross(b - a, c - a)
        k = int(np.argmax(np.abs(n)))
        name = {0: ("left", "right"), 1: ("bottom", "top"), 2: ("front", "back")}[k][int(n[k] > 0)]
        out.setdefault(name, []).extend(uv[i] for i in f)
    return {k: np.array(x) for k, x in out.items()}


def _crop(tex, box_uv, y0=0.0, y1=1.0):
    W, H = tex.size
    u0, v0 = box_uv.min(axis=0)
    u1, v1 = box_uv.max(axis=0)
    a, b = v0 + (v1 - v0) * y0, v0 + (v1 - v0) * y1
    box = (int(u0 * W) + 1, int(a * H) + 1, max(int(u0 * W) + 2, int(u1 * W) - 1), max(int(a * H) + 2, int(b * H) - 1))
    return np.asarray(tex.crop(box).convert("RGBA")).reshape(-1, 4)


def _close(a, b, tol=40):
    return sum(abs(x - y) for x, y in zip(rgb(a), rgb(b))) < tol


def auto_spec(name):
    """Read the 3D character and guess the 2D one."""
    d = os.path.join(AV, name)
    av = json.load(open(os.path.join(d, "avatar.json")))
    tex = Image.open(os.path.join(d, "body.png"))
    P = av["parts"]
    skin = hx([c * 255 for c in P["Head"].get("color", (0.96, 0.8, 0.69))])
    tor = _face_regions(P["Torso"])
    arm = _face_regions(P["Right Arm"])
    leg = _face_regions(P["Right Leg"])
    s = {"name": name, "auto": True, "skin": skin,
         "shirt": hx(_median(_crop(tex, tor["front"], 0.15, 0.7))),
         "shirt_back": hx(_median(_crop(tex, tor["back"], 0.15, 0.7))),
         "waist": hx(_median(_crop(tex, tor["front"], 0.85, 1.0))),
         "sleeve": hx(_median(_crop(tex, arm["front"], 0.05, 0.45))),
         "hand": hx(_median(_crop(tex, arm["front"], 0.85, 1.0))),
         "pants": hx(_median(_crop(tex, leg["front"], 0.1, 0.6))),
         "shoes": hx(_median(_crop(tex, leg["front"], 0.88, 1.0))),
         "hair": "none", "hair_color": "#3b2a20", "hat": "none", "hat_color": "#c0392b",
         "glasses": False, "beard": "none", "beard_color": "#e8e8e8", "build": 1.0}
    # a sleeve the colour of skin = bare arm; a hand that isn't skin = gloves
    second = _median([p for p in _crop(tex, tor["front"], 0.2, 0.75) if not _close(hx(p), s["shirt"], 60)] or
                     [(0, 0, 0, 0)])
    n_second = sum(1 for p in _crop(tex, tor["front"], 0.2, 0.75) if not _close(hx(p), s["shirt"], 60) and p[3] > 128)
    if n_second > 0.15 * len(_crop(tex, tor["front"], 0.2, 0.75)):
        s["emblem"] = hx(second)
    for a in av.get("accessories", []):
        nm = a["name"].lower()
        ys = [p[1] for p in a["verts"]]
        xs = [p[0] for p in a["verts"]]
        lo, hi, w = min(ys), max(ys), max(xs) - min(xs)
        col = (128, 128, 128)
        if a.get("texture") and os.path.exists(os.path.join(d, a["texture"])):
            at = Image.open(os.path.join(d, a["texture"])).convert("RGBA")
            W, H = at.size
            col = _median([at.getpixel((min(W - 1, int(u * W)), min(H - 1, int(v * H)))) for u, v in a["uvs"]])
        col = hx([c * t for c, t in zip(col, a.get("tint", (1, 1, 1)))])
        if any(k in nm for k in ("bag", "backpack", "wing", "sword", "tool")):
            continue                                   # carried things, not part of the head drawing
        if "glass" in nm or (hi < 0.3 and hi > 0.1 and lo > -0.9 and 1.15 < w < 1.45):
            s["glasses"] = True                        # unnamed glasses-shaped item across the eyes
        elif "beard" in nm or "mustache" in nm:
            s["beard"] = "mustache" if (hi - lo) < 0.45 else "full"
            s["beard_color"] = col
            if "hair" in nm:                           # one piece = hair and beard together
                s["hair"], s["hair_color"] = ("long" if lo < -1.0 else "short"), col
        elif any(k in nm for k in ("helmet",)):
            s["hat"], s["hat_color"] = "helmet", col
        elif "santa" in nm:
            s["hat"], s["hat_color"] = "santa", "#d62828"
        elif "chef" in nm:
            s["hat"], s["hat_color"] = "chef", "#f4f4f4"
        elif "beanie" in nm:
            s["hat"], s["hat_color"] = "beanie", col
        elif "cap" in nm and "kawaii" not in nm:
            s["hat"], s["hat_color"] = "cap", col
        elif "hat" in nm or "rain" in nm:
            s["hat"], s["hat_color"] = "hat", col
        elif hi - lo < 0.3 and hi < 0.4:
            continue                                   # tiny face item we can't name
        else:
            s["hair"] = "long" if lo < -1.0 else "short"
            s["hair_color"] = col
    return s


# ---- drawing helpers -------------------------------------------------------------------------------------------
class Canvas:
    def __init__(self, w_studs, h_studs):
        self.w, self.h = w_studs, h_studs
        self.k = PX * SS
        self.im = Image.new("RGBA", (int(w_studs * self.k), int(h_studs * self.k)), (0, 0, 0, 0))
        self.d = ImageDraw.Draw(self.im)
        self.ink = max(2, int(0.055 * self.k))

    def p(self, x, y):
        """studs from the canvas centre (+y up) -> pixels."""
        return (self.w / 2 + x) * self.k, (self.h / 2 - y) * self.k

    def box(self, x0, y0, x1, y1):
        (a, b), (c, d) = self.p(x0, y1), self.p(x1, y0)
        return [a, b, c, d]

    def rrect(self, x0, y0, x1, y1, r, fill, outline=True):
        self.d.rounded_rectangle(self.box(x0, y0, x1, y1), radius=r * self.k, fill=fill,
                                 outline=INK if outline else None, width=self.ink if outline else 0)

    def ellipse(self, x0, y0, x1, y1, fill, outline=True, width=None):
        self.d.ellipse(self.box(x0, y0, x1, y1), fill=fill, outline=INK if outline else None,
                       width=(width or self.ink) if outline else 0)

    def poly(self, pts, fill, outline=True):
        self.d.polygon([self.p(*q) for q in pts], fill=fill, outline=INK if outline else None,
                       width=self.ink if outline else 0)

    def line(self, pts, width=None, fill=INK):
        self.d.line([self.p(*q) for q in pts], fill=fill, width=int((width or 0.055) * self.k), joint="curve")

    def arc(self, x0, y0, x1, y1, a0, a1, width=0.055, fill=INK):
        self.d.arc(self.box(x0, y0, x1, y1), a0, a1, fill=fill, width=int(width * self.k))

    def cel(self, fill, side="right", amount=0.28):
        """Darken the right (or left) part of everything drawn so far: one cel-shade band."""
        a = np.asarray(self.im).copy()
        h, w = a.shape[:2]
        x0 = int(w * (1 - amount)) if side == "right" else 0
        x1 = w if side == "right" else int(w * amount)
        reg = a[:, x0:x1]
        dark = (reg[..., 3] > 0) & (reg[..., :3].sum(axis=2) > 120)       # not the ink
        reg[..., :3][dark] = (reg[..., :3][dark] * 0.82).astype(np.uint8)
        self.im = Image.fromarray(a)
        self.d = ImageDraw.Draw(self.im)

    def save(self, path):
        os.makedirs(os.path.dirname(path), exist_ok=True)
        tmp = "%s.%d.tmp.png" % (path, os.getpid())        # several renders may draw at once: never a half file
        self.im.resize((int(self.w * PX), int(self.h * PX)), Image.LANCZOS).save(tmp)
        os.replace(tmp, path)


def _write_json(obj, path):
    tmp = "%s.%d.tmp" % (path, os.getpid())
    with open(tmp, "w") as f:
        json.dump(obj, f, indent=1)
    os.replace(tmp, path)


# ---- body parts ------------------------------------------------------------------------------------------------
def draw_torso(s, view):
    c = Canvas(*CARD["Torso"][:2])
    b = s.get("build", 1.0)
    shirt = rgb(s["shirt_back"] if view in ("back", "q3back") else s["shirt"]) + (255,)
    waist = rgb(s["waist"]) + (255,)
    half = {"front": 1.0, "back": 1.0, "q3": 0.85, "q3back": 0.85, "side": 0.55}[view] * b
    top, bot = 1.0, -1.0
    c.poly([(-half, top), (half, top), (half * 0.93, bot), (-half * 0.93, bot)], shirt)
    if not _close(s["waist"], s["shirt"]):
        c.poly([(-half * 0.95, -0.72), (half * 0.95, -0.72), (half * 0.93, bot), (-half * 0.93, bot)], waist)
    if view in ("front", "q3"):
        cx = 0.12 if view == "q3" else 0.0
        c.poly([(cx - 0.32, top), (cx + 0.32, top), (cx, top - 0.38)], rgb(s["skin"]) + (255,))  # neckline
        if s.get("emblem"):
            c.rrect(cx - 0.42, 0.0, cx + 0.42, 0.5, 0.12, rgb(s["emblem"]) + (255,))
    c.cel(shirt, "right" if view != "q3back" else "left")
    return c


def draw_limb(s, view, kind):
    c = Canvas(*CARD[kind][:2])
    w = 0.42 if view != "side" else 0.40
    if kind == "Arm":
        sleeve, hand = rgb(s["sleeve"]) + (255,), rgb(s["hand"]) + (255,)
        c.rrect(-w, -1.0, w, 1.0, 0.36, sleeve)
        c.ellipse(-w * 0.95, -1.08, w * 0.95, -0.55, hand)                       # hand
        if not _close(s["sleeve"], s["skin"]):
            c.line([(-w, -0.5), (w, -0.5)], 0.05)                                   # cuff line
    else:
        pants, shoes = rgb(s["pants"]) + (255,), rgb(s["shoes"]) + (255,)
        c.rrect(-w, -0.75, w, 1.0, 0.2, pants)
        toe = 0.28 if view in ("side", "q3") else (-0.28 if view == "q3back" else 0.0)
        c.rrect(-w - (0.05 if toe >= 0 else 0.33), -1.08, w + (toe if toe > 0 else 0.05), -0.72, 0.17, shoes)
    c.cel(None)
    return c


def _hair_shape(c, s, view, front_layer):
    """Hair behind the head (front_layer False) or on top of it (True)."""
    hc = rgb(s["hair_color"]) + (255,)
    if s["hair"] == "none":
        return
    long_ = s["hair"] == "long"
    if not front_layer:
        if long_:
            if view == "side":
                c.rrect(-0.95, -1.2, 0.35, 0.95, 0.5, hc)
            elif view in ("back", "q3back"):
                c.rrect(-0.95, -1.25, 0.95, 0.95, 0.55, hc)
            else:
                c.rrect(-1.0, -1.15, 1.0, 0.8, 0.55, hc)
        return
    if view in ("back", "q3back"):
        c.ellipse(-0.86, -0.55 if not long_ else -1.2, 0.86, 0.95, hc)
    elif view == "side":
        c.poly([(-0.85, 0.15), (-0.8, 0.7), (-0.2, 0.98), (0.55, 0.8), (0.72, 0.42), (0.2, 0.52), (-0.25, 0.25),
                (-0.5, -0.45), (-0.82, -0.35)], hc)
    else:
        dx = 0.1 if view == "q3" else 0.0
        c.poly([(-0.88 + dx, 0.05), (-0.82 + dx, 0.62), (-0.35 + dx, 0.95), (0.35 + dx, 0.95), (0.82 + dx, 0.62),
                (0.88 + dx, 0.05), (0.62 + dx, 0.42), (0.1 + dx, 0.55), (-0.45 + dx, 0.45), (-0.65 + dx, 0.2)], hc)


def _hat(c, s, view):
    hc = rgb(s["hat_color"]) + (255,)
    k = s["hat"]
    if k == "none":
        return
    side = view == "side"
    if k == "cap":
        c.ellipse(-0.86, 0.35, 0.86, 1.15, hc)
        c.rrect(-0.86, 0.38, 0.86, 0.72, 0.1, hc, outline=False)
        if view in ("front", "q3"):
            c.rrect(-0.75 + (0.15 if view == "q3" else 0), 0.3, 0.75 + (0.25 if view == "q3" else 0), 0.48, 0.08, hc)
        elif side:
            c.rrect(0.3, 0.32, 1.25, 0.5, 0.08, hc)
    elif k == "beanie":
        c.ellipse(-0.9, 0.2, 0.9, 1.3, hc)
        c.rrect(-0.92, 0.22, 0.92, 0.55, 0.12, shade(hc, 0.82))
    elif k == "santa":
        tip = (-0.9, 1.0) if side else (0.65, 1.55)
        c.poly([(-0.8, 0.5), (0.8, 0.5), tip], hc)
        c.rrect(-0.95, 0.3, 0.95, 0.62, 0.15, (245, 245, 245, 255))
        c.ellipse(tip[0] - 0.18, tip[1] - 0.18, tip[0] + 0.18, tip[1] + 0.18, (245, 245, 245, 255))
    elif k == "chef":
        c.ellipse(-0.85, 0.75, 0.85, 1.5, hc)
        c.rrect(-0.72, 0.4, 0.72, 0.95, 0.08, hc)
    elif k == "helmet":                                   # see-through glass: drawn on its own layer, laid on top
        glass = Image.new("RGBA", c.im.size, (0, 0, 0, 0))
        ImageDraw.Draw(glass).ellipse(c.box(-1.1, -0.95, 1.1, 1.2), fill=(220, 236, 250, 70), outline=INK,
                                      width=c.ink)
        c.im = Image.alpha_composite(c.im, glass)
        c.d = ImageDraw.Draw(c.im)
    else:                                                                            # brimmed hat
        c.rrect(-1.15, 0.42, 1.15, 0.6, 0.08, hc)
        c.rrect(-0.72, 0.5, 0.72, 1.18, 0.25, hc)


def draw_head(s, view):
    c = Canvas(*CARD["Head"][:2])
    skin = rgb(s["skin"]) + (255,)
    oy = -CARD["Head"][3]                                                            # head centre on the card
    c2 = Canvas(*CARD["Head"][:2])                                                   # draw centred, shift later
    _hair_shape(c2, s, view, False)
    if view == "side":
        c2.ellipse(-0.82, -0.82, 0.72, 0.82, skin)
        c2.poly([(0.62, 0.15), (0.92, -0.12), (0.62, -0.25)], skin)                  # nose
        c2.ellipse(-0.35, -0.2, -0.05, 0.15, skin)                                   # ear
        c2.ellipse(0.32, 0.05, 0.45, 0.22, INK, outline=False)                       # eye
        c2.line([(0.3, 0.32), (0.55, 0.36)], 0.05)                                   # brow
        c2.line([(0.42, -0.45), (0.62, -0.42)], 0.045)                               # mouth
    else:
        hw = {"front": 0.82, "back": 0.82, "q3": 0.78, "q3back": 0.78}[view]
        if view in ("front", "q3", "q3back"):
            ex = -0.92 if view != "q3back" else 0.6
            c2.ellipse(ex - 0.08, -0.22, ex + 0.28, 0.18, skin)                      # ear(s)
            if view == "front":
                c2.ellipse(0.72, -0.22, 1.0, 0.18, skin)
        c2.ellipse(-hw, -0.85, hw, 0.85, skin)
    if s.get("beard") == "full" and view not in ("back", "q3back"):
        bc = rgb(s["beard_color"]) + (255,)
        if view == "side":
            c2.poly([(-0.2, -0.1), (0.7, -0.3), (0.55, -0.95), (0.0, -1.05), (-0.35, -0.6)], bc)
        else:
            c2.poly([(-0.78, -0.05), (-0.45, -0.3), (0.45, -0.3), (0.78, -0.05), (0.6, -0.85), (0.0, -1.15),
                     (-0.6, -0.85)], bc)
    _hair_shape(c2, s, view, True)
    _hat(c2, s, view)
    if s.get("glasses") and view in ("front", "q3"):
        gx = 0.1 if view == "q3" else 0.0
        for x in (-0.33, 0.33):
            c2.ellipse(gx + x - 0.24, -0.15, gx + x + 0.24, 0.2, None, width=int(0.045 * c2.k))
        c2.line([(gx - 0.09, 0.05), (gx + 0.09, 0.05)], 0.04)
    if view not in ("back", "q3back", "side"):
        pass                                                                         # the face is its own card
    c2.cel(None, "right" if view != "q3back" else "left", 0.2)
    c.im.paste(c2.im, (0, int(oy * c.k)), c2.im)
    return c


# ---- faces -----------------------------------------------------------------------------------------------------
FACES = {  # eyes, brows, mouth, extras
    "angry": ("open", "angry", "frown", ()), "blank": ("dots", "none", "flat", ()),
    "blushing": ("open", "up", "smile", ("blush",)), "cry": ("closed", "up", "frown", ("tears",)),
    "dizzy": ("x", "none", "wavy", ()), "evil": ("half", "angry", "evil", ()),
    "furious": ("wide", "angry", "yell", ("vein",)), "grin": ("open", "flat", "grin", ()),
    "happy": ("happy", "flat", "smile", ()), "joy": ("happy", "raised", "grin", ("blush",)),
    "love": ("heart", "raised", "smile", ("blush",)), "neutral": ("open", "flat", "small", ()),
    "pain": ("closed", "angry", "wavy", ("sweat",)), "sad": ("open", "up", "frown", ()),
    "scream": ("wide", "raised", "yell", ()), "shock": ("wide", "raised", "o", ()),
    "sleep": ("closed", "none", "small", ("zzz",)), "smug": ("half", "one", "smirk", ()),
    "sob": ("closed", "up", "sob", ("stream",)), "sus": ("side", "one", "flat", ()),
    "talk": ("open", "flat", "talk", ()), "teary": ("open", "up", "frown", ("tears",)),
    "terror": ("wide", "up", "yell", ("shadow", "sweat")), "worried": ("open", "up", "wavy", ("sweat",)),
}


def draw_face(emotion):
    eyes, brows, mouth, extra = FACES[emotion]
    c = Canvas(*FACE_CARD)
    white, black, red = (255, 255, 255, 255), INK, (190, 40, 50, 255)
    if "shadow" in extra:
        for i in range(4):
            c.line([(-0.6 + 0.33 * i, 0.48), (-0.65 + 0.33 * i, 0.18)], 0.04, (90, 110, 200, 255))
    for sx in (-1, 1):
        x = sx * 0.3
        if eyes in ("open", "wide", "side"):
            r = 0.16 if eyes == "wide" else 0.13
            c.ellipse(x - r, -r * 1.2, x + r, r * 1.2, white, width=int(0.035 * c.k))
            pr = 0.045 if eyes == "wide" else 0.07
            px = x + (0.06 if eyes == "side" else 0.0)
            c.ellipse(px - pr, -pr - 0.01, px + pr, pr - 0.01, black, outline=False)
        elif eyes == "dots":
            c.ellipse(x - 0.06, -0.06, x + 0.06, 0.06, black, outline=False)
        elif eyes == "happy":
            c.arc(x - 0.14, -0.12, x + 0.14, 0.16, 180, 360, 0.05)
        elif eyes == "closed":
            c.line([(x - 0.14, 0.0), (x + 0.14, -0.02)], 0.05)
        elif eyes == "half":
            c.ellipse(x - 0.13, -0.15, x + 0.13, 0.15, white, width=int(0.035 * c.k))
            c.ellipse(x - 0.06, -0.12, x + 0.08, 0.02, black, outline=False)
            c.d.rectangle(c.box(x - 0.15, 0.02, x + 0.15, 0.17), fill=(0, 0, 0, 0))
            c.line([(x - 0.15, 0.02), (x + 0.15, 0.02)], 0.05)
        elif eyes == "x":
            c.line([(x - 0.1, -0.1), (x + 0.1, 0.1)], 0.05)
            c.line([(x - 0.1, 0.1), (x + 0.1, -0.1)], 0.05)
        elif eyes == "heart":
            c.poly([(x, -0.14), (x - 0.15, 0.03), (x - 0.08, 0.13), (x, 0.06), (x + 0.08, 0.13), (x + 0.15, 0.03)],
                   red, outline=False)
        by = 0.28
        if brows == "flat":
            c.line([(x - 0.13, by), (x + 0.13, by)], 0.045)
        elif brows == "angry":
            c.line([(x - 0.15 * sx, by + 0.06), (x + 0.13 * sx, by - 0.06)], 0.06)
        elif brows == "up":
            c.line([(x - 0.15 * sx, by - 0.04), (x + 0.13 * sx, by + 0.07)], 0.05)
        elif brows == "raised":
            c.arc(x - 0.15, by - 0.02, x + 0.15, by + 0.16, 200, 340, 0.045)
        elif brows == "one":
            yy = by + (0.1 if sx > 0 else 0.0)
            c.line([(x - 0.13, yy), (x + 0.13, yy + (0.04 if sx > 0 else 0))], 0.045)
    my = -0.3
    if mouth == "smile":
        c.arc(-0.2, my - 0.1, 0.2, my + 0.14, 20, 160, 0.05)
    elif mouth == "small":
        c.arc(-0.1, my - 0.04, 0.1, my + 0.06, 30, 150, 0.045)
    elif mouth == "flat":
        c.line([(-0.13, my), (0.13, my)], 0.045)
    elif mouth == "frown":
        c.arc(-0.18, my - 0.12, 0.18, my + 0.1, 200, 340, 0.05)
    elif mouth == "wavy":
        c.line([(-0.18, my), (-0.09, my + 0.04), (0.0, my), (0.09, my + 0.04), (0.18, my)], 0.045)
    elif mouth == "smirk":
        c.line([(-0.12, my), (0.08, my + 0.0), (0.18, my + 0.08)], 0.045)
    elif mouth in ("grin", "evil"):
        c.d.chord(c.box(-0.26, my - 0.2, 0.26, my + 0.12), 0, 180, fill=white, outline=INK, width=int(0.045 * c.k))
        if mouth == "evil":
            for x in (-0.15, 0.0, 0.15):
                c.line([(x, my - 0.04), (x, my - 0.12)], 0.03)
    elif mouth in ("o", "talk"):
        r = (0.07, 0.09) if mouth == "o" else (0.12, 0.08)
        c.ellipse(-r[0], my - r[1], r[0], my + r[1], (70, 20, 30, 255), width=int(0.04 * c.k))
    elif mouth in ("yell", "sob"):
        c.ellipse(-0.17, my - 0.2, 0.17, my + 0.1, (70, 20, 30, 255), width=int(0.045 * c.k))
        c.ellipse(-0.1, my - 0.19, 0.1, my - 0.08, (220, 90, 100, 255), outline=False)
    blue = (90, 170, 240, 255)
    if "tears" in extra:
        for sx in (-1, 1):
            c.ellipse(sx * 0.38 - 0.05, -0.28, sx * 0.38 + 0.05, -0.12, blue, outline=False)
    if "stream" in extra:
        for sx in (-1, 1):
            c.rrect(sx * 0.3 - 0.05, -0.48, sx * 0.3 + 0.05, -0.05, 0.05, blue, outline=False)
    if "blush" in extra:
        for sx in (-1, 1):
            c.ellipse(sx * 0.48 - 0.12, -0.2, sx * 0.48 + 0.12, -0.08, (240, 120, 140, 160), outline=False)
    if "sweat" in extra:
        c.poly([(0.62, 0.35), (0.55, 0.2), (0.62, 0.14), (0.69, 0.2)], blue, outline=False)
    if "vein" in extra:
        c.line([(0.5, 0.45), (0.6, 0.38), (0.52, 0.32), (0.62, 0.26)], 0.04, red)
    if "zzz" in extra:
        c.line([(0.45, 0.45), (0.6, 0.45), (0.45, 0.3), (0.6, 0.3)], 0.035)
    return c


# ---- a whole character -----------------------------------------------------------------------------------------
def build(name, redo=False):
    d = os.path.join(OUT, name)
    sp = os.path.join(d, "spec.json")
    meta_p = os.path.join(d, "meta.json")
    spec = json.load(open(sp)) if os.path.exists(sp) else None
    if spec is None or (spec.get("auto", True) and redo):
        spec = auto_spec(name)
    if not redo and os.path.exists(meta_p) and json.load(open(meta_p)).get("version") == VERSION:
        return spec
    os.makedirs(d, exist_ok=True)
    _write_json(spec, sp)
    meta = {"version": VERSION, "px_per_stud": PX, "face": FACE_CARD, "cards": {}}
    for view in VIEWS:
        for part in PARTS:
            kind = "Arm" if "Arm" in part else "Leg" if "Leg" in part else part
            c = (draw_head(spec, view) if part == "Head" else draw_torso(spec, view) if part == "Torso"
                 else draw_limb(spec, view, kind))
            c.save(os.path.join(d, view, part + ".png"))
            meta["cards"][part] = CARD[kind]
    _write_json(meta, meta_p)
    return spec


def build_faces(redo=False):
    fd = os.path.join(OUT, "faces")
    for e in EMOTIONS:
        p = os.path.join(fd, e + ".png")
        if redo or not os.path.exists(p):
            draw_face(e).save(p)
    return fd


def ensure(names):
    """Make whatever is missing (called by the renderer before a comic-style render)."""
    build_faces()
    for n in names:
        build(n)


def lineup(names, path):
    tiles = []
    for n in names:
        d = os.path.join(OUT, n)
        for view in ("front", "q3", "side", "back"):
            im = Image.new("RGBA", (int(2.6 * PX), int(6.4 * PX)), (235, 232, 222, 255))

            def put(part, cx, cy):
                p = Image.open(os.path.join(d, view, part + ".png"))
                im.alpha_composite(p, (int(cx * PX - p.width / 2), int(cy * PX - p.height / 2)))
            side = view == "side"
            for part, x, y in (("Left Leg", -0.5, 4.95), ("Right Leg", 0.5, 4.95), ("Left Arm", -1.5, 2.95),
                               ("Torso", 0, 2.95), ("Right Arm", 1.5, 2.95), ("Head", 0, 1.25)):
                if side and "Left" in part:
                    continue
                put(part, 1.3 + (0 if side else x), y)
            if view in ("front", "q3"):
                f = Image.open(os.path.join(OUT, "faces", "happy.png"))
                if view == "q3":
                    f = f.resize((int(f.width * 0.8), f.height))
                im.alpha_composite(f, (int((1.3 + (0.22 if view == "q3" else 0)) * PX - f.width / 2),
                                       int((1.25 + 0.08) * PX - f.height / 2)))
            tiles.append(im.resize((im.width // 2, im.height // 2)))
    cols = 16
    W, H = tiles[0].size
    sheet = Image.new("RGB", (W * cols, H * math.ceil(len(tiles) / cols)), (235, 232, 222))
    for i, t in enumerate(tiles):
        sheet.paste(t, ((i % cols) * W, (i // cols) * H), t)
    sheet.save(path)
    return path


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("names", nargs="*")
    ap.add_argument("--redo", action="store_true")
    ap.add_argument("--lineup", action="store_true")
    a = ap.parse_args()
    names = a.names or sorted(os.path.basename(os.path.dirname(p)) for p in glob.glob(os.path.join(AV, "*", "avatar.json")))
    build_faces(a.redo)
    for n in names:
        build(n, a.redo)
        print("  drew", n)
    if a.lineup:
        print("  lineup ->", os.path.relpath(lineup(names, os.path.join(OUT, "lineup.png"))))


if __name__ == "__main__":
    sys.exit(main())
