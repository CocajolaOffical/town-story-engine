"""The edit: scene timing from the voice, pictures + transitions -> video, voice + music + sounds -> audio, one MP4.

    <project>/<lang>/out_16x9.mp4 (or out_9x16.mp4)   H.264 + AAC, 1080p, 30 fps, audio at -14 LUFS
    <project>/<lang>/subtitles.srt / .vtt               (also inside the MP4 as a subtitle track for long videos)
    <project>/<lang>/timeline.json                      when each scene starts (chapters, checks)
    <project>/<lang>/sheet.jpg                          one picture per scene, to look at quickly

Music: put your own royalty-free tracks in docu/music/<mood>/ (moods in config: history "tense", finance "calm"),
or name one in the script ("music": "file.mp3"). Without a track, a quiet generated pad is used (so the video is
never silent between words); listen to it and replace it if you don't like it.
"""
import json
import os
import subprocess
import time

import numpy as np
import soundfile as sf
from PIL import Image

import scenes
import subtitles
import voice
from common import ROOT, Stop, load_config, load_style, size_for, write_json

SR = 48000
SFX = os.path.join(ROOT, "assets", "sfx")


def plan(s, proj, lang, cfg):
    """[(scene, start, dur, lead)] from the recorded voice."""
    t, out = 0.0, []
    vt = voice.timings(s, proj, lang)
    missing = [k for k, v in vt.items() if v is None and _has_words(s, k)]
    if missing:
        raise Stop("no voice yet for %s: run python docu/run.py voice <project>" % ", ".join(missing))
    short = s["format"] == "short"
    for i, sc in enumerate(s["scenes"]):
        lead = 0.12 if i == 0 else (0.18 if short else 0.3)
        tail = 0.2 if short else (0.25 if sc.get("section") == "hook" else 0.45)
        dur = max(sc.get("min_seconds", 0.0), lead + (vt.get(sc["id"]) or 0.0) + tail)
        if i == len(s["scenes"]) - 1:
            dur += 1.2                                    # let the last picture breathe
        out.append((sc, round(t, 3), round(dur, 3), lead))
        t += dur
    return out


def _has_words(s, sid):
    return any(sc["id"] == sid and sc.get("narration", "").strip() for sc in s["scenes"])


def transition(sc, s, i):
    if i == 0:
        return "cut", 0.0
    kind = sc.get("transition") or ("crossfade" if s["format"] != "short" else "cut")
    T = {"cut": 0.0, "crossfade": 0.5, "dip": 0.7, "slide": 0.45}.get(kind, 0.5)
    if s["format"] == "short":
        T *= 0.6
    return kind, T


def blend(a, b, kind, k, W):
    if kind == "dip":
        return (a * (1 - 2 * k)).astype(np.uint8) if k < 0.5 else (b * (2 * k - 1)).astype(np.uint8)
    if kind == "slide":
        e = scenes.ease(k)
        dx = int(W * e)
        out = np.empty_like(a)
        out[:, :W - dx] = a[:, dx:]
        out[:, W - dx:] = b[:, :dx]
        return out
    return (a.astype(np.float32) * (1 - k) + b.astype(np.float32) * k).astype(np.uint8)


