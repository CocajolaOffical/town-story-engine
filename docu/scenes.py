"""Scene pictures: one renderer per visual type, plus on-screen text and the archival look.

Visual fields (besides those in charts.py and maps.py):
 photo     {"type": "photo", "asset": ..., "move": "push" | "pull" | "left" | "right" | "up" | "down" | "still",
            "focus": [0.5, 0.4], "fit": "cover" | "contain", "caption": "shown small: what the picture is"}
 footage   {"type": "footage", "asset": ..., "start": 3.0}       seconds into the clip; loops if short
 document  {"type": "document", "asset": ..., "highlight": [x0, y0, x1, y1], "at": 0.3}   fractions of the scan
 quote     {"type": "quote", "claim": "c5", "by": "Name, role", "background": optional asset}
           the words come from the claim's "quote" (checked against its source), never typed here
 title     {"type": "title", "title": "...", "subtitle": "...", "background": optional asset}
 text      {"type": "text", "items": ["first point", "second point"]}   appear one by one
On-screen text for any scene: "text": {"lines": ["Stalingrad", "August 1942"], "style": "lower_third" | "big" | "title"}
"at" values: a fraction of the scene (0.3) or "wN" (when the N-th spoken word starts, counting from 0).
"""
import cv2
import numpy as np
from PIL import Image, ImageDraw, ImageFilter

import charts
from common import Stop, font, rgb
from draw import ease, ease_out, fit_font, unit, wrap


# ---------------------------------------------------------------- look

def grade(img, g):
    """Archival look on an RGB float image (0-1): desaturate, sepia, contrast."""
    if not g:
        return img
    if g.get("desat"):
        lum = img @ np.array([0.299, 0.587, 0.114], np.float32)
        img = img + (lum[..., None] - img) * g["desat"]
    if g.get("sepia"):
        lum = img @ np.array([0.299, 0.587, 0.114], np.float32)
        sep = np.stack([lum * 1.07 + 0.03, lum * 0.95 + 0.01, lum * 0.78], -1)
        img = img + (sep - img) * g["sepia"]
    if g.get("contrast", 1) != 1:
        img = (img - 0.5) * g["contrast"] + 0.5
    return np.clip(img, 0, 1)


