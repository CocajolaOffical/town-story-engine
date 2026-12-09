"""YouTube packaging: title, description (chapters, sources, credits, assumptions, disclaimer), tags, pinned
comment and thumbnail. Writes <project>/<lang>/youtube.txt (copy-paste ready), youtube.json and thumbnail.jpg.
Nothing is uploaded: publishing is always done by a person.
"""
import os

import numpy as np
from PIL import Image, ImageDraw, ImageFilter

import assets as assets_mod
import scenes
from common import Stop, font, load_config, load_style, mmss, read_json, rgb, write_json
from draw import fit_font, wrap

TXT = {
    "en": {"chapters": "Chapters", "sources": "Sources", "credits": "Picture credits", "assumptions":
           "Assumptions used in the calculations", "contested": "Where sources disagree", "maps":
           "Maps drawn from Natural Earth data (public domain); modern coastlines and rivers, no borders shown.",
           "music": "Music", "voice": "Narration: synthetic voice.",
           "disclaimer": "This video is general education, not financial, tax or investment advice. It does not "
                         "consider your situation. Rules and limits change: check canada.ca or talk to a licensed "
                         "professional before you decide.",
           "intro": "Intro"},
    "fr": {"chapters": "Chapitres", "sources": "Sources", "credits": "Crédits des images", "assumptions":
           "Hypothèses des calculs", "contested": "Points où les sources divergent", "maps":
           "Cartes tirées des données Natural Earth (domaine public) ; côtes et rivières actuelles, sans frontières.",
           "music": "Musique", "voice": "Narration : voix de synthèse.",
           "disclaimer": "Cette vidéo est à but éducatif et ne constitue pas un conseil financier, fiscal ou de "
                         "placement. Elle ne tient pas compte de votre situation. Les règles et plafonds changent : "
                         "vérifiez sur canada.ca ou consultez un professionnel avant de décider.",
           "intro": "Introduction"},
}


def chapters(s, tl, lang):
    """YouTube rules: first at 0:00, at least 3, each at least 10 s. -> (lines, warning or None)."""
    if s["format"] == "short":
        return [], None
    marks = [(sc["start"], sc["chapter"]) for sc in tl["scenes"] if sc.get("chapter")]
    if not marks:
        return [], "no chapters (add \"chapter\" to the scenes that start a new part)"
    if marks[0][0] > 0.5:
        marks.insert(0, (0.0, TXT[lang]["intro"]))
    marks[0] = (0.0, marks[0][1])
    ends = [m[0] for m in marks[1:]] + [tl["total"]]
    short = [name for (t, name), e in zip(marks, ends) if e - t < 10]
    if len(marks) < 3:
        return [], "chapters left out: YouTube needs at least 3"
    if short:
        return [], "chapters left out: shorter than 10 s: %s" % ", ".join(short)
    return ["%s %s" % (mmss(t), name) for t, name in marks], None


def description(s, tl, assets, lang):
    T = TXT[lang]
    out = [s["description"].strip(), ""]
    ch, warn = chapters(s, tl, lang)
    if ch:
        out += [T["chapters"] + ":"] + ch + [""]
    if s.get("assumptions"):
        out += [T["assumptions"] + ":"] + ["- " + a for a in s["assumptions"]] + [""]
    if s.get("contested"):
        out += [T["contested"] + ":"] + ["- " + c["point"] for c in s["contested"]] + [""]
    out.append(T["sources"] + ":")
    for sid, so in s["sources"].items():
        out.append("- %s (%s): %s" % (so["title"], so["publisher"], so["url"]))
    out.append("")
    cl = assets_mod.credit_lines(assets)
    if cl:
        out += [T["credits"] + ":"] + ["- " + c for c in cl]
    if any((sc.get("visual") or {}).get("type") == "map" for sc in s["scenes"]):
        out.append("- " + T["maps"])
    out.append("")
    if tl.get("music") and not tl["music"].startswith("generated"):
        out += ["%s: %s" % (T["music"], s.get("music_credit") or tl["music"]), ""]
    out.append(T["voice"])
    if s["category"] == "finance":
        out += ["", T["disclaimer"]]
    return "\n".join(out).strip() + "\n", warn


def tags(s):
    out, n = [], 0
    for t in s.get("tags", []):
        t = t.strip().replace(",", "")
        if t and n + len(t) + 2 <= 480:
            out.append(t)
            n += len(t) + 2
    return out