def render_video(s, proj, lang, assets, out_path, cfg, scale=1.0, fps=None, only=None):
    size = tuple(int(round(x * scale / 2)) * 2 for x in size_for(s["format"], cfg))
    W, H = size
    fps = fps or cfg["video"]["fps"]
    st = load_style(cfg["style"].get(s["category"], s["category"]))
    tl = plan(s, proj, lang, cfg)
    R, O = [], []
    for sc, start, dur, lead in tl:
        words = voice.load_words(proj, lang, sc["id"])
        R.append(scenes.Scene(sc, dur, size, st, s, assets, words, lead))
        O.append(scenes.TextOverlay(sc, size, st))
    trans = [transition(sc, s, i) for i, (sc, *_r) in enumerate(tl)]
    fin = scenes.Finish(size, st.get("photo_grade") or {})
    caps = None
    if cfg["subtitles"].get(s["format"]) == "burned":
        toks = subtitles.video_tokens(s, [(sc, start, lead) for sc, start, dur, lead in tl],
                                      lambda sid: voice.load_words(proj, lang, sid))
        caps = scenes.Captions(subtitles.groups(toks), size, st)
    total = tl[-1][1] + tl[-1][2]
    n = int(round(total * fps))
    frames = range(n) if only is None else only
    proc = None
    if out_path:
        proc = subprocess.Popen(["ffmpeg", "-y", "-v", "error", "-f", "rawvideo", "-pix_fmt", "rgb24", "-s", "%dx%d" % size,
                                 "-r", str(fps), "-i", "-", "-c:v", "libx264", "-preset", cfg["video"]["preset"],
                                 "-crf", str(cfg["video"]["crf"]),
                                 "-maxrate", "%dM" % cfg["video"].get("max_mbps", 12),
                                 "-bufsize", "%dM" % (2 * cfg["video"].get("max_mbps", 12)), "-pix_fmt", "yuv420p", "-movflags", "+faststart",
                                 out_path], stdin=subprocess.PIPE)
    k, t0, grabbed = 0, time.time(), {}
    for fi in frames:
        T = fi / fps
        while k + 1 < len(tl) and T >= tl[k + 1][1]:
            k += 1
        sc, start, dur, lead = tl[k]
        img = O[k].apply(R[k].frame(T - start), T - start, dur)
        # transition into the next scene / from the previous one (centred on the cut)
        if k + 1 < len(tl):
            kind, Tt = trans[k + 1]
            b = tl[k + 1][1]
            if Tt and T > b - Tt / 2:
                nxt = O[k + 1].apply(R[k + 1].frame(T - b), T - b, tl[k + 1][2])
                img = blend(img, nxt, kind, (T - (b - Tt / 2)) / Tt, W)
        kind, Tt = trans[k]
        if Tt and T < start + Tt / 2 and k > 0:
            ps, pd = tl[k - 1][1], tl[k - 1][2]
            prev = O[k - 1].apply(R[k - 1].frame(T - ps), T - ps, pd)
            img = blend(prev, img, kind, (T - (start - Tt / 2)) / Tt, W)
        img = fin(img)
        if caps:
            img = caps.apply(img, T)
        if proc:
            proc.stdin.write(np.ascontiguousarray(img).tobytes())
        else:
            grabbed[fi] = img
        if proc and fi % (fps * 10) == 0 and fi:
            el = time.time() - t0
            print("  video %3d%%  (%.0f s left)" % (100 * fi / n, el / fi * (n - fi)), flush=True)
    if proc:
        proc.stdin.close()
        if proc.wait():
            raise Stop("FFmpeg could not write the video")
    return tl, grabbed


# ---------------------------------------------------------------- audio

def _read(path):
    r = subprocess.run(["ffmpeg", "-v", "error", "-i", path, "-ac", "1", "-ar", str(SR), "-f", "f32le", "-"],
                       capture_output=True)
    if r.returncode:
        raise Stop("could not read sound file %s" % path)
    return np.frombuffer(r.stdout, np.float32).copy()


def _db(x):
    return 10 ** (x / 20.0)


def pad_bed(seconds, mood, seed=3):
    """A quiet generated pad (no melody): a few soft tones that drift, plus filtered noise."""
    n = int(seconds * SR)
    t = np.arange(n, dtype=np.float32) / SR
    rng = np.random.default_rng(seed)
    notes = {"tense": [55.0, 82.41, 130.81, 164.81], "calm": [65.41, 98.0, 164.81, 196.0]}.get(mood, [65.41, 98.0, 164.81])
    out = np.zeros(n, np.float32)
    for i, f in enumerate(notes):
        lfo = 0.55 + 0.45 * np.sin(2 * np.pi * (0.03 + 0.017 * i) * t + rng.uniform(0, 6.28))
        out += (np.sin(2 * np.pi * f * t) + 0.3 * np.sin(2 * np.pi * f * 2.003 * t)) * lfo / len(notes)
    noise = rng.normal(0, 1, n).astype(np.float32)
    k = np.exp(-np.arange(0, 2400) / 400.0).astype(np.float32)
    noise = np.convolve(noise, k / k.sum(), mode="same") * 0.6
    out = out * 0.8 + noise * 0.2
    return out / (np.abs(out).max() + 1e-9)


