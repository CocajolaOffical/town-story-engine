"""Charts, timelines and big numbers, drawn and animated by code (no chart package needed).

Every value comes from the script: a calc (docu/finance.py, recomputed) or a number backed by the scene's claims.

 chart  {"type": "chart", "kind": "growth", "calc": "k1", "title": "...", "at": 0.05, "dur": 0.8}
            growth of a monthly deposit (calc must be fv_monthly): deposits vs total value, year by year
        {"type": "chart", "kind": "bars", "title": "...",
            "items": [{"label": "4%", "calc": "k2", "round": 1000}, {"label": "...", "value": 1200, "say": "1,200"}]}
        {"type": "chart", "kind": "line", "title": "...", "x": ["1939", "1940"], "unit": "",
            "series": [{"label": "...", "values": [1, 2]}]}
        {"type": "chart", "kind": "donut", "title": "...", "parts": [{"label": "Deposits", "calc": "k3"}, ...]}
 stat   {"type": "stat", "value": "$398,298", "calc": "k1", "round": 1, "label": "after 40 years", "sub": "..."}
            counts up to the value when it comes from a calc
 timeline {"type": "timeline", "events": [{"date": "23 Aug 1942", "label": "German assault begins", "at": 0.1}]}
            events appear in turn ("at" optional: spread over the scene), the view follows the newest one
"""
import re

from PIL import ImageDraw

import finance
from common import font, rgb
from draw import canvas, ease, ease_out, finish, fit_font, nice_ticks, short_money, unit, wrap


class Ctx:
    """What a picture needs from the script: calcs, language, how to read "at"."""

    def __init__(self, calcs=None, lang="en", when=None):
        self.calcs, self.lang = calcs or {}, lang
        self.when = when or (lambda x: x if isinstance(x, (int, float)) else 0.0)

    def value(self, item):
        if "calc" in item:
            return finance.run(self.calcs[item["calc"]])
        return float(item["value"])

    def text(self, item, unit_="$"):
        if item.get("say"):
            return item["say"]
        return finance.fmt_amount(self.value(item), item.get("round", 1), item.get("unit", unit_), self.lang)


def _title(dr, v, st, W, u, y):
    if v.get("title"):
        f = fit_font(st["title_font"], [v["title"]], W - 160 * u, 64 * u)
        dr.text((W / 2, y), v["title"], font=f, fill=rgb(st["ink"]), anchor="ma")
        return y + f.size * 1.5
    return y


def chart(v, size, st, t, ctx):
    img = canvas(size, st)
    W, H = img.size
    u = unit(size) * 2
    dr = ImageDraw.Draw(img, "RGBA")
    tall = H > W
    top = _title(dr, v, st, W, u, (150 if tall else 70) * u)
    t0, d = ctx.when(v.get("at", 0.05)), v.get("dur", 0.8)
    p = ease((t - t0) / max(d, 1e-3))
    box = (150 * u if not tall else 120 * u, top + 60 * u, W - 110 * u, H - (260 if tall else 120) * u)
    kind = v.get("kind", "line")
    if kind == "growth":
        _growth(dr, v, st, box, u, p, ctx)
    elif kind == "line":
        _line(dr, v, st, box, u, p, ctx)
    elif kind == "bars":
        _bars(dr, v, st, box, u, t, ctx)
    elif kind == "donut":
        _donut(dr, v, st, (W, H), top, u, p, ctx)
    else:
        raise ValueError("unknown chart kind %r" % kind)
    return finish(img, size)


def _axes(dr, st, box, u, ymax, lang, unit_="$", xlabels=()):
    x0, y0, x1, y1 = box
    f = font(st["label_font"], 26 * u)
    ticks = nice_ticks(ymax)
    top = ticks[-1]
    for tv in ticks:
        y = y1 - (y1 - y0) * tv / top
        dr.line((x0, y, x1, y), fill=rgb(st["muted"], 40), width=int(2 * u))
        dr.text((x0 - 18 * u, y), short_money(tv, unit_, lang) if unit_ == "$" else "%g" % tv, font=f,
                fill=rgb(st["muted"]), anchor="rm")
    for x, lab in xlabels:
        dr.text((x, y1 + 18 * u), lab, font=f, fill=rgb(st["muted"]), anchor="ma")
    return top


