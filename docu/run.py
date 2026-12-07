"""The documentary command. A project is a folder with a script.json (see docu/script.py for the format).

    python docu/run.py new "Compound interest" --category finance --format standard   start a project
    python docu/run.py check <project>        script rules, sources, quotes, maths (nothing renders until it passes)
    python docu/run.py voice <project>        narration per scene + word timings
    python docu/run.py assets <project>       pictures/footage with licences checked (--refresh to search again)
    python docu/run.py render <project>       the video (--preview: half size, 15 fps, quick)
    python docu/run.py package <project>      YouTube title, description, tags, pinned comment, thumbnail
    python docu/run.py qc <project>           final checks on the files
    python docu/run.py all <project>          check -> voice -> assets -> render -> package -> qc
    python docu/run.py translate <project> fr make script.fr.json to translate (then: all <project> --lang fr)

<project> is a folder path, or a name in docu/projects/ or docu/samples/. Nothing is ever uploaded.
"""
import argparse
import datetime
import os
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)

from common import Stop, load_config, project_dir, read_json, slugify, write_json  # noqa: E402


def find(name):
    for p in (name, project_dir(name), os.path.join(HERE, "samples", name)):
        if os.path.isdir(p) and os.path.exists(os.path.join(p, "script.json")):
            return os.path.abspath(p)
    raise Stop("no project %r (looked in docu/projects/ and docu/samples/)" % name)


def load(proj, lang=None):
    base = read_json(os.path.join(proj, "script.json"))
    lang = lang or base.get("language", "en")
    if lang != base.get("language", "en"):
        p = os.path.join(proj, "script.%s.json" % lang)
        if not os.path.exists(p):
            raise Stop("no %s script yet: run  python docu/run.py translate %s %s" % (lang, os.path.basename(proj), lang))
        return read_json(p), lang
    return base, lang


def say(title, E, W):
    print("\n" + title)
    for w in W:
        print("  warning:", w)
    for e in E:
        print("  PROBLEM:", e)
    if not E and not W:
        print("  all good")


def cmd_new(a):
    cfg = load_config()
    slug = slugify(a.topic)
    proj = project_dir(slug)
    if os.path.exists(os.path.join(proj, "script.json")):
        raise Stop("%s already exists" % proj)
    os.makedirs(os.path.join(proj, "research"), exist_ok=True)
    today = datetime.date.today().isoformat()
    write_json({
        "title": a.topic, "alt_titles": [], "category": a.category or cfg["category"], "format": a.format or cfg["format"],
        "language": a.lang or cfg["language"], "description": "", "tags": [], "pinned_comment": "",
        "thumbnail": {"scene": "s01", "text": "", "sub": ""},
        "sources": {}, "claims": {}, "contested": [], "assumptions": [], "calcs": {},
        "scenes": [{"id": "s01", "section": "hook", "narration": "", "claims": [],
                    "visual": {"type": "title", "title": a.topic}}],
        "_todo": "Research (save page text in research/<source id>.txt), then write the scenes. Format: docu/script.py. "
                 "Created %s." % today}, os.path.join(proj, "script.json"))
    print("project made:", proj)
    print("next: research and write script.json (Claude does this), then  python docu/run.py all", slug)


def cmd_check(a, s=None, lang=None, online=True):
    import research
    import script
    import voice
    proj = find(a.project)
    s, lang = (s, lang) if s else load(proj, a.lang)
    cfg = load_config()
    tim = voice.timings(s, proj, lang)
    E, W = script.validate(s, tim if all(tim.values()) else None, cfg)
    if not E:
        e2, w2, rep = research.check(s, proj, online=online and not getattr(a, "offline", False), cfg=cfg)
        E, W = E + e2, W + w2
        for sid, st in rep.items():
            print("  source %-14s %s" % (sid, st))
    say("script check (%s, %s, about %.0f s)" % (os.path.basename(proj), lang, script.total_seconds(s, tim if all(tim.values()) else None, cfg)), E, W)
    if E:
        raise Stop("fix the problems above, then run check again")
    return proj, s, lang


