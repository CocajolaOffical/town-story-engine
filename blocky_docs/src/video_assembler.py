"""Final assembly with FFmpeg: scene clips -> transitions -> grade -> text overlays -> audio, subtitles, chapters.

Transitions (a scene's "transition" = how it ends): cut (concat), crossfade (xfade fade), dip_to_black
(xfade fadeblack), wipe (xfade wipeleft); the video fades in from black and out at the end.
Text overlays are drawn with Pillow (fonts in the repo's assets/fonts, so they look the same on every machine):
  title        big serif title + small subtitle, centred
  lower_third  name + role, bottom left, gold rule
  quote        a quotation with its attribution (only from a sourced quote claim: see research.py)
  note         small caption top left (e.g. "Schematic map, not to scale")
  end          sources line at the end
Output: final/candidate_<quality>.mp4. quality_control.py promotes it to final/<project>_<quality>.mp4 only when
no critical problem remains.
"""
import os
import subprocess

from PIL import Image, ImageDraw, ImageFilter, ImageFont

from common import REPO, Stop, logger
import render_engine

FONTS = os.path.join(REPO, "assets", "fonts")
GOLD = (214, 170, 60, 255)


def _font(name, size, weight=None):
    f = ImageFont.truetype(os.path.join(FONTS, name), size)
    if weight is not None:
        try:
            f.set_variation_by_axes([weight])
        except Exception:
            pass
    return f


def _shadow_text(img, xy, text, font, fill, anchor="la", blur=6, spacing=0):
    sh = Image.new("RGBA", img.size, (0, 0, 0, 0))
    d = ImageDraw.Draw(sh)
    d.text((xy[0] + 2, xy[1] + 3), text, font=font, fill=(0, 0, 0, 200), anchor=anchor)
    sh = sh.filter(ImageFilter.GaussianBlur(blur))
    img.alpha_composite(sh)
    ImageDraw.Draw(img).text(xy, text, font=font, fill=fill, anchor=anchor)


def _spaced(text, n=1):
    return (" " * n).join(text) if n else text


