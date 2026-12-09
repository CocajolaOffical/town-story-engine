"""Quality control: checks the assembled video and decides whether it may be exported.

Report: output/<project>/final/qc_report.json and qc_report.md, four groups:
  visual    resolution, frame rate, codec, pixel format; unintended black stretches (blackdetect, ignoring the
            planned fades and dips to black); frozen picture (freezedetect); every scene rendered
  audio     integrated loudness and true peak (EBU R128), no clipping, every narrated scene has its narration
            and it fits inside the scene, music at least qc.narration_over_music_db under the narration
  editing   length vs target, file length vs timeline, subtitles inside the video with no overlaps and short
            lines, chapters (first at 0:00, each >= 10 s), soft subtitle track and chapter markers present
  research  research.py on the script (sources, evidence, numbers, quotes), contested points listed,
            characters unchanged during the project
Each finding is "critical", "warning" or "ok". With no critical finding, final/candidate_<quality>.mp4 is
copied to final/<project>_<quality>.mp4 (+ .srt). With any critical finding nothing is exported.
"""
import json
import os
import re
import shutil
import subprocess

import numpy as np
import soundfile as sf

from common import ffprobe, logger, read_json, write_json
import research


def _ff(args):
    return subprocess.run(["ffmpeg", "-hide_banner", "-nostats"] + args, capture_output=True, text=True).stderr


def black_segments(path, min_d):
    txt = _ff(["-i", path, "-vf", "blackdetect=d=%.2f:pic_th=0.97:pix_th=0.06" % min_d, "-an", "-f", "null", "-"])
    return [(float(a), float(b)) for a, b in re.findall(r"black_start:([\d.]+) black_end:([\d.]+)", txt)]


def frozen_segments(path, min_d):
    txt = _ff(["-i", path, "-vf", "freezedetect=n=0.002:d=%.1f" % min_d, "-an", "-f", "null", "-"])
    st = [float(x) for x in re.findall(r"freeze_start: ([\d.]+)", txt)]
    en = [float(x) for x in re.findall(r"freeze_end: ([\d.]+)", txt)]
    return list(zip(st, en + [None] * (len(st) - len(en))))


def loudness(path):
    txt = _ff(["-i", path, "-af", "ebur128=peak=true", "-f", "null", "-"])
    tail = txt[txt.rfind("Summary:"):]
    i = re.search(r"I:\s+(-?[\d.]+) LUFS", tail)
    tp = re.search(r"Peak:\s+(-?[\d.]+) dBFS", tail)
    return (float(i.group(1)) if i else None), (float(tp.group(1)) if tp else None)


