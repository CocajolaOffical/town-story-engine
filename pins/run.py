"""One command for a pinned-keyframe video (2D characters, 3D camera). Run from the project folder.

    python pins/run.py new <name> --text "the whole narration"   start pins/clips/<name>/ (script.txt + shots.json)
    python pins/run.py check <name>      camera rules + cost estimate (free)
    python pins/run.py sheets <name>     character sheets                      (paid, Kie.ai: Nano Banana 2.1)
    python pins/run.py pins <name>       the pins (keyframes)                  (paid, Kie.ai: Nano Banana 2.1)
    python pins/run.py review <name>     review.jpg: all sheets + pins on one picture, to look at
    python pins/run.py voice <name>      narration + word timings + one voice piece per clip (free voice by default)
    python pins/run.py clips <name>      one video per camera move             (paid, Kie.ai: MiniMax H3)
    python pins/run.py retime <name>     pins land on their exact seconds (real frames only, no blending)
    python pins/run.py measure <name>    sharpness / motion / blending / pin timing -> PASS or FAIL
    python pins/run.py final <name>      clips + yellow word captions + voice -> pins/clips/<name>/out.mp4
    python pins/run.py all <name>        check, sheets, pins, (review stop if "review": true), voice, clips,
                                         retime, measure, final
    python pins/run.py cost <name>       what has been spent so far (cost.json)

Needs KIE_API_KEY in keys.env for the paid steps. Every paid job is checked against "max_usd" in shots.json first.
The method and its rules: pins/README.md and the docstring of pins/plan_shots.py.
"""
import argparse
import glob
import json
import os
import subprocess
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(HERE)
sys.path.insert(0, HERE)
import plan_shots as P  # noqa: E402

CLIPS = os.path.join(HERE, "clips")


def clip_dir(name):
    return os.path.join(CLIPS, name)


def plan_of(d):
    p = os.path.join(d, "shots.json")
    if not os.path.exists(p):
        sys.exit("no %s: run  python pins/run.py new <name> --text \"...\"" % os.path.relpath(p))
    return P.load(p)


def cmd_new(a):
    d = clip_dir(a.name)
    if os.path.exists(os.path.join(d, "shots.json")):
        sys.exit("%s already exists" % os.path.relpath(d))
    os.makedirs(d, exist_ok=True)
    text = a.text or ""
    open(os.path.join(d, "script.txt"), "w", encoding="utf8").write(text)
    starter = {
        "title": a.name.replace("_", " ").title(),
        "style": "flat 2D comic-book illustration, bold clean black ink outlines, flat colours with soft cel shading, "
                 "expressive faces, painterly backgrounds with real depth",
        "aspect": "9:16", "resolution": "768P", "fps": 24, "max_usd": 5, "review": False,
        "characters": {},
        "clips": [{"id": "c1", "seconds": 8, "move": "", "line": text, "action": False, "lipsync": False,
                   "pins": []}],
    }
    json.dump(starter, open(os.path.join(d, "shots.json"), "w", encoding="utf8"), indent=1)
    print("started %s: now write the clips and pins in shots.json (format: pins/plan_shots.py)" % os.path.relpath(d))


def cmd_check(a):
    d = clip_dir(a.name)
    err, warn = P.check(plan_of(d))
    for w in warn:
        print("  [warn] " + w)
    for e in err:
        print("  [FIX]  " + e)
    if err:
        sys.exit(1)
    est = P.estimate(plan_of(d))
    lim = plan_of(d).get("max_usd", 5)
    print("  OK. %d s of video. Estimated cost $%.2f (sheets $%.2f, pins $%.2f, clips $%.2f). Limit $%.2f."
          % (est["seconds"], est["total"], est["sheets"], est["pins"], est["clips"], lim))
    if est["total"] > lim:
        sys.exit("  the estimate is over the limit: raise max_usd in shots.json or make the video shorter")


def cmd_sheets(a):
    from generate import sheets
    sheets(clip_dir(a.name))


def cmd_pins(a):
    from generate import pins
    pins(clip_dir(a.name))


def cmd_review(a):
    from PIL import Image, ImageDraw
    d = clip_dir(a.name)
    plan = plan_of(d)
    from generate import pin_path
    tiles = [(os.path.join(d, "chars", n + ".png"), "sheet: " + n) for n in plan["characters"]]
    for c in plan["clips"]:
        for i, p in enumerate(sorted(c["pins"], key=lambda p: p["t"])):
            tiles.append((pin_path(d, c, i), "%s %.1fs %s" % (c["id"], p["t"], p["angle"])))
    h, cols = 480, 6
    ims = []
    for path, label in tiles:
        im = Image.open(path).convert("RGB") if os.path.exists(path) else Image.new("RGB", (270, 480), (60, 0, 0))
        im = im.resize((int(im.width * h / im.height), h))
        bar = Image.new("RGB", (im.width, 28), (0, 0, 0))
        ImageDraw.Draw(bar).text((6, 6), label, fill=(255, 214, 0))
        full = Image.new("RGB", (im.width, h + 28))
        full.paste(bar, (0, 0))
        full.paste(im, (0, 28))
        ims.append(full)
    rows = [ims[i:i + cols] for i in range(0, len(ims), cols)]
    W = max(sum(i.width for i in r) for r in rows)
    sheet = Image.new("RGB", (W, len(rows) * (h + 28)), (20, 20, 20))
    for y, r in enumerate(rows):
        x = 0
        for im in r:
            sheet.paste(im, (x, y * (h + 28)))
            x += im.width
    out = os.path.join(d, "review.jpg")
    sheet.save(out, quality=88)
    print("  review picture -> " + os.path.relpath(out))