def cmd_voice(a):
    import voice
    proj = find(a.project)
    s, lang = load(proj, a.lang)
    t = voice.record(s, proj, lang, force=a.force)
    print("voice: %d scenes, %.1f s of narration" % (len(t), sum(t.values())))


def cmd_assets(a):
    import assets
    proj = find(a.project)
    s, lang = load(proj, a.lang)
    A, W = assets.fetch(s, proj, refresh=a.refresh)
    say("assets: %d" % len(A), [], W)


def _assets(proj):
    return read_json(os.path.join(proj, "assets.json"), {}) or {}


def cmd_render(a):
    import edit
    proj = find(a.project)
    s, lang = load(proj, a.lang)
    out, music = edit.render(s, proj, lang, _assets(proj), preview=a.preview)
    print("video:", out)
    print("music:", music)


def cmd_package(a):
    import package
    proj = find(a.project)
    s, lang = load(proj, a.lang)
    info, W = package.package(s, proj, lang, _assets(proj))
    say("package: %s" % os.path.join(proj, lang, "youtube.txt"), [], W)


def cmd_qc(a):
    import qc
    proj = find(a.project)
    s, lang = load(proj, a.lang)
    r = qc.run(s, proj, lang, _assets(proj))
    for p in r["passed"]:
        print("  ok:", p)
    say("qc: %s" % os.path.join(proj, lang, "qc.json"), r["errors"], r["warnings"])
    if r["errors"]:
        raise Stop("the video did not pass its checks: fix the problems above before publishing")


def cmd_all(a):
    print("1/6 check")
    cmd_check(a)
    print("\n2/6 voice")
    cmd_voice(a)
    print("\n   check again with the real voice timings")
    proj = find(a.project)
    s, lang = load(proj, a.lang)
    cmd_check(a, s, lang, online=False)
    print("\n3/6 assets")
    cmd_assets(a)
    print("\n4/6 render")
    cmd_render(a)
    print("\n5/6 package")
    cmd_package(a)
    print("\n6/6 qc")
    cmd_qc(a)
    print("\ndone. Review the video, youtube.txt and qc.json before you publish (publishing is manual).")


def cmd_translate(a):
    proj = find(a.project)
    base = read_json(os.path.join(proj, "script.json"))
    dst = os.path.join(proj, "script.%s.json" % a.to)
    if os.path.exists(dst):
        raise Stop("%s already exists (edit it, or delete it to start again)" % dst)
    tr = dict(base, language=a.to, _todo="Translate title, alt_titles, description, tags, pinned_comment, "
              "thumbnail text, every scene's narration and text lines, and labels shown in visuals. Keep ids, "
              "sources, claims (quotes stay in their original language), calcs and numbers' values; rewrite each "
              "number's \"say\" the way it is written in %s." % a.to)
    write_json(tr, dst)
    print("made %s: translate it (Claude does this), then  python docu/run.py all %s --lang %s"
          % (dst, os.path.basename(proj), a.to))


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    sub = ap.add_subparsers(dest="cmd", required=True)
    p = sub.add_parser("new")
    p.add_argument("topic")
    p.add_argument("--category", choices=["history", "finance"])
    p.add_argument("--format", choices=["short", "standard", "documentary"])
    p.add_argument("--lang", choices=["en", "fr"])
    for name in ("check", "voice", "assets", "render", "package", "qc", "all"):
        p = sub.add_parser(name)
        p.add_argument("project")
        p.add_argument("--lang", choices=["en", "fr"])
        if name in ("voice", "all"):
            p.add_argument("--force", action="store_true", help="record every scene again")
        if name in ("assets", "all"):
            p.add_argument("--refresh", action="store_true", help="search for pictures again")
        if name in ("render", "all"):
            p.add_argument("--preview", action="store_true", help="half size, 15 fps")
        if name in ("check",):
            p.add_argument("--offline", action="store_true", help="don't open the source links")
    p = sub.add_parser("translate")
    p.add_argument("project")
    p.add_argument("to", choices=["fr", "en"])
    a = ap.parse_args()
    try:
        globals()["cmd_" + a.cmd](a)
    except Stop as e:
        print("\nstopped:", e)
        sys.exit(1)
    except KeyboardInterrupt:
        sys.exit(130)


if __name__ == "__main__":
    main()
