"""Original maps from Natural Earth (public domain, naturalearthdata.com): land, sea, lakes, rivers.

History maps show NO modern borders on purpose (they would be wrong for 1812 or 1942). Places, arrows and front
lines come from the script, in longitude/latitude:

 "visual": {"type": "map",
            "bbox": [lon_min, lat_min, lon_max, lat_max],          the view at the start
            "zoom_to": [lon_min, lat_min, lon_max, lat_max],       optional: the view at the end (eased)
            "places": [{"name": "Stalingrad", "lonlat": [44.52, 48.71], "at": 0.2, "kind": "city" | "battle"}],
            "arrows": [{"path": [[lon, lat], ...], "side": "a" | "b", "at": 0.3, "dur": 0.4, "label": "..."}],
            "fronts": [{"path": [[lon, lat], ...], "side": "a", "at": 0.5}],
            "regions": [{"label": "SOVIET UNION", "lonlat": [40, 55]}],
            "note": "Modern coastlines and rivers; no borders shown"}
"at"/"dur": a fraction of the scene (0-1) or "wN" (when the N-th spoken word of the scene starts).

The map files download once (about 30 MB) into docu/cache/naturalearth. A tiny reader is built in (no extra package).
"""
import io
import math
import os
import struct
import urllib.request
import zipfile

import cv2
import numpy as np

from PIL import Image, ImageDraw

from common import CACHE, Stop, font, load_config, rgb

NE = os.path.join(CACHE, "naturalearth")
BASE = "https://naciscdn.org/naturalearth/{res}/physical/ne_{res}_{name}.zip"
LAYERS = ("land", "lakes", "rivers_lake_centerlines")


def _download(res, name):
    d = os.path.join(NE, res)
    shp = os.path.join(d, "ne_%s_%s.shp" % (res, name))
    if os.path.exists(shp):
        return shp
    os.makedirs(d, exist_ok=True)
    url = BASE.format(res=res, name=name)
    print("  downloading map data:", url)
    try:
        req = urllib.request.Request(url, headers={"User-Agent": load_config()["images"]["user_agent"]})
        data = urllib.request.urlopen(req, timeout=120).read()
    except Exception as e:  # noqa: BLE001
        raise Stop("could not download Natural Earth map data (%s): check the internet connection" % e)
    with zipfile.ZipFile(io.BytesIO(data)) as z:
        for n in z.namelist():
            if n.endswith((".shp", ".dbf", ".shx", ".prj")):
                with open(os.path.join(d, os.path.basename(n)), "wb") as f:
                    f.write(z.read(n))
    return shp


def read_shp(path):
    """Minimal ESRI shapefile reader: polygons and polylines -> [(bbox, [ring/line as Nx2 array, ...])]."""
    data = open(path, "rb").read()
    pos, out = 100, []
    while pos + 8 <= len(data):
        _, length = struct.unpack(">ii", data[pos:pos + 8])
        rec = data[pos + 8: pos + 8 + length * 2]
        pos += 8 + length * 2
        if len(rec) < 4:
            continue
        stype = struct.unpack("<i", rec[:4])[0]
        if stype not in (3, 5, 13, 15, 23, 25):          # polyline / polygon (plain, Z, M)
            continue
        box = struct.unpack("<4d", rec[4:36])
        nparts, npts = struct.unpack("<2i", rec[36:44])
        parts = list(struct.unpack("<%di" % nparts, rec[44:44 + 4 * nparts])) + [npts]
        pts = np.frombuffer(rec, dtype="<f8", count=npts * 2, offset=44 + 4 * nparts).reshape(-1, 2)
        out.append((box, [pts[parts[k]:parts[k + 1]] for k in range(nparts)]))
    return out


_layers = {}


def layer(res, name):
    key = (res, name)
    if key not in _layers:
        _layers[key] = read_shp(_download(res, name))
    return _layers[key]


