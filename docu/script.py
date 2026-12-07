"""The script format (script.json) and its checks. A script is the whole video: words, pictures, sources.

{
 "title": "Compound Interest: How $200 a Month Can Grow Over 40 Years",
 "alt_titles": ["...", "..."],
 "category": "finance" | "history",
 "format": "short" | "standard" | "documentary",      9:16 30-60 s | 16:9 5-10 min | 16:9 10-20 min
 "language": "en" | "fr",
 "description": "2-3 sentences for YouTube (chapters, sources, credits and disclaimer are added automatically)",
 "tags": ["compound interest", ...],
 "pinned_comment": "...",
 "thumbnail": {"scene": "s03", "text": "$398,298", "sub": "from $200/month"},   picture from that scene's visual
 "sources": {"cra_tfsa": {"url": "https://...", "title": "...", "publisher": "Canada Revenue Agency",
                          "type": "government" | "museum" | "archive" | "academic" | "reference" | "news",
                          "accessed": "2026-12-06"}},
 "claims": {"c1": {"text": "the claim in plain words", "sources": ["cra_tfsa"],
                   "kind": "fact" | "figure" | "interpretation",
                   "quote": "exact words, only if the narration quotes someone (searched for in the source)"}},
 "contested": [{"point": "Casualty figures vary widely between sources", "sources": ["s1", "s2"]}],
 "assumptions": ["6% average yearly return, compounded monthly", "no fees, taxes or inflation", ...],
 "calcs": {"k1": {"fn": "fv_monthly", "args": {"pmt": 200, "annual_rate": 0.06, "years": 40}}},   docu/finance.py
 "scenes": [
  {"id": "s01",
   "section": "hook" | "context" | "story" | "conclusion",
   "chapter": "Why $200 matters",             optional: starts a YouTube chapter (standard/documentary)
   "narration": "If you invest two hundred dollars every month ...",
   "retention": "a surprising number",        optional: this scene is a reason to keep watching (what kind)
   "claims": ["c1"],                          every scene with a fact, a number or a date lists its claims ...
   "numbers": [{"say": "$398,298", "calc": "k1", "round": 1}],   ... or links its numbers to calcs
   "visual": {"type": "photo" | "footage" | "map" | "timeline" | "chart" | "stat" | "document" | "quote" |
                       "title" | "text",
              ... type-specific fields, see docu/scenes.py ...},
   "text": {"lines": ["Stalingrad", "August 1942"], "style": "lower_third" | "title" | "big" | "none"},
   "transition": "cut" | "crossfade" | "dip" | "slide",       into this scene (default crossfade)
   "sfx": [["whoosh", 0.0]],                  assets/sfx names, seconds from the scene start
   "min_seconds": 3.0                         optional: hold the picture at least this long
  }]
}

Narration is written to be spoken: numbers as the voice should say them are fine ("two hundred dollars"); the
`numbers` list carries the exact value that is shown and checked.
"""
import os
import re

import finance
from common import load_config

SFX_DIR = os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "assets", "sfx")
SECTIONS = ("hook", "context", "story", "conclusion")
VISUALS = ("photo", "footage", "map", "timeline", "chart", "stat", "document", "quote", "title", "text")
BANNED_OPENINGS = (r"\bwelcome back\b", r"\bhello everyone\b", r"\bhey (guys|everyone)\b", r"\bin (this|today's) video\b",
                   r"\bdon'?t forget to (like|subscribe)\b", r"\bbienvenue\b", r"\bsalut tout le monde\b")
HYPE = (r"\byou won'?t believe\b", r"\bshocking\b", r"\bmind[- ]blowing\b", r"\bguaranteed\b", r"\brisk[- ]free\b",
        r"\bget rich\b")
NUMBERISH = re.compile(r"\d|\b(hundred|thousand|million|billion|percent|cent|mille|million)s?\b", re.I)


def words(text):
    return len(re.findall(r"[\w'’-]+", text))


def estimate_seconds(scene, lang="en", cfg=None):
    cfg = cfg or load_config()
    wpm = cfg["voice"]["words_per_minute"].get(lang, 150)
    return max(scene.get("min_seconds", 0.0), words(scene.get("narration", "")) / wpm * 60.0 + 0.35)