def _legend(dr, st, items, x, y, u):
    f = font(st["label_font"], 30 * u)
    for lab, col in items:
        dr.rounded_rectangle((x, y - 12 * u, x + 26 * u, y + 12 * u), radius=6 * u, fill=col)
        dr.text((x + 40 * u, y), lab, font=f, fill=rgb(st["ink"]), anchor="lm")
        y += 48 * u


def _growth(dr, v, st, box, u, p, ctx):
    calc = ctx.calcs[v["calc"]]
    if calc["fn"] != "fv_monthly":
        raise ValueError("a growth chart needs a fv_monthly calc")
    a = calc["args"]
    years = a["years"]
    months = int(round(years * 12))
    vals = [finance.fv_monthly(a["pmt"], a["annual_rate"], m / 12.0, a.get("timing", "end")) for m in range(months + 1)]
    dep = [a["pmt"] * m for m in range(months + 1)]
    x0, y0, x1, y1 = box
    step = 5 if years <= 25 else 10
    xl = [(x0 + (x1 - x0) * y / years, ("%d" % y) + (" yrs" if y == years and ctx.lang == "en" else
                                                      " ans" if y == years else "")) for y in range(0, years + 1, step)]
    top = _axes(dr, st, box, u, vals[-1] * 1.15, ctx.lang, "$", xl)
    n = max(1, int(round(months * p)))
    X = lambda m: x0 + (x1 - x0) * m / months          # noqa: E731
    Y = lambda val: y1 - (y1 - y0) * val / top          # noqa: E731
    c_val, c_dep = rgb(st["chart"][0]), rgb(st["chart"][1])
    pts_v = [(X(m), Y(vals[m])) for m in range(n + 1)]
    pts_d = [(X(m), Y(dep[m])) for m in range(n + 1)]
    dr.polygon(pts_v + [(X(n), y1), (x0, y1)], fill=c_val[:3] + (70,))
    dr.polygon(pts_d + [(X(n), y1), (x0, y1)], fill=c_dep[:3] + (150,))
    dr.line(pts_v, fill=c_val, width=int(7 * u), joint="curve")
    dr.line(pts_d, fill=c_dep, width=int(5 * u), joint="curve")
    hx, hy = pts_v[-1]
    r = 12 * u
    dr.ellipse((hx - r, hy - r, hx + r, hy + r), fill=rgb(st["ink"]), outline=c_val, width=int(5 * u))
    lab = finance.fmt_amount(vals[n], 1, "$", ctx.lang)
    f = font(st["title_font"], 52 * u)
    tw = dr.textlength(lab, font=f)
    lx = min(max(hx, x0 + tw / 2 + 10 * u), x1 - tw / 2)
    dr.text((lx, hy - 30 * u), lab, font=f, fill=rgb(st["ink"]), anchor="md")
    en = ctx.lang == "en"
    _legend(dr, st, [("Total value" if en else "Valeur totale", c_val),
                     ("Money you put in" if en else "Vos dépôts", c_dep)], x0 + 30 * u, y0 + 20 * u, u)


