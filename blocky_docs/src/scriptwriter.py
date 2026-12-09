"""Documentary script engine: structure rules, timing estimates and a starting skeleton for a new topic.

Writing and research are done by Claude (in a Claude Code session) into script.json; this module enforces the
structure so every script is built the same way:

  sections, in order:  hook -> context -> investigation -> climax -> ending
  hook        <= writing.hook_max_seconds, no banned opening ("welcome back"...), something moves at once
  each scene  one idea, <= writing.max_words_per_scene words, a camera, an environment, claims (research.py)
  facts vs hypotheses: claims are typed (fact / interpretation / estimate / quote); interpretations must be
              worded as such; quotes only with a quote claim and an on-screen attribution
  durations   estimated from words per minute until the narration exists, then taken from the audio

    python blocky_docs/src/scriptwriter.py new "<topic>" --duration 60 [--project slug]   -> skeleton
    python blocky_docs/src/scriptwriter.py check <script.json>                            -> structure + research
"""
import os
import re
import sys

from common import Stop, load_config, project_dirs, read_json, write_json
import research

SECTION_ORDER = ["hook", "context", "investigation", "climax", "ending"]


def slug(text):
    return re.sub(r"[^a-z0-9]+", "_", text.lower()).strip("_")[:48] or "untitled"


def words(text):
    return len(re.findall(r"[\w’'-]+", text or ""))


def estimate_seconds(sc, cfg):
    if sc.get("seconds"):
        return float(sc["seconds"])
    wpm = cfg["writing"]["words_per_minute"]
    v = cfg["voice"]
    return words(sc.get("narration")) / wpm * 60.0 / v.get("speed", 1.0) + v["lead_in"] + v["tail"]


def check(script, script_dir, cfg=None):
    cfg = cfg or load_config()
    probs = []
    sc_list = script.get("scenes", [])
    if not sc_list:
        return [("error", "the script has no scenes")]
    for k in ("title", "topic", "category", "language", "target_seconds"):
        if not script.get(k):
            probs.append(("error", "script is missing %r" % k))
    ids = [s.get("id") for s in sc_list]
    if len(set(ids)) != len(ids) or None in ids:
        probs.append(("error", "every scene needs a unique id"))
    last = -1
    for s in sc_list:
        sec = s.get("section")
        if sec not in SECTION_ORDER:
            probs.append(("error", "%s: section must be one of %s" % (s.get("id"), ", ".join(SECTION_ORDER))))
            continue
        i = SECTION_ORDER.index(sec)
        if i < last:
            probs.append(("error", "%s: section %r comes after %r (order: %s)" % (s["id"], sec, SECTION_ORDER[last],
                                                                              " > ".join(SECTION_ORDER))))
        last = max(last, i)
        n = words(s.get("narration"))
        if n > cfg["writing"]["max_words_per_scene"]:
            probs.append(("warning", "%s: %d words; split it (max %d per scene keeps cuts frequent)"
                          % (s["id"], n, cfg["writing"]["max_words_per_scene"])))
        for k in ("environment", "camera"):
            if not s.get(k):
                probs.append(("error", "%s: no %s" % (s["id"], k)))
    present = [s.get("section") for s in sc_list]
    for sec in SECTION_ORDER:
        if sec not in present:
            probs.append(("error", "no %s section" % sec))
    hook = [s for s in sc_list if s.get("section") == "hook"]
    if hook:
        hs = sum(estimate_seconds(s, cfg) for s in hook)
        if hs > cfg["writing"]["hook_max_seconds"]:
            probs.append(("warning", "the hook runs about %.0f s (aim for <= %d)" % (hs, cfg["writing"]["hook_max_seconds"])))
        first = (hook[0].get("narration") or "").lower()
        for b in cfg["writing"]["banned_openings"]:
            if first.startswith(b):
                probs.append(("error", "the hook opens with %r: start with the story instead" % b))
    total = sum(estimate_seconds(s, cfg) for s in sc_list)
    fmt = script.get("format", "standard")
    lo, hi = cfg["durations"].get(fmt, [0, 1e9])
    if not lo * 0.85 <= total <= hi * 1.15:
        probs.append(("warning", "estimated length %.0f s is outside the %s range %d-%d s" % (total, fmt, lo, hi)))
    probs += research.check(script, script_dir)
    return probs


def durations_table(script, cfg=None):
    cfg = cfg or load_config()
    rows, t = [], 0.0
    for s in script["scenes"]:
        d = estimate_seconds(s, cfg)
        rows.append((s["id"], s.get("section"), words(s.get("narration")), round(d, 1), round(t, 1)))
        t += d
    return rows, round(t, 1)


def new(topic, duration=60, language="en", project=None, category="history"):
    """Write a skeleton script (five sections, placeholders) for Claude to research and fill in."""
    project = project or slug(topic)
    d = project_dirs(project)
    path = os.path.join(d["scripts"], "script.json")
    if os.path.exists(path):
        raise Stop("%s already exists: edit it, or choose another --project name" % path)
    fmt = "proof" if duration <= 90 else ("standard" if duration <= 720 else "documentary")
    n = max(5, int(duration / 9))
    per = {"hook": 1, "context": max(1, n // 5), "investigation": max(1, n * 2 // 5), "climax": max(1, n // 5)}
    per["ending"] = max(1, n - sum(per.values()))
    scenes, k = [], 1
    for sec in SECTION_ORDER:
        for _ in range(per[sec]):
            scenes.append({"id": "s%02d" % k, "section": sec, "narration": "", "claims": [],
                           "environment": {"id": "", "variant": ""}, "characters": [], "camera": {"preset": "wide"},
                           "sfx": [], "text": [], "transition": "crossfade"})
            k += 1
    write_json(path, {"title": "", "topic": topic, "category": category, "language": language, "format": fmt,
                      "target_seconds": duration, "sources": [], "claims": [], "contested": [], "scenes": scenes})
    os.makedirs(os.path.join(d["scripts"], "research"), exist_ok=True)
    return path


if __name__ == "__main__":
    a = sys.argv[1:]
    if a[:1] == ["new"]:
        dur = int(a[a.index("--duration") + 1]) if "--duration" in a else 60
        proj = a[a.index("--project") + 1] if "--project" in a else None
        print(new(a[1], dur, project=proj))
    elif a[:1] == ["check"]:
        s = read_json(a[1])
        pr = check(s, os.path.dirname(os.path.abspath(a[1])))
        print(research.report(pr))
        rows, tot = durations_table(s)
        for r in rows:
            print("  %-5s %-13s %3d words  ~%5.1f s  (starts %5.1f s)" % r)
        print("  estimated total: %.1f s" % tot)
        sys.exit(1 if any(l == "error" for l, m in pr) else 0)
    else:
        print(__doc__)
