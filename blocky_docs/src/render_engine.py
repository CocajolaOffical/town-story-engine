"""Render engine: runs Blender once per scene, ONE AT A TIME, with resume, retries and memory checks.

  quality  preview  profile blender.preview  (1280x720 at its percentage, preview samples)
           review   profile blender.review if present, else 1280x720 at 100 % (preview samples)
           final    profile blender.standard (1920x1080, final samples): only after you approved a preview
  frames   output/<project>/renders/<quality>/<scene>_<hash>/f_0001.png ...   (hash = the scene's content, so
           an edited scene renders into a new folder and nothing is overwritten or deleted)
  clips    output/<project>/renders/<quality>/<scene>_<hash>.mp4

Resume: frames already on disk are skipped (Blender checks each one), finished clips are reused.
Failures: a scene that fails is retried (2 more times); a scene stopped for lack of memory waits for memory
and continues; a scene that still fails is reported, and the run stops before assembly. Nothing is skipped
silently. Encoding a finished scene (light work) runs in the background while Blender renders the next one.
"""
import concurrent.futures as cf
import hashlib
import json
import os
import subprocess
import time

from PIL import Image

from common import BLENDER_DIR, Stop, blender_cmd, logger, read_json, write_json
import memory_manager

ENCODER_CACHE = {}


def quality_settings(cfg, quality):
    prof = cfg["profile"]["blender"]
    if quality == "final":
        st = prof["standard"]
        samples = prof["quality"]["final_samples"]
    elif quality == "review":
        st = prof.get("review") or dict(prof["preview"], percentage=100)
        samples = prof["quality"].get("review_samples", prof["quality"]["preview_samples"])
    else:
        st = prof["preview"]
        samples = prof["quality"]["preview_samples"]
    pct = st.get("percentage", 100) / 100.0
    w, h = int(st["resolution_x"] * pct) // 2 * 2, int(st["resolution_y"] * pct) // 2 * 2
    return {"res": (w, h), "samples": samples, "fps": st.get("fps", 24),
            "blender_quality": "final" if quality == "final" else "preview"}


def scene_hash(sc, qs):
    keep = {k: v for k, v in sc.items() if k not in ("words", "narration", "claims", "text", "sfx")}
    return hashlib.sha1(json.dumps([keep, qs], sort_keys=True).encode()).hexdigest()[:8]


def frames_done(d, n):
    if not os.path.isdir(d):
        return 0
    ok = 0
    for f in range(1, n + 1):
        p = os.path.join(d, "f_%04d.png" % f)
        if os.path.exists(p) and os.path.getsize(p) > 2000:
            ok += 1
    return ok