def _line(dr, v, st, box, u, p, ctx):
    x0, y0, x1, y1 = box
    xs = v["x"]
    ymax = max(max(s["values"]) for s in v["series"])
    nx = len(xs)
    every = max(1, nx // 8)
    xl = [(x0 + (x1 - x0) * i / max(nx - 1, 1), str(lab)) for i, lab in enumerate(xs) if i % every == 0]
    top = _axes(dr, st, box, u, ymax, ctx.lang, v.get("unit", ""), xl)
    upto = p * (nx - 1)
    legend = []
    for k, s in enumerate(v["series"]):
        col = rgb(st["chart"][k % len(st["chart"])])
        pts = []
        for i, val in enumerate(s["values"]):
            if i > upto + 1e-9:
                prev = s["values"][i - 1]
                f = upto - (i - 1)
                pts.append((x0 + (x1 - x0) * upto / max(nx - 1, 1), y1 - (y1 - y0) * (prev + (val - prev) * f) / top))
                break
            pts.append((x0 + (x1 - x0) * i / max(nx - 1, 1), y1 - (y1 - y0) * val / top))
        if len(pts) > 1:
            dr.line(pts, fill=col, width=int(7 * u), joint="curve")
        legend.append((s["label"], col))
    _legend(dr, st, legend, x0 + 30 * u, y0 + 20 * u, u)


def _bars(dr, v, st, box, u, t, ctx):
    x0, y0, x1, y1 = box
    items = v["items"]
    vals = [ctx.value(it) for it in items]
    top = nice_ticks(max(vals))[-1]
    n = len(items)
    slot = (x1 - x0) / n
    bw = slot * 0.56
    f_lab = font(st["label_font"], 34 * u)
    f_val = font(st["title_font"], 46 * u)
    t0 = ctx.when(v.get("at", 0.05))
    for i, (it, val) in enumerate(zip(items, vals)):
        k = ease_out((t - t0 - i * 0.07) / 0.14)
        cx = x0 + slot * (i + 0.5)
        h = (y1 - y0) * val / top * k
        col = rgb(st["chart"][i % len(st["chart"])])
        if h > 1:
            dr.rounded_rectangle((cx - bw / 2, y1 - h, cx + bw / 2, y1), radius=min(14 * u, h / 2), fill=col)
        if k > 0.95:
            dr.text((cx, y1 - h - 16 * u), ctx.text(it), font=f_val, fill=rgb(st["ink"]), anchor="md")
        for j, line in enumerate(wrap(it["label"], f_lab, slot * 0.95, dr)):
            dr.text((cx, y1 + 22 * u + j * 42 * u), line, font=f_lab, fill=rgb(st["muted"]), anchor="ma")
    dr.line((x0, y1, x1, y1), fill=rgb(st["muted"], 120), width=int(3 * u))


def _donut(dr, v, st, WH, top, u, p, ctx):
    W, H = WH
    parts = v["parts"]
    vals = [ctx.value(it) for it in parts]
    tot = sum(vals)
    tall = H > W
    R = min(W, H) * (0.30 if tall else 0.27)
    cx, cy = (W / 2, top + R + 80 * u) if tall else (W * 0.36, (top + H) / 2 + 10 * u)
    a = -90.0
    sweep = 360 * ease(p)
    legend = []
    for i, (it, val) in enumerate(zip(parts, vals)):
        col = rgb(st["chart"][i % len(st["chart"])])
        span = 360 * val / tot
        end = min(a + span, -90 + sweep)
        if end > a:
            dr.pieslice((cx - R, cy - R, cx + R, cy + R), a, end, fill=col)
        a += span
        legend.append(("%s  %s" % (it["label"], ctx.text(it)), col))
    rr = R * 0.58
    dr.ellipse((cx - rr, cy - rr, cx + rr, cy + rr), fill=rgb(st["bg"]))
    lx, ly = (W * 0.16, cy + R + 90 * u) if tall else (W * 0.62, cy - 30 * u * len(parts))
    _legend(dr, st, legend, lx, ly, u * 1.15)


NUM = re.compile(r"\d[\d,  ]*(?:[.,]\d+)?")


def stat(v, size, st, t, ctx):
    img = canvas(size, st)
    W, H = img.size
    u = unit(size) * 2
    dr = ImageDraw.Draw(img, "RGBA")
    shown = v["value"]
    t0 = ctx.when(v.get("at", 0.0))
    k = ease_out((t - t0) / v.get("count_dur", 0.55))
    if v.get("calc") and k < 1:
        m = NUM.search(shown)
        if m:
            target = ctx.value(v)
            dec = 0 if "." not in m.group(0) else len(m.group(0).split(".")[-1])
            cur = target * k
            num = "{:,.{d}f}".format(cur, d=dec)
            if ctx.lang == "fr":
                num = num.replace(",", " ").replace(".", ",")
            shown = shown[:m.start()] + num + shown[m.end():]
    tall = H > W
    f = fit_font(st["title_font"], [v["value"]], W - 160 * u, (210 if tall else 230) * u)
    cy = H * (0.44 if tall else 0.45)
    a = int(255 * min(1.0, max(0.0, (t - t0) / 0.08 + (1 if t0 <= 0 else 0))))
    dr.text((W / 2, cy), shown, font=f, fill=rgb(st["accent"], a), anchor="mm")
    y = cy + f.size * 0.75
    if v.get("label"):
        fl = font(st["label_font"], 54 * u)
        for line in wrap(v["label"], fl, W - 200 * u, dr):
            dr.text((W / 2, y), line, font=fl, fill=rgb(st["ink"], a), anchor="ma")
            y += fl.size * 1.25
    if v.get("sub"):
        fs = font(st["body_font"], 36 * u)
        y += 16 * u
        for line in wrap(v["sub"], fs, W - 240 * u, dr):
            dr.text((W / 2, y), line, font=fs, fill=rgb(st["muted"], a), anchor="ma")
            y += fs.size * 1.3
    return finish(img, size)


def timeline(v, size, st, t, ctx):
    img = canvas(size, st)
    W, H = img.size
    u = unit(size) * 2
    dr = ImageDraw.Draw(img, "RGBA")
    ev = v["events"]
    n = len(ev)
    ats = [ctx.when(e["at"]) if "at" in e else 0.05 + 0.8 * i / max(n, 1) for i, e in enumerate(ev)]
    tall = H > W
    gap = (560 if tall else 440) * u
    cy = H * (0.5 if tall else 0.56)
    shown = [i for i in range(n) if t >= ats[i]]
    last = shown[-1] if shown else 0
    # the view follows the newest event (smoothly)
    if shown:
        prev = shown[-2] if len(shown) > 1 else last
        k = ease((t - ats[last]) / 0.12)
        focus = prev + (last - prev) * k
    else:
        focus = 0
    if (n - 1) * gap < W * 0.85:
        offset = W / 2 - (n - 1) * gap / 2
    else:
        offset = W / 2 - focus * gap - (0 if tall else gap * 0.15)
        offset = min(offset, 200 * u)
    _title(dr, v, st, W, u, (180 if tall else 80) * u)
    dr.line((0, cy, W, cy), fill=rgb(st["muted"], 90), width=int(4 * u))
    fd = font(st["title_font"], 50 * u)
    fl = font(st["body_font"], 34 * u)
    for i, e in enumerate(ev):
        x = offset + i * gap
        if x < -gap or x > W + gap:
            continue
        a = ease((t - ats[i]) / 0.06) if ats[i] > 0 else 1.0
        if a <= 0:
            dr.ellipse((x - 8 * u, cy - 8 * u, x + 8 * u, cy + 8 * u), fill=rgb(st["muted"], 90))
            continue
        cur = i == last
        r = (20 if cur else 13) * u
        col = rgb(st["accent"] if cur else st["muted"], int(255 * a))
        dr.ellipse((x - r, cy - r, x + r, cy + r), fill=col, outline=rgb(st["bg"]), width=int(4 * u))
        up = (i % 2 == 0)
        sgn = -1 if up else 1
        dr.line((x, cy + sgn * r, x, cy + sgn * 70 * u), fill=col, width=int(3 * u))
        lines = wrap(e["label"], fl, gap * 0.9, dr)
        ink = rgb(st["ink"] if cur else st["muted"], int(255 * a))
        if up:
            y = cy - 90 * u - len(lines) * fl.size * 1.25
            dr.text((x, y - 12 * u), e["date"], font=fd, fill=col, anchor="md")
            for j, line in enumerate(lines):
                dr.text((x, y + j * fl.size * 1.25), line, font=fl, fill=ink, anchor="ma")
        else:
            y = cy + 90 * u
            dr.text((x, y), e["date"], font=fd, fill=col, anchor="ma")
            for j, line in enumerate(lines):
                dr.text((x, y + fd.size * 1.3 + j * fl.size * 1.25), line, font=fl, fill=ink, anchor="ma")
    return finish(img, size)
