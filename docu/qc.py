"""Final checks on the finished files -> <project>/<lang>/qc.json. Errors must be fixed before publishing.

Video: size, frame rate, codecs, length, black stretches, frozen picture. Audio: loudness and peaks.
Subtitles: inside the video, in order, no overlaps, on speech. Thumbnail: 1280x720, under 2 MB.
Assets: licence allowed, credited in the description. Script: checked again with the real voice timings.
Finance data: warns when docu/data/canada.json was checked more than a year ago.
"""
import datetime
import json
import os
import re
import subprocess

import numpy as np
import soundfile as sf

import finance
import script as script_mod
import voice
from common import ffprobe, load_config, read_json, size_for, write_json


def _ff(args):
    return subprocess.run(["ffmpeg", "-hide_banner", "-nostats"] + args, capture_output=True, text=True).stderr


def loudness(path):
    txt = _ff(["-i", path, "-vn", "-af", "loudnorm=print_format=json", "-f", "null", "-"])
    m = json.loads(txt[txt.rindex("{"):txt.rindex("}") + 1])
    return float(m["input_i"]), float(m["input_tp"])


def black(path):
    txt = _ff(["-i", path, "-an", "-vf", "blackdetect=d=0.5:pix_th=0.06", "-f", "null", "-"])
    return [(float(a), float(b)) for a, b in re.findall(r"black_start:([\d.]+) black_end:([\d.]+)", txt)]


def frozen(path, sec=6):
    txt = _ff(["-i", path, "-an", "-vf", "freezedetect=n=0.0008:d=%d" % sec, "-f", "null", "-"])
    return re.findall(r"freeze_start: ([\d.]+)", txt)


def parse_srt(path):
    cues = []
    for block in open(path, encoding="utf8").read().strip().split("\n\n"):
        lines = block.splitlines()
        if len(lines) >= 2 and "-->" in lines[1]:
            a, b = [x.strip() for x in lines[1].split("-->")]
            ts = lambda x: sum(float(p) * m for p, m in zip(x.replace(",", ".").split(":"), (3600, 60, 1)))  # noqa
            cues.append((ts(a), ts(b), " ".join(lines[2:])))
    return cues


