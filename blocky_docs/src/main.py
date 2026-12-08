#!/usr/bin/env python3
"""BLOCKY DOCS ENGINE: blocky 3D animated documentaries, from a sourced script to a checked MP4.

    python blocky_docs/src/main.py --topic "The Battle of the Teutoburg Forest" --duration 60 --language en
        -> no script yet: writes a skeleton (output/<slug>/scripts/script.json) for Claude to research and fill in
        -> script ready: runs every step below at preview quality

    python blocky_docs/src/main.py start <sample>            copy a sample (blocky_docs/samples/<sample>) into output/
    python blocky_docs/src/main.py run <project> [--quality preview|review|final] [--only s01,s02] [--approved]
    python blocky_docs/src/main.py check <project>           script structure + research
    python blocky_docs/src/main.py voice <project>           narration per scene
    python blocky_docs/src/main.py scenes <project>          scene JSON files (needs the narration)
    python blocky_docs/src/main.py render <project> [--quality ...] [--only ...]
    python blocky_docs/src/main.py assemble <project> [--quality ...]   (+ QC: exports only without critical errors)
    python blocky_docs/src/main.py still <project> <scene> <seconds> [--out f.png]   one quick frame
    python blocky_docs/src/main.py lineup                    picture of every registered character
    python blocky_docs/src/main.py hardware | benchmark      detect this machine / measure render speed

Quality: preview (fast, small) and review (full 720p) can be run any time. final (1920x1080) needs --approved,
given only after a person has watched an exported preview/review: rendering final costs hours.
Everything resumes: run the same command again after a stop and finished work is reused.
"""
import argparse
import os
import shutil
import subprocess
import sys
import time

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from common import (BLENDER_DIR, OUTPUT, SAMPLES, Stop, blender_cmd, load_config, logger,  # noqa: E402
                    project_dirs, read_json, write_json)
import audio_engine  # noqa: E402
import quality_control  # noqa: E402
import render_engine  # noqa: E402
import scene_generator  # noqa: E402
import scriptwriter  # noqa: E402
import subtitle_engine  # noqa: E402
import video_assembler  # noqa: E402


def script_of(project):
    d = project_dirs(project)
    p = os.path.join(d["scripts"], "script.json")
    if not os.path.exists(p):
        raise Stop("no script for %r: start one with --topic, or copy a sample with `start <sample>`" % project)
    return read_json(p), d["scripts"], d


def start(sample):
    src = os.path.join(SAMPLES, sample)
    if not os.path.isdir(src):
        raise Stop("no sample %r (have: %s)" % (sample, ", ".join(sorted(os.listdir(SAMPLES)))))
    d = project_dirs(sample)
    dst = os.path.join(d["scripts"], "script.json")
    if os.path.exists(dst):
        print("project %s already has a script (kept as it is): %s" % (sample, dst))
        return sample
    shutil.copyfile(os.path.join(src, "script.json"), dst)
    if os.path.isdir(os.path.join(src, "research")):
        shutil.copytree(os.path.join(src, "research"), os.path.join(d["scripts"], "research"), dirs_exist_ok=True)
    print("copied sample %s into %s" % (sample, d["base"]))
    return sample


def step_check(project, cfg, log):
    s, sdir, d = script_of(project)
    pr = scriptwriter.check(s, sdir, cfg)
    for lvl, msg in pr:
        (log.error if lvl == "error" else log.warning)("%s: %s", lvl, msg)
    if any(l == "error" for l, m in pr):
        raise Stop("fix the script problems above first")
    rows, tot = scriptwriter.durations_table(s, cfg)
    log.info("script ok: %d scenes, about %.0f s before the voice exists", len(rows), tot)
    return s, sdir, d


def step_voice(project, cfg, log):
    s, sdir, d = script_of(project)
    return audio_engine.record_all(s, d, cfg, log)


def step_scenes(project, cfg, log, narr=None):
    s, sdir, d = script_of(project)
    if narr is None:
        narr = {}
        for sc in s["scenes"]:
            p = os.path.join(d["narration"], sc["id"] + ".json")
            if os.path.exists(p):
                narr[sc["id"]] = read_json(p)
            elif (sc.get("narration") or "").strip():
                raise Stop("%s has no narration yet: run the voice step" % sc["id"])
    scenes, idx = scene_generator.build(s, sdir, d, narr, cfg)
    for w in idx["warnings"]:
        log.warning("camera: %s", w)
    log.info("scenes: %d files, total %.1f s", len(scenes), idx["total_seconds"])
    return scenes, idx


def step_render(project, cfg, log, quality, only=None):
    s, sdir, d = script_of(project)
    scenes, idx = scene_generator.load_scenes(d)
    return render_engine.render_all(scenes, d, cfg, quality, only, log)