def verify_frames(d, n):
    """Open a sample of frames: catches truncated files and all-black frames."""
    bad = []
    for f in sorted({1, max(1, n // 2), n}):
        p = os.path.join(d, "f_%04d.png" % f)
        try:
            im = Image.open(p)
            im.load()
            ex = im.convert("L").getextrema()
            if ex[1] < 8:
                bad.append("frame %d is black" % f)
        except Exception as e:
            bad.append("frame %d unreadable (%s)" % (f, e))
    return bad


def encoder(cfg, log=None):
    """The profile's preferred H.264 encoder if this ffmpeg has it AND it works, else the fallback."""
    v = cfg["profile"]["video"]
    want, fb = v["codec_preference"], v["fallback_codec"]
    if want in ENCODER_CACHE:
        return ENCODER_CACHE[want]
    pick = fb
    if want != fb:
        r = subprocess.run(["ffmpeg", "-hide_banner", "-f", "lavfi", "-i", "testsrc=size=320x240:rate=24:duration=0.5",
                            "-c:v", want, "-f", "null", "-"], capture_output=True, text=True)
        if r.returncode == 0:
            pick = want
        elif log:
            log.warning("encoder %s is not available here; using %s", want, fb)
    ENCODER_CACHE[want] = pick
    return pick


def encode_args(enc, quality_hint="clip"):
    if enc == "h264_videotoolbox":
        return ["-c:v", enc, "-b:v", "24M" if quality_hint == "clip" else "8M", "-allow_sw", "1"]
    return ["-c:v", "libx264", "-preset", "medium", "-crf", "15" if quality_hint == "clip" else "18"]


def encode_clip(frames_dir, fps, out, cfg, log):
    enc = encoder(cfg, log)
    tmp = out + ".part.mp4"
    cmd = ["ffmpeg", "-y", "-v", "error", "-framerate", str(fps), "-i", os.path.join(frames_dir, "f_%04d.png")] + \
        encode_args(enc, "clip") + ["-pix_fmt", "yuv420p", "-movflags", "+faststart", tmp]
    r = subprocess.run(cmd, capture_output=True, text=True)
    if r.returncode:
        if enc != "libx264":
            log.warning("%s failed (%s); encoding with libx264", enc, r.stderr[-200:])
            cmd = cmd[:cmd.index("-c:v")] + encode_args("libx264", "clip") + ["-pix_fmt", "yuv420p", "-movflags", "+faststart", tmp]
            r = subprocess.run(cmd, capture_output=True, text=True)
        if r.returncode:
            raise Stop("could not encode %s: %s" % (frames_dir, r.stderr[-300:]))
    os.replace(tmp, out)
    return out


def run_blender(scene_json, frames_dir, qs, log, timeout=6 * 3600):
    cmd = [blender_cmd(), "-b", "--factory-startup", "-noaudio", "--python",
           os.path.join(BLENDER_DIR, "generate_scene.py"), "--", scene_json, frames_dir,
           "--quality", qs["blender_quality"], "--res", "%dx%d" % qs["res"], "--samples", str(qs["samples"])]
    t0 = time.time()
    p = subprocess.Popen(cmd, stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True, bufsize=1)
    last, err = 0, []
    for line in p.stdout:
        if line.startswith("BLOCKY:"):
            if time.time() - last > 30:
                log.info("  " + line[8:].strip())
                last = time.time()
        elif "Error" in line or "Traceback" in line or "BLOCKY-ERROR" in line or err:
            err.append(line.rstrip())
        if time.time() - t0 > timeout:
            p.kill()
            return 124, "timed out"
    p.wait()
    return p.returncode, "\n".join(err[-25:])


def render_all(scenes, dirs, cfg, quality="preview", only=None, log=None):
    log = log or logger()
    qs = quality_settings(cfg, quality)
    qdir = os.path.join(dirs["renders"], quality)
    os.makedirs(qdir, exist_ok=True)
    status_p = os.path.join(qdir, "status.json")
    status = read_json(status_p) if os.path.exists(status_p) else {}
    clips, failed = {}, []
    workers = cfg["profile"]["hardware"].get("max_blender_workers", 1)
    if workers != 1:
        log.warning("max_blender_workers=%s: this engine renders one scene at a time anyway", workers)
    pool = cf.ThreadPoolExecutor(max_workers=1)     # light work (encoding) next to the one Blender
    pending = {}
    log.info("render %s: %dx%d, %d samples, %d scenes, encoder %s", quality, qs["res"][0], qs["res"][1],
             qs["samples"], len(scenes), encoder(cfg, log))
    for sc in scenes:
        if only and sc["id"] not in only:
            continue
        h = scene_hash(sc, qs)
        fdir = os.path.join(qdir, "%s_%s" % (sc["id"], h))
        clip = fdir + ".mp4"
        n = sc["frames"]
        if os.path.exists(clip) and frames_done(fdir, n) == n:
            clips[sc["id"]] = clip
            log.info("%s: already rendered (%d frames), reusing", sc["id"], n)
            continue
        sj = os.path.join(dirs["scenes"], sc["id"] + ".json")
        attempts, ok, why = 0, False, ""
        while attempts < 3:
            if frames_done(fdir, n) == n:
                ok = True
                break
            memory_manager.wait_for_memory({"memory": {
                "warning_percent": cfg["profile"]["hardware"]["memory"]["warning_threshold_percent"],
                "critical_percent": cfg["profile"]["hardware"]["memory"]["critical_threshold_percent"]}}, log.info)
            done = frames_done(fdir, n)
            log.info("%s: rendering %d frames%s", sc["id"], n, " (resuming at %d done)" % done if done else "")
            t0 = time.time()
            code, why = run_blender(sj, fdir, qs, log)
            if code == 75:
                log.warning("%s: Blender stopped for lack of memory; it will resume", sc["id"])
                continue
            if code != 0:
                attempts += 1
                log.error("%s: Blender failed (exit %s), attempt %d of 3:\n%s", sc["id"], code, attempts, why)
                continue
            log.info("%s: Blender done in %.0f s", sc["id"], time.time() - t0)
            if frames_done(fdir, n) < n:
                attempts += 1
                why = "Blender finished but %d of %d frames are missing" % (n - frames_done(fdir, n), n)
                log.error("%s: %s", sc["id"], why)
        if not ok:
            failed.append((sc["id"], why))
            status[sc["id"]] = {"state": "failed", "why": why[-500:]}
            write_json(status_p, status)
            continue
        bad = verify_frames(fdir, n)
        if bad:
            failed.append((sc["id"], "; ".join(bad)))
            status[sc["id"]] = {"state": "bad frames", "why": bad}
            write_json(status_p, status)
            continue
        pending[sc["id"]] = pool.submit(encode_clip, fdir, qs["fps"], clip, cfg, log)
        status[sc["id"]] = {"state": "rendered", "frames": n, "dir": os.path.basename(fdir)}
        write_json(status_p, status)
    for sid, fut in pending.items():
        clips[sid] = fut.result()
    pool.shutdown()
    if failed:
        raise Stop("these scenes did not render (nothing was skipped silently):\n  " +
                   "\n  ".join("%s: %s" % (s, w.splitlines()[-1] if w else "unknown") for s, w in failed) +
                   "\nFix the cause and run the same command again: finished frames are kept.")
    sheet(scenes, qdir, qs, only)
    return clips, qs


def sheet(scenes, qdir, qs, only=None):
    """renders/<quality>/contact_sheet.jpg: first, middle and last frame of every scene."""
    tiles = []
    for sc in scenes:
        if only and sc["id"] not in only:
            continue
        h = scene_hash(sc, qs)
        d = os.path.join(qdir, "%s_%s" % (sc["id"], h))
        n = sc["frames"]
        row = []
        for f in (1, n // 2, n):
            p = os.path.join(d, "f_%04d.png" % max(1, f))
            if os.path.exists(p):
                row.append(Image.open(p).convert("RGB").resize((320, 180)))
        tiles.append(row)
    if not tiles:
        return None
    W, H = 320 * 3, 180 * len(tiles)
    im = Image.new("RGB", (W, H), (20, 20, 20))
    for i, row in enumerate(tiles):
        for j, t in enumerate(row):
            im.paste(t, (j * 320, i * 180))
    out = os.path.join(qdir, "contact_sheet.jpg")
    im.save(out, quality=85)
    return out