def run(s, proj, lang, assets, cfg=None):
    cfg = cfg or load_config()
    d = os.path.join(proj, lang)
    tl = read_json(os.path.join(d, "timeline.json"))
    E, W, ok = [], [], []
    if not tl:
        return {"errors": ["no render found"], "warnings": [], "passed": []}
    video = os.path.join(d, tl["video"])
    if not os.path.exists(video):
        E.append("video file missing: %s" % video)
        return _save(d, E, W, ok)
    info = ffprobe(video)
    vs = [x for x in info["streams"] if x["codec_type"] == "video"]
    au = [x for x in info["streams"] if x["codec_type"] == "audio"]
    want = size_for(s["format"], cfg)
    if not vs:
        E.append("no picture in the video")
    else:
        v = vs[0]
        num, den = v.get("avg_frame_rate", "0/1").split("/")
        fr = float(num) / float(den or 1)
        (ok if (v["width"], v["height"]) == tuple(want) else E).append(
            "size %dx%d (%s wanted %dx%d)" % (v["width"], v["height"], s["format"], want[0], want[1]))
        (ok if abs(fr - cfg["video"]["fps"]) < 0.1 else E).append("frame rate %.2f" % fr)
        (ok if v["codec_name"] == "h264" and v.get("pix_fmt") == "yuv420p" else E).append(
            "video codec %s / %s" % (v["codec_name"], v.get("pix_fmt")))
    if not au:
        E.append("no sound in the video")
    else:
        (ok if au[0]["codec_name"] == "aac" else E).append("audio codec %s" % au[0]["codec_name"])
    dur = float(info["format"]["duration"])
    (ok if abs(dur - tl["total"]) < 0.5 else E).append("length %.1f s (timeline %.1f s)" % (dur, tl["total"]))
    lo, hi = cfg["durations"][s["format"]]
    if not lo <= dur <= hi * 1.05:
        (E if s["format"] == "short" and dur > 60.5 else W).append("length %.0f s is outside %d-%d s for a %s"
                                                                    % (dur, lo, hi, s["format"]))
    L, TP = loudness(video)
    tl_ = cfg["loudness"]
    (ok if abs(L - tl_["lufs"]) <= 1.0 else E).append("loudness %.1f LUFS (target %.0f)" % (L, tl_["lufs"]))
    (ok if TP <= tl_["true_peak"] + 0.5 else E).append("true peak %.1f dBTP (max %.1f)" % (TP, tl_["true_peak"]))
    bl = black(video)
    (E if bl else ok).append("black stretches: %s" % (", ".join("%.1f-%.1f s" % b for b in bl) or "none"))
    fz = frozen(video)
    (W if fz else ok).append("frozen picture (6 s+): %s" % (", ".join(fz) or "none"))

    # scene voice fits its scene
    for sc in tl["scenes"]:
        j = read_json(os.path.join(d, "voice", sc["id"] + ".json"))
        if j and sc["lead"] + j["seconds"] > sc["dur"] + 0.01:
            E.append("%s: the voice runs past the end of its scene" % sc["id"])
    # subtitles
    srt = os.path.join(d, "subtitles.srt")
    if os.path.exists(srt):
        cues = parse_srt(srt)
        prob = [c for c in cues if c[0] < 0 or c[1] > dur + 0.05 or c[1] <= c[0]]
        over = [b for a, b in zip(cues, cues[1:]) if b[0] < a[1] - 0.001]
        speech = _speech_mask(s, proj, lang, tl)
        off = []
        for a, b, t in cues:
            i0, i1 = int(a * 100), max(int(a * 100) + 1, int(b * 100))
            if speech[i0:i1].mean() < 0.4:
                off.append("%.1f s %r" % (a, t[:30]))
        (E if prob else ok).append("subtitle times inside the video%s" % (": %d bad" % len(prob) if prob else ""))
        (E if over else ok).append("subtitles don't overlap%s" % (": %d overlap" % len(over) if over else ""))
        (E if len(off) > max(1, len(cues) // 20) else W if off else ok).append(
            "subtitles on speech%s" % (": off at " + "; ".join(off[:4]) if off else ""))
    else:
        E.append("no subtitles file")
    # thumbnail
    th = os.path.join(d, "thumbnail.jpg")
    if os.path.exists(th):
        from PIL import Image
        with Image.open(th) as im:
            sz = im.size
        mb = os.path.getsize(th) / 1048576
        (ok if sz == (1280, 720) and mb < 2 else E).append("thumbnail %dx%d, %.2f MB" % (sz[0], sz[1], mb))
    else:
        W.append("no thumbnail yet (run package)")
    # assets and credits
    yt = read_json(os.path.join(d, "youtube.json")) or {}
    allowed = cfg["images"]["licences_allowed"] + ["local"]
    for key, rec in assets.items():
        if rec.get("licence") not in allowed:
            E.append("%s: licence %s is not allowed" % (key, rec.get("licence_name")))
        if not os.path.exists(rec.get("path", "")):
            E.append("%s: file missing" % key)
        if yt and rec.get("page") and rec["page"] not in yt.get("description", ""):
            E.append("%s: not credited in the description" % key)
        if rec.get("restrictions"):
            W.append("%s: restriction note: %s" % (key, rec["restrictions"]))
    if assets:
        ok.append("%d pictures/clips with allowed licences" % len(assets))
    # script again, with real timings
    se, sw = script_mod.validate(s, voice.timings(s, proj, lang), cfg)
    E += ["script: " + x for x in se]
    W += ["script: " + x for x in sw]
    if not se:
        ok.append("script checks (sources, numbers, structure)")
    if s["category"] == "finance":
        checked = finance.canada()["tfsa"].get("checked")
        if checked:
            age = (datetime.date.today() - datetime.date.fromisoformat(checked)).days
            (W if age > 365 else ok).append("Canadian rule data checked %s (%d days ago)" % (checked, age))
        if yt and "not financial" not in yt.get("description", "") and "pas un conseil" not in yt.get("description", ""):
            E.append("finance video without the education-only disclaimer")
    return _save(d, E, W, ok)


def _speech_mask(s, proj, lang, tl):
    n = int(tl["total"] * 100) + 2
    m = np.zeros(n, np.float32)
    for sc in tl["scenes"]:
        p = os.path.join(proj, lang, "voice", sc["id"] + ".wav")
        if not os.path.exists(p):
            continue
        a, sr = sf.read(p, dtype="float32")
        hop = sr // 100
        k = len(a) // hop
        rms = np.sqrt((a[:k * hop].reshape(k, hop) ** 2).mean(1))
        on = (rms > 0.01).astype(np.float32)
        on = np.convolve(on, np.ones(31) / 31, mode="same") > 0.05        # bridge short gaps between words
        i = int((sc["start"] + sc["lead"]) * 100)
        m[i:i + k] = np.maximum(m[i:i + k], on[:max(0, n - i)])
    return m


def _save(d, E, W, ok):
    rep = {"errors": E, "warnings": W, "passed": ok}
    write_json(rep, os.path.join(d, "qc.json"))
    return rep