class Finish:
    """Vignette + film grain for the whole frame (from the style), with fast 8-bit maths."""

    def __init__(self, size, g):
        W, H = size
        self.v = None
        if g.get("vignette"):
            yy, xx = np.mgrid[0:H, 0:W].astype(np.float32)
            d = np.sqrt(((xx - W / 2) / (W / 2)) ** 2 + ((yy - H / 2) / (H / 2)) ** 2) / np.sqrt(2)
            v = np.clip(1 - g["vignette"] * np.clip(d - 0.35, 0, 1) ** 1.5 * 1.8, 0, 1)
            self.v = cv2.merge([(v * 255).astype(np.uint8)] * 3)
        self.grain = []
        if g.get("grain"):
            rng = np.random.default_rng(7)
            for _ in range(6):
                n = cv2.resize(rng.normal(0, g["grain"] * 255 * unit(size) ** 0.5, (H // 2, W // 2)).astype(np.float32),
                               (W, H), interpolation=cv2.INTER_LINEAR)
                pos = cv2.merge([np.clip(n, 0, 255).astype(np.uint8)] * 3)
                neg = cv2.merge([np.clip(-n, 0, 255).astype(np.uint8)] * 3)
                self.grain.append((pos, neg))
        self.i = 0

    def __call__(self, frame):
        if self.v is not None:
            frame = cv2.multiply(frame, self.v, scale=1 / 255.0)
        if self.grain:
            pos, neg = self.grain[self.i % len(self.grain)]
            frame = cv2.subtract(cv2.add(frame, pos), neg)
            self.i += 1
        return frame


def load_picture(path, g, max_side=4200):
    im = Image.open(path)
    im = im.convert("RGB")
    if max(im.size) > max_side:
        im.thumbnail((max_side, max_side), Image.LANCZOS)
    a = np.asarray(im).astype(np.float32) / 255.0
    return (grade(a, g) * 255).astype(np.uint8)


def blurred_cover(img, size):
    """The picture blown up and blurred to fill the frame (behind a 'contain' picture)."""
    W, H = size
    h, w = img.shape[:2]
    s = max(W / w, H / h)
    small = cv2.resize(img, (max(1, int(w * s / 8)), max(1, int(h * s / 8))), interpolation=cv2.INTER_AREA)
    small = cv2.GaussianBlur(small, (0, 0), 6)
    big = cv2.resize(small, (int(w * s) + 2, int(h * s) + 2), interpolation=cv2.INTER_LINEAR)
    y0, x0 = (big.shape[0] - H) // 2, (big.shape[1] - W) // 2
    return (big[y0:y0 + H, x0:x0 + W].astype(np.float32) * 0.45).astype(np.uint8)


def kenburns(img, size, p, move="push", focus=(0.5, 0.5), fit="cover", amount=0.12, bg=None):
    """Slow camera move over a still picture. p: 0..1 through the scene."""
    W, H = size
    h, w = img.shape[:2]
    cover = max(W / w, H / h)
    contain = min(W / w, H / h)
    e = ease(p) * 0.6 + p * 0.4                      # gentle start, steady middle
    if fit == "contain":
        s0 = contain
    else:
        s0 = cover
    z = {"push": (1.0, 1.0 + amount), "pull": (1.0 + amount, 1.0)}.get(move, (1.0 + amount * 0.6, 1.0 + amount * 0.6))
    if move == "still":
        z = (1.0, 1.0)
    s = s0 * (z[0] + (z[1] - z[0]) * e)
    fx, fy = focus
    vw, vh = W / s, H / s                            # visible part of the picture, in picture pixels
    cx, cy = fx * w, fy * h
    span_x, span_y = max(0.0, w - vw), max(0.0, h - vh)
    if move in ("left", "right"):
        k = e if move == "right" else 1 - e
        cx = vw / 2 + span_x * (0.15 + 0.7 * k) if span_x > 0 else w / 2
    if move in ("up", "down"):
        k = e if move == "down" else 1 - e
        cy = vh / 2 + span_y * (0.15 + 0.7 * k) if span_y > 0 else h / 2
    if fit != "contain":
        cx = min(max(cx, vw / 2), w - vw / 2) if span_x > 0 else w / 2
        cy = min(max(cy, vh / 2), h - vh / 2) if span_y > 0 else h / 2
    else:
        cx, cy = w / 2 + (cx - w / 2) * 0.2, h / 2 + (cy - h / 2) * 0.2
    M = np.float32([[s, 0, W / 2 - cx * s], [0, s, H / 2 - cy * s]])
    interp = cv2.INTER_AREA if s < 0.7 else cv2.INTER_LINEAR
    if fit == "contain":
        base = bg if bg is not None else np.zeros((H, W, 3), np.uint8)
        out = cv2.warpAffine(img, M, (W, H), flags=interp, borderMode=cv2.BORDER_CONSTANT, borderValue=0)
        mask = cv2.warpAffine(np.full((h, w), 255, np.uint8), M, (W, H), flags=cv2.INTER_LINEAR)
        m = (mask.astype(np.float32) / 255)[..., None]
        return (out * m + base * (1 - m)).astype(np.uint8)
    return cv2.warpAffine(img, M, (W, H), flags=interp, borderMode=cv2.BORDER_REPLICATE)


# ---------------------------------------------------------------- scene renderers

class Scene:
    """Draws one scene. frame(t): t = seconds since the scene's start (may be a little outside 0..dur in transitions)."""

    def __init__(self, sc, dur, size, st, script, assets, words, lead):
        self.sc, self.dur, self.size, self.st, self.s = sc, max(dur, 0.1), size, st, script
        self.v = sc.get("visual") or {}
        self.assets, self.words, self.lead = assets, words, lead
        self.u = unit(size)
        self.cache = {}
        self.ctx = charts.Ctx(script.get("calcs"), script.get("language", "en"), self.when)
        self.kind = self.v.get("type")
        self.settle = self._settle_time()

    def when(self, x):
        """An "at" value -> fraction of the scene."""
        if isinstance(x, str) and x.startswith("w"):
            i = int(x[1:])
            if not self.words:
                return 0.0
            w = self.words[min(i, len(self.words) - 1)]
            return min(1.0, (self.lead + w["start"]) / self.dur)
        return float(x or 0)

    def _settle_time(self):
        """Fraction after which the picture no longer changes (then it's drawn once and reused)."""
        v = self.v
        k = self.kind
        if k == "chart":
            if v.get("kind") == "bars":
                return self.when(v.get("at", 0.05)) + 0.12 * len(v.get("items", [])) + 0.4
            return self.when(v.get("at", 0.05)) + v.get("dur", 0.8) + 0.01
        if k == "stat":
            return self.when(v.get("at", 0)) + v.get("count_dur", 0.55) + 0.01
        if k == "timeline":
            ev = v.get("events", [])
            ats = [self.when(e["at"]) if "at" in e else 0.05 + 0.8 * i / max(len(ev), 1) for i, e in enumerate(ev)]
            return max(ats or [0]) + 0.13
        if k == "text":
            n = len(v.get("items", []))
            return self.when(v.get("at", 0.05)) + 0.8 * (n - 1) / max(n, 1) + 0.1 if n else 0
        if k == "title":
            return 0.12
        return None                                            # photos, maps, footage: always moving

    def asset(self, key=None):
        rec = self.assets.get(key or self.sc["id"])
        if not rec:
            raise Stop("%s: no downloaded picture (run: python docu/run.py assets <project>)" % self.sc["id"])
        return rec["path"]

    def picture(self, key=None):
        k = ("pic", key)
        if k not in self.cache:
            img = load_picture(self.asset(key), self.st.get("photo_grade"))
            h, w = img.shape[:2]
            W, H = self.size
            need = max(W / w, H / h) * (1.0 + self.v.get("amount", 0.12)) * (2.2 if self.kind == "document" else 1.05)
            if need < 1:                                   # bigger than it will ever be shown: shrink once
                img = cv2.resize(img, (int(w * need), int(h * need)), interpolation=cv2.INTER_AREA)
            self.cache[k] = img
        return self.cache[k]

    def frame(self, t):
        p = min(1.0, max(0.0, t / self.dur))
        if self.settle is not None and p >= self.settle:
            if "settled" not in self.cache:
                self.cache["settled"] = self.draw(min(1.0, self.settle + 0.001))
            img = self.cache["settled"]
            return self.drift(img, p)
        if self.settle is not None:                        # drawn pictures: a new drawing every 2nd frame
            q = round(p * self.dur * 15) / (self.dur * 15)
            if self.cache.get("q", (None,))[0] != q:
                self.cache["q"] = (q, self.draw(min(1.0, q)))
            return self.drift(self.cache["q"][1], p)
        return self.draw(p)

    def drift(self, img, p):
        """A slow push on drawn (non-photo) pictures so nothing is ever frozen."""
        if self.v.get("move") == "still":
            return img
        s = 1.0 + 0.035 * p
        W, H = self.size
        M = np.float32([[s, 0, W / 2 * (1 - s)], [0, s, H / 2 * (1 - s)]])
        return cv2.warpAffine(img, M, (W, H), flags=cv2.INTER_LINEAR, borderMode=cv2.BORDER_REPLICATE)

    def draw(self, p):
        k = self.kind
        v = self.v
        if k == "photo":
            img = self.picture()
            fit = v.get("fit") or self._auto_fit(img)
            bg = None
            if fit == "contain":
                if "bg" not in self.cache:
                    self.cache["bg"] = blurred_cover(img, self.size)
                bg = self.cache["bg"]
            out = kenburns(img, self.size, p, v.get("move", "push"), tuple(v.get("focus", (0.5, 0.45))), fit,
                           v.get("amount", 0.12), bg)
            return self._caption(out)
        if k == "footage":
            return self._footage(p)
        if k == "document":
            return self._document(p)
        if k == "map":
            if "map" not in self.cache:
                import maps
                self.cache["map"] = maps.MapView(v, self.size, self.st)
            return self.cache["map"].frame(p, self.when)
        if k == "chart":
            return charts.chart(v, self.size, self.st, p, self.ctx)
        if k == "stat":
            return charts.stat(v, self.size, self.st, p, self.ctx)
        if k == "timeline":
            return charts.timeline(v, self.size, self.st, p, self.ctx)
        if k == "quote":
            return self._quote(p)
        if k == "title":
            return self._title(p)
        if k == "text":
            return self._text(p)
        raise Stop("%s: unknown visual type %r" % (self.sc["id"], k))

    def _auto_fit(self, img):
        W, H = self.size
        h, w = img.shape[:2]
        crop = (W / H) / (w / h)
        return "cover" if 0.62 < crop < 1.6 else "contain"

    def _background(self, p):
        if self.v.get("background"):
            img = self.picture(self.sc["id"] + ":bg")
            out = kenburns(img, self.size, p, "push", (0.5, 0.45), "cover", 0.08)
            return (out.astype(np.float32) * 0.38).astype(np.uint8)
        from draw import canvas, finish
        if "plain" not in self.cache:
            self.cache["plain"] = finish(canvas(self.size, self.st), self.size)
        return self.cache["plain"]

    def _caption(self, img):
        cap = self.v.get("caption")
        if not cap:
            return img
        if "cap" not in self.cache:
            W, H = self.size
            lay = Image.new("RGBA", self.size, (0, 0, 0, 0))
            f = font(self.st["body_font"], 24 * self.u)
            d = ImageDraw.Draw(lay)
            tall = H > W
            x, y = (W - 30 * self.u, H - (300 if tall else 26) * self.u)
            l, t, r, b = d.textbbox((x, y), cap, font=f, anchor="rd")
            d.rounded_rectangle((l - 10 * self.u, t - 6 * self.u, r + 10 * self.u, b + 6 * self.u), radius=6 * self.u,
                                fill=(0, 0, 0, 140))
            d.text((x, y), cap, font=f, fill=(235, 230, 220, 230), anchor="rd")
            self.cache["cap"] = Layer(lay)
        return over(img, self.cache["cap"])

    def _footage(self, p):
        if "vc" not in self.cache:
            self.cache["vc"] = cv2.VideoCapture(self.asset())
            vc = self.cache["vc"]
            self.cache["fps"] = vc.get(cv2.CAP_PROP_FPS) or 25
            self.cache["n"] = int(vc.get(cv2.CAP_PROP_FRAME_COUNT)) or 1
            self.cache["last"] = (-1, None)
        vc, fps, n = self.cache["vc"], self.cache["fps"], self.cache["n"]
        want = int((self.v.get("start", 0) + p * self.dur) * fps) % n
        idx, fr = self.cache["last"]
        if want != idx:
            if want != idx + 1:
                vc.set(cv2.CAP_PROP_POS_FRAMES, want)
            ok, f = vc.read()
            if ok:
                f = cv2.cvtColor(f, cv2.COLOR_BGR2RGB).astype(np.float32) / 255
                fr = (grade(f, self.st.get("photo_grade")) * 255).astype(np.uint8)
            self.cache["last"] = (want, fr)
        if fr is None:
            raise Stop("%s: could not read the footage file" % self.sc["id"])
        return kenburns(fr, self.size, p, "still", (0.5, 0.5), self.v.get("fit", "cover"), 0)

    def _document(self, p):
        img = self.picture()
        W, H = self.size
        hl = self.v.get("highlight")
        t0 = self.when(self.v.get("at", 0.3))
        base = self._background(0)
        h, w = img.shape[:2]
        s = min(W * 0.86 / w, H * 0.86 / h)
        k = ease((p - t0) / 0.25) if hl else 0.0
        if hl:
            fx, fy = (hl[0] + hl[2]) / 2, (hl[1] + hl[3]) / 2
            zoom = min(2.2, 0.8 / max(hl[2] - hl[0], (hl[3] - hl[1]) * (W / H) * (h / w) * (w / h)))
            zoom = max(1.0, zoom)
        else:
            fx, fy, zoom = 0.5, 0.5, 1.0
        z = 1 + (zoom - 1) * k + 0.04 * p
        ss = s * z
        cx = w / 2 + (fx * w - w / 2) * k
        cy = h / 2 + (fy * h - h / 2) * k
        M = np.float32([[ss, 0, W / 2 - cx * ss], [0, ss, H / 2 - cy * ss]])
        out = cv2.warpAffine(img, M, (W, H), flags=cv2.INTER_AREA if ss < 0.7 else cv2.INTER_LINEAR,
                             borderMode=cv2.BORDER_CONSTANT)
        mask = cv2.warpAffine(np.full((h, w), 255, np.uint8), M, (W, H))
        m = (mask.astype(np.float32) / 255)[..., None]
        sh = cv2.GaussianBlur(mask, (0, 0), 18).astype(np.float32)[..., None] / 255 * 0.6
        frame = base.astype(np.float32) * (1 - sh) * (1 - m) + out * m
        if hl and k > 0:
            x0, y0 = M @ np.array([hl[0] * w, hl[1] * h, 1])
            x1, y1 = M @ np.array([hl[2] * w, hl[3] * h, 1])
            frame = frame.astype(np.uint8)
            lay = frame.copy()
            cv2.rectangle(lay, (int(x0), int(y0)), (int(x1), int(y1)), rgb(self.st["accent"])[:3], int(5 * self.u),
                          cv2.LINE_AA)
            frame = cv2.addWeighted(lay, k, frame, 1 - k, 0)
        return frame.astype(np.uint8)

    def _quote(self, p):
        claims = self.s.get("claims", {})
        cid = self.v.get("claim") or next((c for c in self.sc.get("claims", []) if claims.get(c, {}).get("quote")), None)
        q = claims.get(cid, {}).get("quote")
        if not q:
            raise Stop("%s: a quote scene needs a claim with an exact quote" % self.sc["id"])
        if "quote_layer" not in self.cache:
            W, H = self.size
            u = self.u
            lay = Image.new("RGBA", self.size, (0, 0, 0, 0))
            d = ImageDraw.Draw(lay)
            tall = H > W
            maxw = W - (140 if tall else 420) * u
            size = 74 if len(q) < 120 else 60 if len(q) < 220 else 48
            f = font(self.st["title_font"], size * u)
            lines = wrap("“%s”" % q, f, maxw, d)
            lh = f.size * 1.3
            y = H / 2 - len(lines) * lh / 2 - 30 * u
            for i, line in enumerate(lines):
                d.text((W / 2, y + i * lh), line, font=f, fill=rgb(self.st["ink"]), anchor="ma")
            if self.v.get("by"):
                fb = font(self.st["label_font"], 36 * u)
                d.text((W / 2, y + len(lines) * lh + 40 * u), "— " + self.v["by"], font=fb,
                       fill=rgb(self.st["accent"]), anchor="ma")
            self.cache["quote_layer"] = Layer(lay)
        a = ease(p / 0.08)
        return over(self._background(p), self.cache["quote_layer"], a)

    def _title(self, p):
        W, H = self.size
        u = self.u
        if "title_layer" not in self.cache:
            lay = Image.new("RGBA", self.size, (0, 0, 0, 0))
            d = ImageDraw.Draw(lay)
            t = self.v.get("title", "")
            f = fit_font(self.st["title_font"], wrap(t, font(self.st["title_font"], 120 * u), W * 0.82, d) or [t],
                         W * 0.84, 120 * u)
            lines = wrap(t, f, W * 0.84, d)
            lh = f.size * 1.12
            y = H / 2 - len(lines) * lh / 2 - (30 * u if self.v.get("subtitle") else 0)
            for i, line in enumerate(lines):
                d.text((W / 2, y + i * lh), line, font=f, fill=rgb(self.st["ink"]), anchor="ma")
            if self.v.get("subtitle"):
                fs = font(self.st["label_font"], 44 * u)
                yy = y + len(lines) * lh + 30 * u
                d.line((W / 2 - 60 * u, yy - 8 * u, W / 2 + 60 * u, yy - 8 * u), fill=rgb(self.st["accent"]),
                       width=int(4 * u))
                d.text((W / 2, yy + 14 * u), self.v["subtitle"], font=fs, fill=rgb(self.st["muted"]), anchor="ma")
            self.cache["title_layer"] = Layer(lay)
        return over(self._background(p), self.cache["title_layer"], ease(p / 0.1))

    def _text(self, p):
        W, H = self.size
        u = self.u
        items = self.v.get("items", [])
        t0 = self.when(self.v.get("at", 0.05))
        n = len(items)
        base = self._background(p)
        lay = Image.new("RGBA", self.size, (0, 0, 0, 0))
        d = ImageDraw.Draw(lay)
        tall = H > W
        f = font(self.st["body_font"], (54 if tall else 50) * u)
        x0 = (90 if tall else 260) * u
        maxw = W - x0 - (80 if tall else 260) * u
        blocks = [wrap(it, f, maxw - 50 * u, d) for it in items]
        lh = f.size * 1.3
        total = sum(len(b) * lh + 34 * u for b in blocks)
        y = H / 2 - total / 2
        for i, b in enumerate(blocks):
            at = t0 + 0.8 * i / max(n, 1)
            a = ease_out((p - at) / 0.06)
            if a <= 0:
                y += len(b) * lh + 34 * u
                continue
            dx = (1 - a) * 40 * u
            d.ellipse((x0 + dx, y + lh * 0.32, x0 + dx + 16 * u, y + lh * 0.32 + 16 * u), fill=rgb(self.st["accent"], int(255 * a)))
            for j, line in enumerate(b):
                d.text((x0 + 50 * u + dx, y + j * lh), line, font=f, fill=rgb(self.st["ink"], int(255 * a)))
            y += len(b) * lh + 34 * u
        return over(base, np.asarray(lay))


class Layer:
    """An RGBA overlay cut down to the box it covers (so blending touches only those pixels)."""

    def __init__(self, rgba):
        rgba = np.asarray(rgba)
        al = rgba[..., 3]
        ys, xs = np.nonzero(al.any(axis=1))[0], np.nonzero(al.any(axis=0))[0]
        if not len(ys):
            self.box = None
            return
        self.box = (ys[0], ys[-1] + 1, xs[0], xs[-1] + 1)
        sub = rgba[self.box[0]:self.box[1], self.box[2]:self.box[3]]
        self.alpha = sub[..., 3:4].astype(np.float32) / 255
        self.rgb = sub[..., :3].astype(np.float32) * self.alpha


def over(img, layer, a=1.0):
    """Paint an RGBA layer (array or Layer) over an RGB picture."""
    if a <= 0:
        return img
    if not isinstance(layer, Layer):
        layer = Layer(layer)
    if layer.box is None:
        return img
    y0, y1, x0, x1 = layer.box
    out = img.copy() if not img.flags.writeable or img.base is not None else img.copy()
    roi = out[y0:y1, x0:x1].astype(np.float32)
    al = layer.alpha if a >= 1 else layer.alpha * a
    roi = roi * (1 - al) + (layer.rgb if a >= 1 else layer.rgb * a)
    out[y0:y1, x0:x1] = roi.astype(np.uint8)
    return out


# ---------------------------------------------------------------- text on top

class TextOverlay:
    """The scene's "text": lower third, big centre words, or a title card line. Drawn once, faded in/out."""

    def __init__(self, sc, size, st):
        self.t = sc.get("text") or {}
        self.size, self.st = size, st
        self.layer = self._draw() if self.t.get("lines") and self.t.get("style", "lower_third") != "none" else None

    def _draw(self):
        W, H = self.size
        u = unit(self.size)
        lines = self.t["lines"]
        style = self.t.get("style", "lower_third")
        tall = H > W
        lay = Image.new("RGBA", self.size, (0, 0, 0, 0))
        d = ImageDraw.Draw(lay)
        if style == "lower_third":
            f1 = font(self.st["title_font"], (64 if tall else 58) * u)
            f2 = font(self.st["label_font"], (36 if tall else 32) * u)
            x = (70 if tall else 110) * u
            y = H - (520 if tall else 230) * u
            w = max([d.textlength(lines[0], font=f1)] + [d.textlength(s, font=f2) for s in lines[1:]]) + 60 * u
            h = f1.size * 1.35 + len(lines[1:]) * f2.size * 1.4 + 30 * u
            sh = Image.new("RGBA", self.size, (0, 0, 0, 0))
            ImageDraw.Draw(sh).rectangle((x - 30 * u, y - 20 * u, x + w, y + h), fill=(0, 0, 0, 150))
            lay.alpha_composite(sh.filter(ImageFilter.GaussianBlur(14 * u)))
            d.rectangle((x - 30 * u, y - 10 * u, x - 22 * u, y + h - 10 * u), fill=rgb(self.st["accent"]))
            d.text((x, y), lines[0], font=f1, fill=rgb(self.st["ink"]))
            for i, s in enumerate(lines[1:]):
                d.text((x, y + f1.size * 1.35 + i * f2.size * 1.4), s, font=f2, fill=rgb(self.st["muted"]))
        else:
            big = style == "big"
            f = fit_font(self.st["title_font"], lines, W * 0.86, (130 if big else 96) * u)
            lh = f.size * 1.15
            y = (H * (0.42 if tall else 0.5)) - len(lines) * lh / 2
            sh = Image.new("RGBA", self.size, (0, 0, 0, 0))
            sd = ImageDraw.Draw(sh)
            for i, s in enumerate(lines):
                sd.text((W / 2, y + i * lh + 4 * u), s, font=f, fill=(0, 0, 0, 220), anchor="ma")
            lay.alpha_composite(sh.filter(ImageFilter.GaussianBlur(10 * u)))
            for i, s in enumerate(lines):
                d.text((W / 2, y + i * lh), s, font=f, fill=rgb(self.st["accent"] if (big and i == 0) else self.st["ink"]),
                       anchor="ma", stroke_width=max(2, int(3 * u)), stroke_fill=(12, 10, 8, 255))
        return Layer(lay)

    def apply(self, img, t, dur):
        if self.layer is None:
            return img
        start = self.t.get("start", 0.25)
        end = dur - 0.3
        a = min(ease((t - start) / 0.35), ease((end - t) / 0.3))
        return over(img, self.layer, a)


class Captions:
    """Big word-by-word captions for Shorts (burned in). groups: from subtitles.groups with global times."""

    def __init__(self, groups, size, st):
        self.g, self.size, self.st = groups, size, st
        self.cache = {}
        self.i = 0

    def _draw(self, gi, wi):
        W, H = self.size
        u = unit(self.size)
        g = self.g[gi]
        f = font(self.st["caption_font"], 92 * u)
        words = [w["w"].upper() for w in g["words"]]
        d = ImageDraw.Draw(Image.new("L", (1, 1)))
        lines = wrap(" ".join(words), f, W * 0.84, d)
        lay = Image.new("RGBA", self.size, (0, 0, 0, 0))
        dr = ImageDraw.Draw(lay)
        lh = f.size * 1.1
        y0 = H * 0.66 - len(lines) * lh / 2
        k = 0
        for li, line in enumerate(lines):
            parts = line.split(" ")
            widths = [dr.textlength(p_, font=f) for p_ in parts]
            space = dr.textlength(" ", font=f)
            x = W / 2 - (sum(widths) + space * (len(parts) - 1)) / 2
            for p_, w_ in zip(parts, widths):
                col = rgb(self.st["accent"]) if k == wi else (255, 255, 255, 255)
                dr.text((x, y0 + li * lh), p_, font=f, fill=col, stroke_width=int(9 * u), stroke_fill=(0, 0, 0, 255))
                x += w_ + space
                k += 1
        return Layer(lay)

    def apply(self, img, T):
        while self.i + 1 < len(self.g) and T >= self.g[self.i + 1]["start"]:
            self.i += 1
        while self.i > 0 and T < self.g[self.i]["start"]:
            self.i -= 1
        if not self.g:
            return img
        g = self.g[self.i]
        if T < g["start"] - 0.05 or T > g["end"] + 0.4:
            return img
        wi = 0
        for j, w in enumerate(g["words"]):
            if T >= w["start"]:
                wi = j
        key = (self.i, wi)
        if key not in self.cache:
            if len(self.cache) > 64:
                self.cache.clear()
            self.cache[key] = self._draw(*key)
        return over(img, self.cache[key])