def validate(s, timings=None, cfg=None):
    """-> (errors, warnings). timings: {scene id: seconds} from the voice, else estimated from words."""
    cfg = cfg or load_config()
    E, W = [], []
    for k in ("title", "category", "format", "scenes", "sources", "description"):
        if not s.get(k):
            E.append("missing %r" % k)
    if E:
        return E, W
    if s["category"] not in ("history", "finance"):
        E.append("category must be history or finance")
    if s["format"] not in cfg["durations"]:
        E.append("format must be one of %s" % ", ".join(cfg["durations"]))
    lang = s.get("language", "en")
    src, claims = s.get("sources", {}), s.get("claims", {})
    for sid, so in src.items():
        if not str(so.get("url", "")).startswith(("http://", "https://")):
            E.append("source %s has no web address" % sid)
        for k in ("title", "publisher", "accessed"):
            if not so.get(k):
                E.append("source %s: missing %s" % (sid, k))
    for cid, c in claims.items():
        if not c.get("sources"):
            E.append("claim %s has no source" % cid)
        for sid in c.get("sources", []):
            if sid not in src:
                E.append("claim %s: unknown source %s" % (cid, sid))
        if c.get("kind") not in ("fact", "figure", "interpretation"):
            E.append("claim %s: kind must be fact, figure or interpretation" % cid)
    for k, calc in s.get("calcs", {}).items():
        try:
            finance.run(calc)
        except Exception as e:  # noqa: BLE001
            E.append("calc %s: %s" % (k, e))
    if s.get("calcs") and not s.get("assumptions"):
        E.append("this script calculates money amounts but lists no assumptions")
    for c in s.get("contested", []):
        if not c.get("sources"):
            E.append("contested point %r has no sources" % c.get("point", "")[:40])

    ids, t, last_ret, used_claims = set(), 0.0, None, set()
    scenes = s["scenes"]
    for i, sc in enumerate(scenes):
        sid = sc.get("id") or "#%d" % i
        if sid in ids:
            E.append("two scenes are called %s" % sid)
        ids.add(sid)
        if sc.get("section") not in SECTIONS:
            E.append("%s: section must be one of %s" % (sid, ", ".join(SECTIONS)))
        nar = sc.get("narration", "").strip()
        v = sc.get("visual") or {}
        for fx in sc.get("sfx", []):
            if not os.path.exists(os.path.join(SFX_DIR, "%s.wav" % fx[0])):
                E.append("%s: no sound called %r in assets/sfx" % (sid, fx[0]))
        if v.get("type") not in VISUALS:
            E.append("%s: visual type must be one of %s" % (sid, ", ".join(VISUALS)))
        for c in sc.get("claims", []):
            if c not in claims:
                E.append("%s: unknown claim %s" % (sid, c))
            used_claims.add(c)
        for n in sc.get("numbers", []):
            if n.get("calc") not in s.get("calcs", {}):
                E.append("%s: number %r is linked to an unknown calc" % (sid, n.get("say")))
                continue
            ok, value, said = finance.check_number(n, s["calcs"])
            if not ok:
                E.append("%s: says %s but the calculation gives %s" % (sid, n["say"], "{:,.2f}".format(value)))
        shown = " ".join((sc.get("text") or {}).get("lines", [])) + " " + json_text(v)
        if NUMBERISH.search(nar + " " + shown) and not sc.get("claims") and not sc.get("numbers"):
            E.append("%s: has a number or date but no claim or calc behind it" % sid)
        calcs = s.get("calcs", {})
        shown_nums = ([dict(say=v["value"], calc=v["calc"], round=v.get("round", 1))] if v.get("calc") and v.get("value") else [])
        shown_nums += [dict(say=it["say"], calc=it["calc"], round=it.get("round", 1))
                       for it in v.get("items", []) + v.get("parts", []) if isinstance(it, dict) and it.get("say") and it.get("calc")]
        for n in shown_nums:
            if n["calc"] not in calcs:
                E.append("%s: the visual uses an unknown calc %s" % (sid, n["calc"]))
                continue
            ok, value, said = finance.check_number(n, calcs)
            if not ok:
                E.append("%s: the picture shows %s but the calculation gives %s" % (sid, n["say"], "{:,.2f}".format(value)))
        uses_calc = v.get("calc") or any(isinstance(it, dict) and it.get("calc") for it in v.get("items", []) + v.get("parts", []))
        if v.get("type") in ("chart", "stat", "timeline", "map") and not (sc.get("claims") or sc.get("numbers") or uses_calc):
            E.append("%s: a %s shows facts or numbers: list the claims (or calcs) behind it" % (sid, v["type"]))
        if v.get("type") == "quote":
            q = [claims[c] for c in sc.get("claims", []) if c in claims and claims[c].get("quote")]
            if not q:
                E.append("%s: a quote scene needs a claim with the exact quote and its source" % sid)
        if v.get("type") == "document" and not (v.get("asset") or "").strip():
            E.append("%s: a document scene must show a real archival document (asset), never a made-up one" % sid)
        for pat in HYPE:
            if re.search(pat, nar, re.I):
                W.append("%s: hype wording %r: say it plainly" % (sid, re.search(pat, nar, re.I).group(0)))
        dur = (timings or {}).get(sid) or estimate_seconds(sc, lang, cfg)
        if sc.get("retention"):
            if last_ret is not None and t - last_ret < cfg["checks"]["min_retention_gap"]:
                W.append("%s: retention beats very close together (%.0f s)" % (sid, t - last_ret))
            last_ret = t
        elif sc.get("section") not in ("hook", "conclusion"):
            gap = t + dur - (last_ret if last_ret is not None else 0.0)
            if gap > cfg["checks"]["max_retention_gap"] + 5 and s["format"] != "short":
                W.append("%s: about %.0f s without a retention beat (aim for one every 20-40 s)" % (sid, gap))
                last_ret = t
        t += dur
    first = " ".join(sc.get("narration", "") for sc in scenes[:1]).lower()
    for pat in BANNED_OPENINGS:
        if re.search(pat, first, re.I):
            E.append("the opening uses %r: start with the hook instead" % re.search(pat, first, re.I).group(0))
    hook = sum((timings or {}).get(sc["id"]) or estimate_seconds(sc, lang, cfg) for sc in scenes
               if sc.get("section") == "hook")
    if not any(sc.get("section") == "hook" for sc in scenes):
        E.append("no hook scene")
    elif scenes[0].get("section") != "hook":
        E.append("the video must start with the hook")
    elif hook > cfg["checks"]["hook_seconds"] + 2:
        W.append("the hook runs about %.0f s (aim for 10 s or less)" % hook)
    if scenes[-1].get("section") != "conclusion":
        E.append("the video must end with a conclusion scene")
    lo, hi = cfg["durations"][s["format"]]
    if not lo * 0.9 <= t <= hi * 1.1:
        (E if s["format"] == "short" and t > 61 else W).append(
            "about %.0f s long; a %s is %d-%d s" % (t, s["format"], lo, hi))
    for cid in set(claims) - used_claims:
        W.append("claim %s is never used by a scene" % cid)
    th = s.get("thumbnail") or {}
    if th.get("scene") and th["scene"] not in ids:
        E.append("thumbnail: unknown scene %s" % th["scene"])
    return E, W


def json_text(v):
    """The words a visual will show on screen (labels, values, quotes)."""
    out = []

    def walk(x, key=""):
        if isinstance(x, dict):
            for k, y in x.items():
                if k in ("label", "labels", "text", "title", "value", "caption", "name", "events", "items", "lines"):
                    walk(y, k)
                elif isinstance(y, (dict, list)):
                    walk(y, k)
        elif isinstance(x, list):
            for y in x:
                walk(y, key)
        elif isinstance(x, str) and key:
            out.append(x)
    walk(v)
    return " ".join(out)


def total_seconds(s, timings=None, cfg=None):
    return sum((timings or {}).get(sc["id"]) or estimate_seconds(sc, s.get("language", "en"), cfg) for sc in s["scenes"])
