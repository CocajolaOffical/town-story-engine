"""Put it together (tutorial step 5): clips in order -> 1080x1920 -> yellow captions timed word by word -> voice
-> <clip dir>/out.mp4.

    python pins/assemble.py <clip dir> [--raw]        --raw uses the un-retimed clips (only for a quick look)

Captions reuse the engine's caption drawing (bounce/tools/post.py) with a yellow version of its one-word "word"
style. Word times come from timings.json, made by `pins/run.py voice` (bounce/tools/vo_prep.py).
"""
import glob
import json
import os
import shutil
import subprocess
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(HERE)
sys.path.insert(0, HERE)
sys.path.insert(0, os.path.join(ROOT, "bounce", "tools"))
import plan_shots as P  # noqa: E402
import post  # noqa: E402

YELLOW = (255, 214, 0)
post.STYLES["pin_word"] = dict(post.STYLES["word"], color=YELLOW)
W, H = 1080, 1920


def word_captions(timings, max_hold=0.8):
    words, times = timings["words"], timings["times"]
    caps = []
    for i, (w, (t0, t1)) in enumerate(zip(words, times)):
        end = times[i + 1][0] if i + 1 < len(words) else t1 + 0.3
        caps.append((t0, min(end, t0 + max(max_hold, t1 - t0)), w, "pin_word"))
    return caps


def assemble(d, raw=False, say=print):
    plan = P.load(os.path.join(d, "shots.json"))
    fps = plan.get("fps", 24)
    vids = [os.path.join(d, "clips", c["id"] + ("_raw" if raw else "") + ".mp4") for c in plan["clips"]]
    for v in vids:
        if not os.path.exists(v):
            raise RuntimeError("missing %s (run the clips%s step first)" % (os.path.relpath(v),
                                                                             "" if raw else " and retime"))
    fdir = os.path.join(d, "frames")
    shutil.rmtree(fdir, ignore_errors=True)
    os.makedirs(fdir)
    lst = os.path.join(d, "concat.txt")
    open(lst, "w").write("".join("file '%s'\n" % os.path.abspath(v).replace("'", "'\\''") for v in vids))
    say("  joining %d clips and sizing to %dx%d" % (len(vids), W, H))
    subprocess.run(["ffmpeg", "-v", "error", "-y", "-f", "concat", "-safe", "0", "-i", lst, "-vf",
                    "fps=%s,scale=%d:%d:force_original_aspect_ratio=increase:flags=lanczos,crop=%d:%d"
                    % (fps, W, H, W, H), os.path.join(fdir, "%04d.png")], check=True)
    tpath = os.path.join(d, "timings.json")
    if os.path.exists(tpath):
        say("  drawing yellow word-by-word captions")
        post.captions(fdir, {"captions": word_captions(json.load(open(tpath, encoding="utf8"))), "fps": fps})
    else:
        say("  no timings.json (no voice yet): making it without captions")
    vo = os.path.join(d, "audio", "vo.wav")
    out = os.path.join(d, "out.mp4" if not raw else "preview_raw.mp4")
    cmd = ["ffmpeg", "-v", "error", "-y", "-framerate", str(fps), "-i", os.path.join(fdir, "%04d.png")]
    if os.path.exists(vo):
        cmd += ["-i", vo, "-af", "apad", "-c:a", "aac", "-b:a", "192k", "-shortest"]   # silence after the voice,
                                                                                       # the picture sets the length
    cmd += ["-c:v", "libx264", "-pix_fmt", "yuv420p", "-crf", "17", "-preset", "medium", "-movflags", "+faststart",
            out]
    subprocess.run(cmd, check=True)
    sheets = os.path.join(d, "sheets")                            # contact sheets to look at (one per 2 s)
    shutil.rmtree(sheets, ignore_errors=True)
    os.makedirs(sheets)
    post.sheet(fdir, sheets, fps, per=2 * fps, cols=8, w=135)
    shutil.rmtree(fdir, ignore_errors=True)
    os.remove(lst)
    say("  done -> " + os.path.relpath(out))
    return out


if __name__ == "__main__":
    if len(sys.argv) < 2:
        sys.exit(__doc__)
    assemble(sys.argv[1], raw="--raw" in sys.argv)