def cmd_voice(a):
    """Voice for the whole script, stretched to the video's length, word timings, then one piece per clip."""
    d = clip_dir(a.name)
    plan = plan_of(d)
    text = " ".join(c.get("line", "").strip() for c in plan["clips"]).strip()
    if not text:
        sys.exit("no narration: write a 'line' for each clip in shots.json")
    open(os.path.join(d, "script.txt"), "w", encoding="utf8").write(text)
    sys.path.insert(0, os.path.join(ROOT, "audio_tools"))
    for f in glob.glob(os.path.join(d, "audio", "vo_raw.*")):
        if os.path.getsize(f) == 0:            # a failed voice attempt can leave an empty file behind
            os.remove(f)
    have = glob.glob(os.path.join(d, "audio", "vo_raw.*"))
    if not have or a.redo:
        import make_voice
        make_voice.make(d)
    total = sum(c["seconds"] for c in plan["clips"])
    subprocess.run([sys.executable, os.path.join(ROOT, "bounce", "tools", "vo_prep.py"), d,
                    os.path.join(d, "script.txt"), str(total - 0.3)], check=True)
    t = 0.0
    for c in plan["clips"]:                     # voice piece per clip (audio reference for lip sync: 2-15 s)
        subprocess.run(["ffmpeg", "-v", "error", "-y", "-ss", "%.3f" % t, "-t", str(c["seconds"]),
                        "-i", os.path.join(d, "audio", "vo.wav"), os.path.join(d, "audio", c["id"] + ".wav")],
                       check=True)
        t += c["seconds"]
    print("  voice ready (%d s). You can't skip listening to it: Claude cannot hear audio." % total)


def cmd_clips(a):
    from generate import clips
    clips(clip_dir(a.name))


def _py(script, d):
    return subprocess.run([sys.executable, os.path.join(HERE, script), d]).returncode


def cmd_retime(a):
    if _py("retime.py", clip_dir(a.name)):
        sys.exit(1)


def cmd_measure(a):
    if _py("measure.py", clip_dir(a.name)):
        sys.exit("  measure found problems (see FAIL lines). Fix them before posting.")


def cmd_final(a):
    from assemble import assemble
    assemble(clip_dir(a.name), raw=a.raw)


def cmd_cost(a):
    p = os.path.join(clip_dir(a.name), "cost.json")
    if not os.path.exists(p):
        print("  nothing spent yet")
        return
    b = json.load(open(p))
    for j in b["jobs"]:
        print("  %-14s %-32s %s  $%.3f%s" % (j.get("label", ""), j.get("model", ""), j.get("state", ""),
                                            j.get("usd", j.get("est_usd", 0)), "" if "usd" in j else " (estimate)"))
    print("  total $%.2f" % b.get("total_usd", 0))


def cmd_all(a):
    cmd_check(a)
    cmd_sheets(a)
    cmd_pins(a)
    cmd_review(a)
    if plan_of(clip_dir(a.name)).get("review"):
        print("  stopped for review: look at review.jpg, then run  python pins/run.py all %s --go" % a.name)
        if not a.go:
            return
    cmd_voice(a)
    cmd_clips(a)
    cmd_retime(a)
    cmd_measure(a)
    cmd_final(a)


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    sub = ap.add_subparsers(dest="cmd", required=True)
    for name in ("new", "check", "sheets", "pins", "review", "voice", "clips", "retime", "measure", "final", "all",
                 "cost"):
        s = sub.add_parser(name)
        s.add_argument("name")
        if name == "new":
            s.add_argument("--text", default="")
        if name in ("voice", "all"):
            s.add_argument("--redo", action="store_true", help="make a new voice even if one exists")
        if name in ("final", "all"):
            s.add_argument("--raw", action="store_true", help="use clips that were not retimed (quick look only)")
        if name == "all":
            s.add_argument("--go", action="store_true", help="carry on after the review stop")
    a = ap.parse_args()
    from kie import KieError
    try:
        globals()["cmd_" + a.cmd](a)
    except (KieError, RuntimeError) as e:           # plain one-line message, no traceback
        sys.exit("  stopped: %s" % e)


if __name__ == "__main__":
    main()