def appear(t, at, d):
    """0..1 fade-in that starts at `at` and lasts d (things at 0 are there from the first frame)."""
    return 1.0 if at <= 0 else ease((t - at) / d)


def ease(x):
    x = min(1.0, max(0.0, x))
    return x * x * (3 - 2 * x)


class MapView:
    """Projection + drawing for one map scene (equirectangular, x scaled by cos(latitude))."""

    def __init__(self, v, size, style):
        self.v, (self.W, self.H), self.st = v, size, style
        b0 = v["bbox"]
        b1 = v.get("zoom_to") or b0
        outer = (min(b0[0], b1[0]), min(b0[1], b1[1]), max(b0[2], b1[2]), max(b0[3], b1[3]))
        self.k = math.cos(math.radians((outer[1] + outer[3]) / 2))
        span = min(b0[2] - b0[0], b1[2] - b1[0])
        self.res = "10m" if span < 25 else "50m"
        pad = 2.0
        self.clip = (outer[0] - pad * 4, outer[1] - pad * 4, outer[2] + pad * 4, outer[3] + pad * 4)
        self.geo = {n: [parts for box, parts in layer(self.res, n) if self._hit(box)] for n in LAYERS}
        self.b0, self.b1 = self._fit(b0), self._fit(b1)

    def _hit(self, box):
        c = self.clip
        return not (box[2] < c[0] or box[0] > c[2] or box[3] < c[1] or box[1] > c[3])

    def _fit(self, b):
        """Grow the box to the frame's shape (keeps the asked area fully visible)."""
        cx, cy = (b[0] + b[2]) / 2, (b[1] + b[3]) / 2
        w, h = (b[2] - b[0]) * self.k, b[3] - b[1]
        a = self.W / self.H
        if w / h < a:
            w = h * a
        else:
            h = w / a
        return cx, cy, w, h

    def view(self, p):
        e = ease(p)
        (x0, y0, w0, h0), (x1, y1, w1, h1) = self.b0, self.b1
        lw = math.exp(math.log(w0) + (math.log(w1) - math.log(w0)) * e)       # zoom evenly (log scale)
        return x0 + (x1 - x0) * e, y0 + (y1 - y0) * e, lw, lw * self.H / self.W

    def proj(self, lonlat, vw):
        cx, cy, w, h = vw
        ll = np.asarray(lonlat, dtype=np.float64).reshape(-1, 2)
        x = ((ll[:, 0] - cx) * self.k / w + 0.5) * self.W
        y = (0.5 - (ll[:, 1] - cy) / h) * self.H
        return np.stack([x, y], axis=1)

    def _build_base(self):
        """Draw land/sea/lakes/rivers once over the whole area the scene shows, sharp enough for the closest view,
        plus half-size copies (smooth when zoomed out)."""
        (x0, y0, w0, h0), (x1, y1, w1, h1) = self.b0, self.b1
        left = min(x0 - w0 / 2 / self.k, x1 - w1 / 2 / self.k)
        right = max(x0 + w0 / 2 / self.k, x1 + w1 / 2 / self.k)
        bottom = min(y0 - h0 / 2, y1 - h1 / 2)
        top = max(y0 + h0 / 2, y1 + h1 / 2)
        ppd = self.W / min(w0, w1) * 1.15                    # pixels per (scaled) degree at the closest view
        BW = int(min(9000, (right - left) * self.k * ppd))
        ppd = BW / ((right - left) * self.k)
        BH = int((top - bottom) * ppd)
        self.base_geo = (left, top, ppd)
        img = np.empty((BH, BW, 3), np.uint8)
        img[:] = bgr(self.st["sea"])

        def pts(a):
            a = np.asarray(a)
            return np.round(np.stack([(a[:, 0] - left) * self.k * ppd, (top - a[:, 1]) * ppd], 1) * 16).astype(np.int32)
        lw = max(1, int(round(1.6 * ppd * min(w0, w1) / self.W)))   # ~1.6 screen pixels at the closest view
        land = [pts(r) for parts in self.geo["land"] for r in parts if len(r) > 2]
        cv2.fillPoly(img, land, bgr(self.st["land"]), cv2.LINE_AA, shift=4)
        cv2.polylines(img, land, True, bgr(self.st["coast"]), lw, cv2.LINE_AA, shift=4)
        lakes = [pts(r) for parts in self.geo["lakes"] for r in parts if len(r) > 2]
        cv2.fillPoly(img, lakes, bgr(self.st["sea"]), cv2.LINE_AA, shift=4)
        cv2.polylines(img, lakes, True, bgr(self.st["coast"]), lw, cv2.LINE_AA, shift=4)
        rivers = [pts(r) for parts in self.geo["rivers_lake_centerlines"] for r in parts if len(r) > 1]
        cv2.polylines(img, rivers, False, bgr(self.st["river"]), max(2, int(lw * 2.2)), cv2.LINE_AA, shift=4)
        img = img[:, :, ::-1]
        self.pyr = [img]
        while self.pyr[-1].shape[1] > self.W * 1.2:
            self.pyr.append(cv2.pyrDown(self.pyr[-1]))

    def frame(self, t, when):
        """The whole map picture at scene progress t (0..1). when(x) turns an "at" value into 0..1."""
        if not hasattr(self, "pyr"):
            self._build_base()
        vw = self.view(t)
        cx, cy, w, h = vw
        left, top, ppd = self.base_geo
        scale = self.W / (w * ppd)                           # screen pixels per base pixel
        lvl = 0
        while lvl + 1 < len(self.pyr) and scale * (2 ** (lvl + 1)) <= 1.0:
            lvl += 1
        src = self.pyr[lvl]
        sc = scale * 2 ** lvl
        bx = ((cx - w / 2 / self.k) - left) * self.k * ppd / 2 ** lvl
        by = (top - (cy + h / 2)) * ppd / 2 ** lvl
        M = np.float32([[sc, 0, -bx * sc], [0, sc, -by * sc]])
        img = cv2.warpAffine(src, M, (self.W, self.H), flags=cv2.INTER_LINEAR, borderMode=cv2.BORDER_REPLICATE)
        img = np.ascontiguousarray(img[:, :, ::-1])         # BGR for cv2 drawing
        u = self.W / 1920.0 if self.W > self.H else self.W / 1080.0 * 1.3
        P = lambda a: np.round(np.asarray(a) * 16).astype(np.int32)  # noqa: E731

        for f in self.v.get("fronts", []):
            a = appear(t, when(f.get("at", 0)), 0.08)
            if a > 0:
                dashed(img, smooth(self.proj(f["path"], vw)), bgr(self.st["side_" + f.get("side", "a")]),
                       max(2, int(7 * u)), 26 * u, a)
        for ar in self.v.get("arrows", []):
            t0, d = when(ar.get("at", 0)), ar.get("dur", 0.35)
            k = ease((t - t0) / max(d, 1e-3))
            if k > 0:
                arrow(img, smooth(self.proj(ar["path"], vw)), k, bgr(self.st["side_" + ar.get("side", "a")]), u)
        for pl in self.v.get("places", []):
            a = appear(t, when(pl.get("at", 0)), 0.06)
            x, y = self.proj(pl["lonlat"], vw)[0]
            if a <= 0 or not (0 <= x <= self.W and 0 <= y <= self.H):
                continue
            battle = pl.get("kind") == "battle"
            r = (16 if battle else 11) * u * (0.6 + 0.4 * a)
            R = int(r * 5.5 + 8)
            bx0, by0 = max(0, int(x) - R), max(0, int(y) - R)
            bx1, by1 = min(self.W, int(x) + R), min(self.H, int(y) + R)
            roi = img[by0:by1, bx0:bx1]
            c = tuple(P((x - bx0, y - by0)))
            if battle:
                for k in range(3):
                    rr = r * (1.6 + 1.1 * k) * min(1, a * 1.3)
                    lay = roi.copy()
                    cv2.circle(lay, c, int(rr * 16), bgr(self.st["accent2"]), max(1, int(3 * u)), cv2.LINE_AA, shift=4)
                    cv2.addWeighted(lay, 0.6 * a / (k + 1), roi, 1 - 0.6 * a / (k + 1), 0, roi)
            fill, ring = (self.st["accent2"], self.st["ink"]) if battle else (self.st["ink"], self.st["bg"])
            lay = roi.copy()
            cv2.circle(lay, c, int((r + 3 * u) * 16), bgr(ring), -1, cv2.LINE_AA, shift=4)
            cv2.circle(lay, c, int(r * 16), bgr(fill), -1, cv2.LINE_AA, shift=4)
            cv2.addWeighted(lay, a, roi, 1 - a, 0, roi)

        pil = Image.fromarray(img[:, :, ::-1]).convert("RGBA")
        txt = Image.new("RGBA", pil.size, (0, 0, 0, 0))
        dr = ImageDraw.Draw(txt)
        lf = self.st["label_font"]
        for rg in self.v.get("regions", []):
            a = appear(t, when(rg.get("at", 0)), 0.08)
            if a > 0:
                x, y = self.proj(rg["lonlat"], vw)[0]
                dr.text((x, y), " ".join(rg["label"].upper()), font=font(lf, 30 * u),
                        fill=rgb(self.st["muted"], int(170 * a)), anchor="mm")
        for ar in self.v.get("arrows", []):
            if ar.get("label") and t > when(ar.get("at", 0)) + 0.05:
                line = smooth(self.proj(ar["path"], vw))
                x, y = line[len(line) // 2]
                pill(dr, (x, y - 44 * u), ar["label"], font(lf, 30 * u), self.st,
                     rgb(self.st["side_" + ar.get("side", "a")]), u)
        for pl in self.v.get("places", []):
            a = appear(t, when(pl.get("at", 0)), 0.06)
            x, y = self.proj(pl["lonlat"], vw)[0]
            if a <= 0 or not (0 <= x <= self.W and 0 <= y <= self.H):
                continue
            r = (16 if pl.get("kind") == "battle" else 11) * u
            side = pl.get("label_side", "right")
            off = {"right": (r + 14 * u, 0, "lm"), "left": (-r - 14 * u, 0, "rm"),
                   "above": (0, -r - 12 * u, "md"), "below": (0, r + 12 * u, "ma")}[side]
            label(dr, (x + off[0], y + off[1]), pl["name"], font(lf, 40 * u), self.st, None, off[2], a, u)
        if self.v.get("note"):
            dr.text((self.W - 28 * u, self.H - 24 * u), self.v["note"], font=font(self.st["body_font"], 22 * u),
                    fill=rgb(self.st["muted"], 200), anchor="rd")
        pil.alpha_composite(txt)
        return np.asarray(pil.convert("RGB"))


def bgr(h):
    return rgb(h)[2::-1]


def smooth(p, n=12):
    """Catmull-Rom through the points -> a dense, rounded line."""
    p = np.asarray(p, dtype=np.float64)
    if len(p) < 3:
        return np.linspace(p[0], p[-1], n * 2) if len(p) == 2 else p
    q = np.vstack([p[0] * 2 - p[1], p, p[-1] * 2 - p[-2]])
    out = []
    for i in range(1, len(q) - 2):
        a, b, c, d = q[i - 1], q[i], q[i + 1], q[i + 2]
        for s in np.linspace(0, 1, n, endpoint=False):
            out.append(0.5 * (2 * b + (-a + c) * s + (2 * a - 5 * b + 4 * c - d) * s * s + (-a + 3 * b - 3 * c + d) * s ** 3))
    out.append(p[-1])
    return np.array(out)


def cut(line, k):
    """The first fraction k of a line (by length)."""
    seg = np.linalg.norm(np.diff(line, axis=0), axis=1)
    cum = np.concatenate([[0], np.cumsum(seg)])
    L = cum[-1] * k
    i = max(1, int(np.searchsorted(cum, L)))
    if i >= len(line):
        return line
    f = (L - cum[i - 1]) / max(seg[i - 1], 1e-9)
    return np.vstack([line[:i], line[i - 1] + (line[i] - line[i - 1]) * f])


def arrow(img, line, k, col, u):
    part = cut(line, k)
    if len(part) < 2:
        return
    w = max(3, int(15 * u))
    dark = tuple(int(c * 0.35) for c in col)
    head = 3.2 * w
    # stop the body short of the tip so the head covers it
    seg = np.linalg.norm(np.diff(part, axis=0), axis=1).sum()
    body = cut(part, max(0.0, 1 - head * 0.8 / max(seg, 1e-6)))
    P = lambda a: np.round(a * 16).astype(np.int32)  # noqa: E731
    cv2.polylines(img, [P(body)], False, dark, w + max(2, int(6 * u)), cv2.LINE_AA, shift=4)
    cv2.polylines(img, [P(body)], False, col, w, cv2.LINE_AA, shift=4)
    tip = part[-1]
    back = part[max(0, len(part) - 4)]
    d = tip - back
    d = d / max(np.linalg.norm(d), 1e-9)
    n = np.array([-d[1], d[0]])
    tri = np.array([tip + d * head * 0.15, tip - d * head + n * head * 0.62, tip - d * head - n * head * 0.62])
    cv2.fillPoly(img, [P(tri)], dark, cv2.LINE_AA, shift=4)
    tri2 = np.array([tip, tip - d * head * 0.88 + n * head * 0.5, tip - d * head * 0.88 - n * head * 0.5])
    cv2.fillPoly(img, [P(tri2)], col, cv2.LINE_AA, shift=4)


def dashed(img, line, col, w, dash, a):
    seg = np.linalg.norm(np.diff(line, axis=0), axis=1)
    cum = np.concatenate([[0], np.cumsum(seg)])
    total = cum[-1] * a
    s = 0.0
    while s < total:
        e = min(s + dash, total)
        i0, i1 = np.searchsorted(cum, s), np.searchsorted(cum, e)
        piece = np.vstack([np.interp(s, cum, line[:, 0]), np.interp(s, cum, line[:, 1])]).T
        mid = line[i0:i1]
        end = np.vstack([np.interp(e, cum, line[:, 0]), np.interp(e, cum, line[:, 1])]).T
        pl = np.vstack([piece, mid, end])
        cv2.polylines(img, [np.round(pl * 16).astype(np.int32)], False, col, w, cv2.LINE_AA, shift=4)
        s += dash * 1.7


def pill(dr, xy, text, f, st, col, u):
    x, y = xy
    l, t, r, b = dr.textbbox((x, y), text, font=f, anchor="mm")
    p = 12 * u
    dr.rounded_rectangle((l - p, t - p * 0.7, r + p, b + p * 0.7), radius=p, fill=col[:3] + (235,))
    dr.text((x, y), text, font=f, fill=rgb(st["ink"]), anchor="mm")


def label(dr, xy, text, f, st, col=None, anchor="mm", a=1.0, u=1.0):
    x, y = xy
    o = max(1.0, 2 * u)
    for dx, dy in ((-o, -o), (o, -o), (-o, o), (o, o), (0, o * 1.4), (o * 1.4, 0), (-o * 1.4, 0), (0, -o * 1.4)):
        dr.text((x + dx, y + dy), text, font=f, fill=rgb(st["bg"], int(220 * a)), anchor=anchor)
    dr.text((x, y), text, font=f, fill=(col[:3] + (int(255 * a),)) if col else rgb(st["ink"], int(255 * a)),
            anchor=anchor)