def thumbnail(s, proj, lang, assets, cfg, path):
    th = s.get("thumbnail") or {}
    sid = th.get("scene") or next((sc["id"] for sc in s["scenes"] if (sc.get("visual") or {}).get("type") in
                                   ("photo", "map", "chart", "stat")), s["scenes"][0]["id"])
    sc = next(x for x in s["scenes"] if x["id"] == sid)
    st = load_style(cfg["style"].get(s["category"], s["category"]))
    size = (1280, 720)
    sc2 = dict(sc, visual=dict(sc.get("visual") or {}, title=None, caption=None, note=None))
    r = scenes.Scene(sc2, 10.0, size, st, s, assets, [], 0.0)
    img = r.draw(th.get("at", 0.9))
    img = scenes.Finish(size, st.get("photo_grade") or {})(img)
    pil = Image.fromarray(img).convert("RGBA")
    W, H = size
    shade = np.zeros((H, W, 4), np.uint8)
    shade[..., 3] = (np.linspace(0, 200, W)[None, ::-1] * np.ones((H, 1))).astype(np.uint8)
    pil.alpha_composite(Image.fromarray(shade))
    text = th.get("text") or s["title"]
    d = ImageDraw.Draw(pil)
    lines = wrap(text.upper(), font(st["caption_font"], 130), W * 0.6, d)[:3]
    f = fit_font(st["caption_font"], lines, W * 0.6, 130)
    lh = f.size * 1.05
    y = H / 2 - (len(lines) * lh + (60 if th.get("sub") else 0)) / 2
    glow = Image.new("RGBA", size, (0, 0, 0, 0))
    gd = ImageDraw.Draw(glow)
    for i, line in enumerate(lines):
        gd.text((56, y + i * lh + 6), line, font=f, fill=(0, 0, 0, 255))
    pil.alpha_composite(glow.filter(ImageFilter.GaussianBlur(10)))
    for i, line in enumerate(lines):
        d.text((50, y + i * lh), line, font=f, fill=rgb(st["accent"]) if i == 0 else (255, 255, 255, 255),
               stroke_width=5, stroke_fill=(0, 0, 0, 255))
    if th.get("sub"):
        fs = font(st["label_font"], 46)
        for j, sl in enumerate(wrap(th["sub"], fs, W - 110, d)[:2]):
            d.text((54, y + len(lines) * lh + 14 + j * 56), sl, font=fs, fill=(255, 255, 255, 255), stroke_width=3,
                   stroke_fill=(0, 0, 0, 255))
    pil.convert("RGB").save(path, quality=90)
    q = 90
    while os.path.getsize(path) > 2 * 1024 * 1024 and q > 50:
        q -= 10
        pil.convert("RGB").save(path, quality=q)
    return path


def package(s, proj, lang, assets, cfg=None):
    cfg = cfg or load_config()
    d = os.path.join(proj, lang)
    tl = read_json(os.path.join(d, "timeline.json"))
    if not tl:
        raise Stop("render the video first (python docu/run.py render <project>)")
    W = []
    if len(s["title"]) > 100:
        W.append("title is %d characters (YouTube allows 100)" % len(s["title"]))
    desc, warn = description(s, tl, assets, lang)
    if warn:
        W.append(warn)
    if len(desc) > 5000:
        W.append("description is %d characters (YouTube allows 5000)" % len(desc))
    tg = tags(s)
    thumb = thumbnail(s, proj, lang, assets, cfg, os.path.join(d, "thumbnail.jpg"))
    info = {"title": s["title"], "alt_titles": s.get("alt_titles", []), "description": desc, "tags": tg,
            "pinned_comment": s.get("pinned_comment", ""), "thumbnail": os.path.basename(thumb),
            "video": tl["video"], "language": lang, "made_for_kids": False,
            "notes": ["Publishing is manual: review everything first.",
                      "Altered or synthetic content setting: the narration is a synthetic voice; pictures are real "
                      "archival photos, drawn maps and charts."]}
    write_json(info, os.path.join(d, "youtube.json"))
    txt = ["TITLE", s["title"], "", "OTHER TITLE IDEAS"] + ["- " + t for t in s.get("alt_titles", [])] + \
          ["", "DESCRIPTION", desc, "TAGS", ", ".join(tg), "", "PINNED COMMENT", s.get("pinned_comment", ""), "",
           "FILES", tl["video"], "thumbnail.jpg", "subtitles.srt (upload as captions)" if tl.get("subtitles") != "burned"
           else "(captions are burned into the video)"]
    open(os.path.join(d, "youtube.txt"), "w", encoding="utf8").write("\n".join(txt) + "\n")
    return info, W