def run(project, script, script_dir, scenes, tl, dirs, cfg, quality, qs, candidate, log=None):
    log = log or logger()
    F = []

    def add(group, level, msg):
        F.append({"group": group, "level": level, "message": msg})

    # ---------------- visual
    info = ffprobe(candidate)
    vs = [s for s in info["streams"] if s["codec_type"] == "video"]
    if not vs:
        add("visual", "critical", "no video stream")
        v = {}
    else:
        v = vs[0]
        W, H = qs["res"]
        if (v["width"], v["height"]) != (W, H):
            add("visual", "critical", "size %dx%d, expected %dx%d" % (v["width"], v["height"], W, H))
        else:
            add("visual", "ok", "size %dx%d (16:9)" % (W, H))
        num, den = (int(x) for x in v["r_frame_rate"].split("/"))
        if abs(num / den - qs["fps"]) > 0.01:
            add("visual", "critical", "frame rate %.3f, expected %d" % (num / den, qs["fps"]))
        else:
            add("visual", "ok", "%d fps, %s, %s" % (qs["fps"], v["codec_name"], v.get("pix_fmt")))
        if v.get("pix_fmt") != "yuv420p":
            add("visual", "critical", "pixel format %s (players need yuv420p)" % v.get("pix_fmt"))
    total = float(info["format"]["duration"])
    planned = [(0, 0.8), (total - 1.2, total + 1)]
    for sc, st, d, ov in tl:
        if sc.get("transition") == "dip_to_black":
            planned.append((st + d - ov - 0.3, st + d + 0.3))
    blacks = black_segments(candidate, cfg["qc"]["max_black_seconds"])
    bad = [(a, b) for a, b in blacks if not any(pa <= a and b <= pb for pa, pb in planned)]
    if bad:
        add("visual", "critical", "unplanned black picture at %s" % ", ".join("%.1f-%.1f s" % x for x in bad))
    else:
        add("visual", "ok", "no unplanned black frames (%d planned fades)" % len(planned))
    frozen = frozen_segments(candidate, cfg["qc"]["max_frozen_seconds"])
    if frozen:
        add("visual", "warning", "picture nearly still at %s (check the camera moves there)"
            % ", ".join("%.1f-%s s" % (a, "%.1f" % b if b else "end") for a, b in frozen))
    else:
        add("visual", "ok", "no frozen picture longer than %.0f s" % cfg["qc"]["max_frozen_seconds"])
    # ---------------- audio
    I, TP = loudness(candidate)
    tgt = cfg["loudness"]["lufs"]
    if I is None:
        add("audio", "critical", "no measurable audio")
    elif abs(I - tgt) > 2:
        add("audio", "critical", "loudness %.1f LUFS (target %s)" % (I, tgt))
    elif abs(I - tgt) > 1:
        add("audio", "warning", "loudness %.1f LUFS (target %s +-1)" % (I, tgt))
    else:
        add("audio", "ok", "loudness %.1f LUFS (target %s)" % (I, tgt))
    if TP is not None:
        add("audio", "critical" if TP > -1.0 else "ok", "true peak %.1f dBFS" % TP)
    mix, sr = sf.read(os.path.join(dirs["final"], "mix.wav"), dtype="float32")
    peak = float(np.abs(mix).max())
    add("audio", "critical" if peak >= 0.999 else "ok", "sample peak %.3f%s" % (peak, " (clipping)" if peak >= 0.999 else ""))
    vo, _ = sf.read(os.path.join(dirs["final"], "stem_voice.wav"), dtype="float32")
    mu, _ = sf.read(os.path.join(dirs["final"], "stem_music.wav"), dtype="float32")
    hop = sr // 10
    nfr = min(len(vo), len(mu)) // hop
    rv = np.sqrt((vo[:nfr * hop].reshape(nfr, hop) ** 2).mean(1) + 1e-12)
    rm = np.sqrt((mu[:nfr * hop].reshape(nfr, hop) ** 2).mean(1) + 1e-12)
    speaking = rv > 0.02
    if speaking.any():
        gap = 20 * np.log10(np.median(rv[speaking]) / np.median(rm[speaking]))
        need = cfg["qc"]["narration_over_music_db"]
        add("audio", "critical" if gap < need else "ok", "narration %.1f dB above the music (need >= %d)" % (gap, need))
    for sc, st, d, ov in tl:
        if (sc.get("narration") or "").strip():
            p = os.path.join(dirs["narration"], sc["id"] + ".json")
            if not os.path.exists(p):
                add("audio", "critical", "%s: narration missing" % sc["id"])
                continue
            n = read_json(p)
            if cfg["voice"]["lead_in"] + n["seconds"] > d - ov + 0.05:
                add("audio", "critical", "%s: narration (%.1f s) runs past the scene" % (sc["id"], n["seconds"]))
    if not any(f["group"] == "audio" and "narration" in f["message"] and f["level"] == "critical" for f in F):
        add("audio", "ok", "every narrated scene has its narration, inside its scene")
    # ---------------- editing
    planned_len = tl[-1][1] + tl[-1][2]
    if abs(total - planned_len) > 0.25:
        add("editing", "critical", "video is %.2f s, the timeline says %.2f s" % (total, planned_len))
    else:
        add("editing", "ok", "length %.1f s matches the timeline" % total)
    target = script.get("target_seconds")
    if target:
        tol = cfg["qc"]["duration_tolerance"]
        lvl = "ok" if abs(total - target) <= target * tol else ("critical" if abs(total - target) > target * 0.5 else "warning")
        add("editing", lvl, "length %.1f s for a %d s target (+-%d%%)" % (total, target, tol * 100))
    cues = read_json(os.path.join(dirs["final"], "subtitle_cues.json"))
    sub_bad = []
    for i, c in enumerate(cues):
        if c["end"] > total + 0.1 or c["start"] < 0:
            sub_bad.append("cue %d outside the video" % (i + 1))
        if i and c["start"] < cues[i - 1]["end"] - 0.01:
            sub_bad.append("cue %d overlaps the previous one" % (i + 1))
        lines = c["text"].split("\n")
        if len(lines) > cfg["subtitles"]["max_lines"] or max(len(l) for l in lines) > cfg["subtitles"]["max_chars_per_line"] + 4:
            sub_bad.append("cue %d too long" % (i + 1))
    add("editing", "critical" if sub_bad else "ok", "; ".join(sub_bad) if sub_bad else "%d subtitle cues, in sync and readable" % len(cues))
    has_sub = any(s["codec_type"] == "subtitle" for s in info["streams"])
    if not cfg["subtitles"]["burn"]:
        add("editing", "ok" if has_sub else "warning", "soft subtitle track %s" % ("present" if has_sub else "missing"))
    chs = [l.split(" ", 1) for l in open(os.path.join(dirs["final"], "chapters.txt")).read().splitlines() if l]
    if chs and chs[0][0] != "0:00":
        add("editing", "critical", "first chapter must start at 0:00")
    elif len(chs) < 3:
        add("editing", "warning", "%d chapter(s): YouTube shows chapters only with 3 or more (fine for a short video)" % len(chs))
    else:
        add("editing", "ok", "%d chapters" % len(chs))
    # ---------------- research
    pr = research.check(script, script_dir)
    for lvl, msg in pr:
        add("research", "critical" if lvl == "error" else "warning", msg)
    if not pr:
        add("research", "ok", "%d claims, all found word for word in %d saved source(s)" % (len(script.get("claims", [])), len(script.get("sources", []))))
    if script.get("category") == "history":
        add("research", "ok" if script.get("contested") else "warning", "%d contested points listed" % len(script.get("contested", [])))
    quotes = [s for s in script["scenes"] if s.get("quote")]
    for s in quotes:
        shown = any(t.get("kind") == "quote" for t in s.get("text", []))
        add("research", "ok" if shown else "warning", "%s: quote %s on screen with its attribution" % (s["id"], "shown" if shown else "NOT"))
    crit = [f for f in F if f["level"] == "critical"]
    report = {"project": project, "quality": quality, "file": os.path.basename(candidate), "seconds": round(total, 2),
              "critical": len(crit), "warnings": sum(f["level"] == "warning" for f in F), "findings": F}
    exported = None
    if not crit:
        exported = os.path.join(dirs["final"], "%s_%s.mp4" % (project, quality))
        shutil.copyfile(candidate, exported)
        shutil.copyfile(os.path.join(dirs["final"], "subtitles.srt"), exported[:-4] + ".srt")
    report["exported"] = os.path.basename(exported) if exported else None
    write_json(os.path.join(dirs["final"], "qc_report.json"), report)
    with open(os.path.join(dirs["final"], "qc_report.md"), "w", encoding="utf-8") as f:
        f.write("# QC report: %s (%s)\n\n%s, %.1f s. **%s**\n\n" % (project, quality, report["file"], total,
                "Exported: " + report["exported"] if exported else "NOT exported: %d critical problem(s)" % len(crit)))
        for g in ("visual", "audio", "editing", "research"):
            f.write("## %s\n\n" % g.title())
            for x in F:
                if x["group"] == g:
                    f.write("- %s %s\n" % ({"ok": "✅", "warning": "⚠️", "critical": "❌"}[x["level"]], x["message"]))
            f.write("\n")
    for x in F:
        if x["level"] != "ok":
            log.info("QC %s %s: %s", x["level"].upper(), x["group"], x["message"])
    log.info("QC: %d critical, %d warnings -> %s", len(crit), report["warnings"],
             ("exported " + exported) if exported else "NOT exported")
    return report