def music_track(s, seconds, cfg):
    mood = cfg["music"]["mood"].get(s["category"], "calm")
    folder = os.path.join(ROOT, cfg["music"]["folder"], mood)
    files = sorted(f for f in os.listdir(folder) if f.lower().endswith((".mp3", ".wav", ".ogg", ".m4a", ".flac"))) \
        if os.path.isdir(folder) else []
    pick = s.get("music")
    if pick:
        path = pick if os.path.isabs(pick) else os.path.join(folder, pick)
        if not os.path.exists(path):
            raise Stop("music file not found: %s" % path)
    elif files:
        path = os.path.join(folder, files[0])
    else:
        return pad_bed(seconds, mood) * 0.5, "generated pad (no track in %s)" % os.path.relpath(folder, ROOT)
    m = _read(path)
    n = int(seconds * SR)
    if len(m) < n:
        m = np.tile(m, n // len(m) + 1)
    return m[:n] / (np.abs(m).max() + 1e-9), os.path.basename(path)


def envelope(x, attack=0.05, release=0.45):
    """0..1: where the voice is speaking (smoothed)."""
    hop = SR // 100
    nfr = len(x) // hop + 1
    pad = np.zeros(nfr * hop, np.float32)
    pad[:len(x)] = np.abs(x)
    rms = np.sqrt((pad.reshape(nfr, hop) ** 2).mean(1))
    on = (rms > 0.01).astype(np.float32)
    env, a, r = np.zeros_like(on), np.exp(-1 / (attack * 100)), np.exp(-1 / (release * 100))
    v = 0.0
    for i, o in enumerate(on):
        v = o + (v - o) * (a if o > v else r)
        env[i] = v
    return np.repeat(env, hop)[:len(x)]


def mix_audio(s, proj, lang, tl, out_wav, cfg):
    total = tl[-1][1] + tl[-1][2]
    n = int(total * SR) + 1
    vo = np.zeros(n, np.float32)
    for sc, start, dur, lead in tl:
        p = os.path.join(proj, lang, "voice", sc["id"] + ".wav")
        if os.path.exists(p) and sc.get("narration", "").strip():
            a, sr = sf.read(p, dtype="float32")
            i = int((start + lead) * SR)
            a = a[:max(0, n - i)]
            vo[i:i + len(a)] += a
    fx = np.zeros(n, np.float32)
    for sc, start, dur, lead in tl:
        for name, at in sc.get("sfx", []):
            p = os.path.join(SFX, name + ".wav")
            if not os.path.exists(p):
                raise Stop("%s: no sound called %r in assets/sfx" % (sc["id"], name))
            a = _read(p) * _db(-9)
            i = int((start + at) * SR)
            a = a[:max(0, n - i)]
            fx[i:i + len(a)] += a
    mus, what = music_track(s, total, cfg)
    mus = mus[:n] if len(mus) >= n else np.pad(mus, (0, n - len(mus)))
    duck = _db(-cfg["music"]["duck_db"] * envelope(vo))
    fade = np.minimum(1, np.minimum(np.arange(n) / (1.5 * SR), (n - np.arange(n)) / (2.5 * SR))).astype(np.float32)
    mix = vo + fx + mus * _db(cfg["music"]["volume_db"]) * duck * fade
    raw = out_wav + ".raw.wav"
    sf.write(raw, np.stack([mix, mix], 1), SR, subtype="FLOAT")
    loudnorm(raw, out_wav, cfg)
    os.remove(raw)
    return what


def loudnorm(src, dst, cfg):
    L, TP = cfg["loudness"]["lufs"], cfg["loudness"]["true_peak"]
    f = "loudnorm=I=%s:TP=%s:LRA=11" % (L, TP)
    r = subprocess.run(["ffmpeg", "-hide_banner", "-i", src, "-af", f + ":print_format=json", "-f", "null", "-"],
                       capture_output=True, text=True)
    txt = r.stderr
    m = json.loads(txt[txt.rindex("{"):txt.rindex("}") + 1])
    f2 = (f + ":measured_I=%s:measured_TP=%s:measured_LRA=%s:measured_thresh=%s:offset=%s:linear=true"
          % (m["input_i"], m["input_tp"], m["input_lra"], m["input_thresh"], m["target_offset"]))
    r = subprocess.run(["ffmpeg", "-y", "-v", "error", "-i", src, "-af", f2, "-ar", str(SR), "-c:a", "pcm_s16le", dst],
                       capture_output=True, text=True)
    if r.returncode:
        raise Stop("loudness step failed: " + r.stderr[-300:])


# ---------------------------------------------------------------- all together

def render(s, proj, lang, assets, cfg=None, preview=False):
    cfg = cfg or load_config()
    d = os.path.join(proj, lang)
    os.makedirs(d, exist_ok=True)
    tag = "9x16" if s["format"] == "short" else "16x9"
    silent = os.path.join(d, "video_silent.mp4")
    scale = 0.5 if preview else 1.0
    t0 = time.time()
    tl, _ = render_video(s, proj, lang, assets, silent, cfg, scale=scale, fps=15 if preview else None)
    print("  pictures done in %.0f s" % (time.time() - t0))
    wav = os.path.join(d, "mix.wav")
    music = mix_audio(s, proj, lang, tl, wav, cfg)
    toks = subtitles.video_tokens(s, [(sc, start, lead) for sc, start, dur, lead in tl],
                                  lambda sid: voice.load_words(proj, lang, sid))
    cs = subtitles.cues(toks)
    srt, vtt = os.path.join(d, "subtitles.srt"), os.path.join(d, "subtitles.vtt")
    open(srt, "w", encoding="utf8").write(subtitles.srt(cs))
    open(vtt, "w", encoding="utf8").write(subtitles.vtt(cs))
    out = os.path.join(d, ("preview_%s.mp4" if preview else "out_%s.mp4") % tag)
    cmd = ["ffmpeg", "-y", "-v", "error", "-i", silent, "-i", wav]
    burned = cfg["subtitles"].get(s["format"]) == "burned"
    if not burned:
        cmd += ["-i", srt, "-map", "0:v", "-map", "1:a", "-map", "2:s", "-c:s", "mov_text",
                "-metadata:s:s:0", "language=" + {"en": "eng", "fr": "fre"}.get(lang, "und")]
    cmd += ["-c:v", "copy", "-c:a", "aac", "-b:a", "192k", "-movflags", "+faststart", out]
    r = subprocess.run(cmd, capture_output=True, text=True)
    if r.returncode:
        raise Stop("could not join picture and sound: " + r.stderr[-300:])
    os.remove(silent)
    write_json({"scenes": [{"id": sc["id"], "start": start, "dur": dur, "lead": lead, "chapter": sc.get("chapter"),
                            "section": sc.get("section")} for sc, start, dur, lead in tl],
                "total": tl[-1][1] + tl[-1][2], "music": music, "video": os.path.basename(out),
                "subtitles": "burned" if burned else "track + files"}, os.path.join(d, "timeline.json"))
    sheet(s, proj, lang, assets, cfg, tl)
    return out, music


def sheet(s, proj, lang, assets, cfg, tl=None):
    """One frame from the middle of each scene, in a grid: sheet.jpg."""
    fps = cfg["video"]["fps"]
    tl = tl or plan(s, proj, lang, cfg)
    picks = [int((start + dur * 0.6) * fps) for sc, start, dur, lead in tl]
    _, got = render_video(s, proj, lang, assets, None, cfg, scale=0.25, only=picks)
    ims = [Image.fromarray(got[p]) for p in picks]
    w, h = ims[0].size
    cols = 6 if w < h else 4
    rows = (len(ims) + cols - 1) // cols
    out = Image.new("RGB", (cols * w, rows * h), (20, 20, 20))
    for i, im in enumerate(ims):
        out.paste(im, ((i % cols) * w, (i // cols) * h))
    path = os.path.join(proj, lang, "sheet.jpg")
    out.save(path, quality=88)
    return path
