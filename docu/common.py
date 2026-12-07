"""Shared bits: paths, settings, the look (style), fonts, colours, small helpers."""
import json
import os
import re
import subprocess
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(HERE)
FONTS = os.path.join(ROOT, "assets", "fonts")
CACHE = os.path.join(HERE, "cache")
sys.path.insert(0, ROOT)


class Stop(Exception):
    """A problem the user must fix; printed as one plain line (no traceback)."""


def load_config():
    with open(os.path.join(HERE, "config.json"), encoding="utf8") as f:
        return json.load(f)


def load_style(name):
    p = os.path.join(HERE, "styles", name + ".json")
    if not os.path.exists(p):
        raise Stop("no style called %r (docu/styles/%s.json)" % (name, name))
    with open(p, encoding="utf8") as f:
        return json.load(f)


def rgb(h, a=255):
    h = h.lstrip("#")
    return tuple(int(h[i:i + 2], 16) for i in (0, 2, 4)) + (a,)


_font_cache = {}


def font(spec, size):
    """spec = [file, weight] (weight 0 = the file's own); size in pixels."""
    from PIL import ImageFont
    fn, w = spec
    key = (fn, w, int(size))
    if key not in _font_cache:
        f = ImageFont.truetype(os.path.join(FONTS, fn), int(size))
        if w:
            try:
                axes = f.get_variation_axes()
                f.set_variation_by_axes([w if a["name"] == b"Weight" else a["default"] for a in axes])
            except Exception:
                pass
        _font_cache[key] = f
    return _font_cache[key]


def project_dir(slug):
    cfg = load_config()
    base = cfg["output_dir"]
    base = base if os.path.isabs(base) else os.path.join(ROOT, base)
    return os.path.join(base, slug)


def slugify(text):
    s = re.sub(r"[^a-z0-9]+", "_", text.lower()).strip("_")
    return s[:48] or "video"


def read_json(path, default=None):
    if not os.path.exists(path):
        return default
    with open(path, encoding="utf8") as f:
        return json.load(f)


def write_json(obj, path):
    os.makedirs(os.path.dirname(path), exist_ok=True)
    tmp = path + ".tmp"
    with open(tmp, "w", encoding="utf8") as f:
        json.dump(obj, f, indent=1, ensure_ascii=False)
    os.replace(tmp, path)


def ffprobe(path):
    out = subprocess.run(["ffprobe", "-v", "error", "-print_format", "json", "-show_format", "-show_streams", path],
                         capture_output=True, text=True)
    if out.returncode:
        raise Stop("could not read %s" % path)
    return json.loads(out.stdout)


def media_seconds(path):
    return float(ffprobe(path)["format"]["duration"])


def size_for(fmt, cfg=None):
    cfg = cfg or load_config()
    return tuple(cfg["video"]["short_size" if fmt == "short" else "standard_size"])


def mmss(t):
    t = int(round(t))
    return "%d:%02d:%02d" % (t // 3600, t // 60 % 60, t % 60) if t >= 3600 else "%d:%02d" % (t // 60, t % 60)