def step_assemble(project, cfg, log, quality, clips=None, qs=None):
    s, sdir, d = script_of(project)
    scenes, idx = scene_generator.load_scenes(d)
    tl = scene_generator.timeline(scenes)
    if clips is None:
        clips, qs = render_engine.render_all(scenes, d, cfg, quality, None, log)     # reuses what is rendered
    audio_engine.mix(scenes, tl, d, cfg, s.get("music", {}).get("mood", cfg["music"]["mood"]), log)
    subtitle_engine.write(tl, d, cfg)
    out, length = video_assembler.assemble(scenes, tl, clips, qs, d, cfg, quality, log)
    rep = quality_control.run(project, s, sdir, scenes, tl, d, cfg, quality, qs, out, log)
    write_json(os.path.join(d["final"], "youtube.json"), {
        "title": s["title"], "chapters": open(os.path.join(d["final"], "chapters.txt")).read(),
        "sources": [{"title": x["title"], "publisher": x.get("publisher"), "url": x["url"]} for x in s["sources"]],
        "note": "Not uploaded. Publishing needs a person's approval."})
    return rep


def run_all(project, cfg, log, quality, only=None, approved=False):
    if quality == "final" and not approved:
        d = project_dirs(project)
        prev = [f for f in os.listdir(d["final"]) if f.endswith(("_preview.mp4", "_review.mp4"))]
        raise Stop("final (1080p) render takes hours: first watch the exported preview%s, then run again with --approved"
                   % (" (" + ", ".join(prev) + ")" if prev else " (none exported yet: run --quality review)"))
    t0 = time.time()
    step_check(project, cfg, log)
    narr = step_voice(project, cfg, log)
    step_scenes(project, cfg, log, narr)
    clips, qs = step_render(project, cfg, log, quality, only)
    if only:
        log.info("rendered only %s: assemble needs every scene", ",".join(only))
        return None
    rep = step_assemble(project, cfg, log, quality, clips, qs)
    log.info("done in %.0f min", (time.time() - t0) / 60)
    return rep


def main():
    ap = argparse.ArgumentParser(description="BLOCKY DOCS ENGINE", formatter_class=argparse.RawDescriptionHelpFormatter,
                                 epilog=__doc__)
    ap.add_argument("cmd", nargs="?", default=None)
    ap.add_argument("args", nargs="*")
    ap.add_argument("--topic")
    ap.add_argument("--duration", type=int, default=60)
    ap.add_argument("--language", default="en")
    ap.add_argument("--project")
    ap.add_argument("--quality", default="preview", choices=["preview", "review", "final"])
    ap.add_argument("--only")
    ap.add_argument("--approved", action="store_true")
    ap.add_argument("--out")
    a = ap.parse_args()
    cfg = load_config()
    only = a.only.split(",") if a.only else None
    try:
        if a.topic and not a.cmd:
            proj = a.project or scriptwriter.slug(a.topic)
            p = os.path.join(OUTPUT, proj, "scripts", "script.json")
            if not os.path.exists(p):
                path = scriptwriter.new(a.topic, a.duration, a.language, proj)
                print("New project %s: skeleton script at %s\nNext: research the topic, save each source's text "
                      "under scripts/research/, fill in the script (claims with evidence), then run this again." % (proj, path))
                return 0
            log = logger(proj)
            run_all(proj, cfg, log, a.quality, only, a.approved)
            return 0
        if a.cmd == "start":
            start(a.args[0])
            return 0
        if a.cmd == "lineup":
            out = a.out or os.path.join(OUTPUT, "lineup.png")
            subprocess.run([blender_cmd(), "-b", "--factory-startup", "-noaudio", "--python",
                            os.path.join(BLENDER_DIR, "generate_character.py"), "--", "lineup", out], check=True)
            print(out)
            return 0
        if a.cmd == "hardware":
            import hardware_monitor
            hardware_monitor.main()
            return 0
        if a.cmd == "benchmark":
            import render_benchmark
            render_benchmark.main(a.args)
            return 0
        proj = a.args[0] if a.args else None
        if not proj:
            ap.print_help()
            return 1
        log = logger(proj)
        if a.cmd == "run":
            run_all(proj, cfg, log, a.quality, only, a.approved)
        elif a.cmd == "check":
            step_check(proj, cfg, log)
        elif a.cmd == "voice":
            step_voice(proj, cfg, log)
        elif a.cmd == "scenes":
            step_scenes(proj, cfg, log)
        elif a.cmd == "render":
            if a.quality == "final" and not a.approved:
                raise Stop("final quality needs --approved (after a person watched the preview)")
            step_render(proj, cfg, log, a.quality, only)
        elif a.cmd == "assemble":
            step_assemble(proj, cfg, log, a.quality)
        elif a.cmd == "still":
            d = project_dirs(proj)
            sj = os.path.join(d["scenes"], a.args[1] + ".json")
            out = a.out or os.path.join(d["renders"], "still_%s_%s.png" % (a.args[1], a.args[2]))
            qs = render_engine.quality_settings(cfg, a.quality)
            subprocess.run([blender_cmd(), "-b", "--factory-startup", "-noaudio", "--python",
                            os.path.join(BLENDER_DIR, "generate_scene.py"), "--", sj, "x", "--still", a.args[2],
                            "--out", out, "--res", "%dx%d" % qs["res"], "--samples", str(qs["samples"])], check=True)
            print(out)
        else:
            ap.print_help()
            return 1
        return 0
    except Stop as e:
        print("\nSTOPPED: %s" % e)
        return 2


if __name__ == "__main__":
    sys.exit(main())
