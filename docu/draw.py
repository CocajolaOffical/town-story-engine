"""Drawing helpers shared by charts and scenes: a 2x canvas (smooth edges), backgrounds, text that wraps."""
import functools

import numpy as np
from PIL import Image, ImageDraw, ImageFilter

from common import font, rgb

SS = 2          # draw at twice the size, then shrink: smooth lines and edges


def ease(x):
    x = min(1.0, max(0.0, x))
    return x * x * (3 - 2 * x)


def ease_out(x):
    x = min(1.0, max(0.0, x))
    return 1 - (1 - x) ** 3


def unit(size):
    """1.0 on a 1920x1080 or 1080x1920 frame: sizes below are written for that."""
    return min(size) / 1080.0


@functools.lru_cache(maxsize=8)
def _background(size, bg, panel):
    W, H = size[0] * SS, size[1] * SS
    a, b = np.array(rgb(bg)[:3], np.float32), np.array(rgb(panel)[:3], np.float32)
    yy, xx = np.mgrid[0:H, 0:W].astype(np.float32)
    d = np.sqrt(((xx - W * 0.5) / W) ** 2 + ((yy - H * 0.42) / H) ** 2)
    k = np.clip(1.0 - d * 1.6, 0, 1)[..., None]
    img = (a + (b - a) * k).astype(np.uint8)
    return Image.fromarray(img)


def canvas(size, st):
    """A fresh RGBA picture at SS x size with the style's soft background."""
    return _background(tuple(size), st["bg"], st["panel"]).convert("RGBA")


def finish(img, size):
    """Shrink the SS canvas to the frame size -> RGB numpy array."""
    import cv2
    a = np.asarray(img)[..., :3]
    return cv2.resize(a, tuple(size), interpolation=cv2.INTER_AREA)


def wrap(text, f, width, draw=None):
    draw = draw or ImageDraw.Draw(Image.new("L", (1, 1)))
    lines, cur = [], ""
    for w in text.split():
        t = (cur + " " + w).strip()
        if cur and draw.textlength(t, font=f) > width:
            lines.append(cur)
            cur = w
        else:
            cur = t
    if cur:
        lines.append(cur)
    return lines


def fit_font(spec, text_lines, max_w, size, min_size=10):
    """Largest size (<= size) at which every line fits max_w."""
    d = ImageDraw.Draw(Image.new("L", (1, 1)))
    s = size
    while s > min_size and max(d.textlength(t, font=font(spec, s)) for t in text_lines) > max_w:
        s *= 0.92
    return font(spec, s)


def shadow_text(img, xy, text, f, fill, anchor="la", blur=6, strength=200, offset=(0, 3)):
    """Text with a soft dark shadow (readable on photos)."""
    sh = Image.new("RGBA", img.size, (0, 0, 0, 0))
    ImageDraw.Draw(sh).text((xy[0] + offset[0], xy[1] + offset[1]), text, font=f, fill=(0, 0, 0, strength),
                            anchor=anchor)
    img.alpha_composite(sh.filter(ImageFilter.GaussianBlur(blur)))
    ImageDraw.Draw(img).text(xy, text, font=f, fill=fill, anchor=anchor)


def nice_ticks(vmax, n=5):
    """Round axis steps: 0, 100k, 200k ..."""
    if vmax <= 0:
        return [0, 1]
    raw = vmax / n
    mag = 10 ** np.floor(np.log10(raw))
    step = min((m * mag for m in (1, 2, 2.5, 5, 10) if m * mag >= raw), default=10 * mag)
    return [step * i for i in range(int(np.ceil(vmax / step)) + 1)]


def short_money(v, unit="$", lang="en"):
    """Axis labels: $250k, $1.2M (fr: 250 k$, 1,2 M$)."""
    if abs(v) >= 1e6:
        s, suf = ("%.1f" % (v / 1e6)).rstrip("0").rstrip("."), "M"
    elif abs(v) >= 1e3:
        s, suf = ("%.0f" % (v / 1e3)), "k"
    else:
        s, suf = "%.0f" % v, ""
    if lang == "fr":
        return s.replace(".", ",") + " " + suf + unit
    return (unit if unit == "$" else "") + s + suf + ("" if unit == "$" else unit)