def overlay_png(item, W, H, path):
    u = W / 1920.0
    img = Image.new("RGBA", (W, H), (0, 0, 0, 0))
    k = item["kind"]
    if k == "title":
        band = Image.new("RGBA", (W, H), (0, 0, 0, 0))
        bd = ImageDraw.Draw(band)
        for y in range(int(H * 0.30), int(H * 0.70)):
            a = int(120 * (1 - abs((y - H * 0.5) / (H * 0.2))))
            bd.line([(0, y), (W, y)], fill=(10, 8, 6, max(0, a)))
        img.alpha_composite(band)
        f = _font("PlayfairDisplay-var.ttf", int(92 * u), 800)
        _shadow_text(img, (W // 2, int(H * 0.47)), _spaced(item["text"], 0), f, (246, 238, 220, 255), "mm")
        d = ImageDraw.Draw(img)
        d.line([(W // 2 - int(160 * u), int(H * 0.545)), (W // 2 + int(160 * u), int(H * 0.545))], fill=GOLD, width=max(2, int(3 * u)))
        if item.get("sub"):
            fs = _font("Inter-var.ttf", int(34 * u), 500)
            _shadow_text(img, (W // 2, int(H * 0.59)), item["sub"].upper(), fs, (232, 222, 200, 255), "mm", 4)
    elif k == "lower_third":
        x, y = int(90 * u), int(H - 230 * u)
        f = _font("PlayfairDisplay-var.ttf", int(52 * u), 700)
        fs = _font("Inter-var.ttf", int(28 * u), 500)
        tw = max(ImageDraw.Draw(img).textlength(item["text"], font=f), ImageDraw.Draw(img).textlength(item.get("sub", ""), font=fs))
        bar = Image.new("RGBA", (W, H), (0, 0, 0, 0))
        bd = ImageDraw.Draw(bar)
        bd.rectangle([x - int(24 * u), y - int(18 * u), x + tw + int(40 * u), y + int(120 * u)], fill=(12, 10, 8, 150))
        bar = bar.filter(ImageFilter.GaussianBlur(int(2 * u)))
        img.alpha_composite(bar)
        d = ImageDraw.Draw(img)
        d.rectangle([x - int(24 * u), y - int(18 * u), x - int(18 * u), y + int(120 * u)], fill=GOLD)
        _shadow_text(img, (x, y), item["text"], f, (248, 240, 224, 255), "la", 3)
        if item.get("sub"):
            _shadow_text(img, (x + 2, y + int(72 * u)), item["sub"], fs, (225, 210, 180, 255), "la", 3)
    elif k == "quote":
        band = Image.new("RGBA", (W, H), (0, 0, 0, 0))
        bd = ImageDraw.Draw(band)
        top = int(H * 0.64)
        for yy in range(top, H):
            bd.line([(0, yy), (W, yy)], fill=(6, 5, 4, min(190, int((yy - top) / (H - top) * 400))))
        img.alpha_composite(band)
        f = _font("PlayfairDisplay-var.ttf", int(64 * u), 600)
        text = item["text"]
        d = ImageDraw.Draw(img)
        lines, cur = [], ""
        for w in text.split():
            t = (cur + " " + w).strip()
            if d.textlength(t, font=f) > W * 0.78 and cur:
                lines.append(cur)
                cur = w
            else:
                cur = t
        lines.append(cur)
        y = int(H * 0.80) - (len(lines) - 1) * int(38 * u)
        for ln in lines:
            _shadow_text(img, (W // 2, y), ln, f, (250, 242, 226, 255), "mm", 5)
            y += int(76 * u)
        if item.get("sub"):
            fs = _font("Inter-var.ttf", int(28 * u), 500)
            _shadow_text(img, (W // 2, y + int(4 * u)), "— " + item["sub"], fs, (226, 196, 120, 255), "mm", 3)
    elif k == "note":
        fs = _font("Inter-var.ttf", int(26 * u), 500)
        _shadow_text(img, (int(60 * u), int(52 * u)), item["text"], fs, (240, 232, 215, 235), "la", 3)
    elif k == "end":
        fs = _font("Inter-var.ttf", int(28 * u), 500)
        _shadow_text(img, (W // 2, int(H - 90 * u)), item["text"], fs, (240, 232, 215, 255), "mm", 4)
    else:
        raise Stop("unknown text kind %r (title, lower_third, quote, note, end)" % k)
    img.save(path)
    return path


XF = {"crossfade": "fade", "dip_to_black": "fadeblack", "wipe": "wipeleft"}


def assemble(scenes, tl, clips, qs, dirs, cfg, quality, log=None):
    log = log or logger()
    W, H = qs["res"]
    fps = qs["fps"]
    odir = os.path.join(dirs["renders"], quality, "overlays")
    os.makedirs(odir, exist_ok=True)
    args = ["ffmpeg", "-y", "-v", "error"]
    for sc in scenes:
        if sc["id"] not in clips:
            raise Stop("scene %s has no rendered clip" % sc["id"])
        args += ["-i", clips[sc["id"]]]
    n = len(scenes)
    fl = []
    for i in range(n):
        fl.append("[%d:v]fps=%d,settb=AVTB,format=yuv420p[c%d]" % (i, fps, i))
    cur, length = "[c0]", scenes[0]["frames"] / fps
    for i in range(1, n):
        prev = scenes[i - 1]
        T = {"cut": 0, "fade_out": 0}.get(prev.get("transition", "cut"), None)
        out = "[x%d]" % i
        d_i = scenes[i]["frames"] / fps
        if T == 0:
            fl.append("%s[c%d]concat=n=2:v=1:a=0%s" % (cur, i, out))
            length += d_i
        else:
            import scene_generator
            T = scene_generator.OVERLAP[prev["transition"]]
            fl.append("%s[c%d]xfade=transition=%s:duration=%.3f:offset=%.3f%s"
                      % (cur, i, XF.get(prev["transition"], "fade"), T, length - T, out))
            length += d_i - T
        cur = out
    g = cfg["grade"]
    fl.append("%seq=contrast=%.3f:saturation=%.3f,vignette=angle=%.3f,fade=t=in:st=0:d=0.6,fade=t=out:st=%.3f:d=1.0[g0]"
              % (cur, g["contrast"], g["saturation"], 0.35 + g["vignette"], max(0, length - 1.0)))
    base = "[g0]"
    k = n
    ov_count = 0
    starts = {sc["id"]: st for sc, st, d, ov in tl}
    for sc in scenes:
        for j, item in enumerate(sc.get("text", [])):
            at = starts[sc["id"]] + float(item.get("at", 0))
            dur = float(item.get("dur", 3.0))
            png = overlay_png(item, W, H, os.path.join(odir, "%s_%d.png" % (sc["id"], j)))
            args += ["-loop", "1", "-framerate", str(fps), "-t", "%.3f" % dur, "-i", png]
            fl.append("[%d:v]format=rgba,fade=t=in:st=0:d=0.35:alpha=1,fade=t=out:st=%.3f:d=0.35:alpha=1,"
                      "setpts=PTS-STARTPTS+%.3f/TB[o%d]" % (k, max(0, dur - 0.35), at, k))
            fl.append("%s[o%d]overlay=0:0:enable='between(t,%.3f,%.3f)':eof_action=pass[b%d]" % (base, k, at, at + dur, k))
            base = "[b%d]" % k
            k += 1
            ov_count += 1
    srt = os.path.join(dirs["final"], "subtitles.srt")
    if cfg["subtitles"]["burn"]:
        fl.append("%ssubtitles='%s'[vout]" % (base, srt.replace("'", r"\'")))
    else:
        fl.append("%snull[vout]" % base)
    a_in = k
    args += ["-i", os.path.join(dirs["final"], "mix.wav")]
    s_in = k + 1
    args += ["-i", srt]
    m_in = k + 2
    args += ["-i", os.path.join(dirs["final"], "chapters.ffmeta")]
    enc = render_engine.encoder(cfg, log)
    v = cfg["profile"]["video"]
    out = os.path.join(dirs["final"], "candidate_%s.mp4" % quality)
    cmd = args + ["-filter_complex", ";".join(fl), "-map", "[vout]", "-map", "%d:a" % a_in]
    if not cfg["subtitles"]["burn"]:
        cmd += ["-map", "%d:s" % s_in, "-c:s", "mov_text", "-metadata:s:s:0", "language=eng"]
    cmd += ["-map_metadata", str(m_in), "-map_chapters", str(m_in)]
    def tail(e):
        return render_engine.encode_args(e, "final") + [
            "-pix_fmt", v.get("pixel_format", "yuv420p"), "-r", str(fps), "-c:a", v.get("audio_codec", "aac"),
            "-b:a", v.get("audio_bitrate", "192k"), "-t", "%.3f" % length, "-movflags", "+faststart", out]
    log.info("assembling %d scenes, %d overlays, %.1f s, encoder %s", n, ov_count, length, enc)
    r = subprocess.run(cmd + tail(enc), capture_output=True, text=True)
    if r.returncode and enc != "libx264":
        log.warning("%s failed (%s); trying libx264", enc, r.stderr[-200:])
        r = subprocess.run(cmd + tail("libx264"), capture_output=True, text=True)
    if r.returncode:
        raise Stop("assembly failed: " + r.stderr[-1500:])
    return out, length
