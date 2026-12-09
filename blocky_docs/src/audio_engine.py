"""Audio: narration per scene (modular TTS), music bed, sound effects, ducking and loudness.

Narration providers (config voice.provider, then voice.fallbacks in order):
  edge        free, online: Microsoft neural voices, exact word timings (default)
  kokoro      free, offline (downloads ~340 MB once)
  macos_say   free, offline, Mac only (the system `say` voices)
  elevenlabs  paid: reads ELEVENLABS_API_KEY from the environment or keys.env (never stored here). It is used
              only when chosen in settings.yaml; voice.elevenlabs.monthly_character_limit stops a run that would
              go over the plan you set.
One recording per scene: output/<project>/narration/<scene>.wav (48 kHz mono) + <scene>.json
{text, seconds, words: [{w, start, end}], provider, voice}. A scene is re-recorded only if its text or voice
changed. Word times come from the provider when it gives them (edge) or are spread over the spoken part.

Mix: narration + sound effects + music (assets/audio/music/<mood>/ tracks if you add some, otherwise a quiet
generated pad), music ducked under the voice, then two-pass loudness normalisation to loudness.lufs.
Stems are kept (voice/music) so quality_control can measure that the music stays under the narration.
Built-in synthetic effects (no files needed): @rain, @wind, @march.
"""
import asyncio
import hashlib
import json
import os
import re
import subprocess
import sys
import tempfile

import numpy as np
import soundfile as sf

from common import ASSETS, REPO, SFX_DIR, Stop, logger, read_json, write_json

SR = 48000


# ---------------------------------------------------------------- narration

def _to_wav(src, dst):
    r = subprocess.run(["ffmpeg", "-y", "-v", "error", "-i", src, "-ac", "1", "-ar", str(SR), "-c:a", "pcm_s16le", dst],
                       capture_output=True, text=True)
    if r.returncode:
        raise RuntimeError("could not convert the voice file: " + r.stderr[-300:])


def tts_edge(text, voice, speed, wav):
    import edge_tts
    from edge_tts import network
    ca = os.environ.get("SSL_CERT_FILE")
    if ca and os.path.exists(ca) and not getattr(network, "_blocky_ca", False):
        network.SSL_CTX.load_verify_locations(ca)        # add a machine's own certificates (checks stay on)
        network._blocky_ca = True
    proxy = os.environ.get("HTTPS_PROXY") or os.environ.get("https_proxy") or None
    words, audio = [], bytearray()

    async def go():
        com = edge_tts.Communicate(text, voice, rate="%+d%%" % round((speed - 1) * 100), boundary="WordBoundary",
                                   proxy=proxy)
        async for ch in com.stream():
            if ch["type"] == "audio":
                audio.extend(ch["data"])
            elif ch["type"] == "WordBoundary":
                s = ch["offset"] / 1e7
                words.append({"w": ch["text"], "start": round(s, 3), "end": round(s + ch["duration"] / 1e7, 3)})
    asyncio.run(go())
    if len(audio) < 2000:
        raise RuntimeError("the online voice sent back nothing")
    with tempfile.NamedTemporaryFile(suffix=".mp3", delete=False) as f:
        f.write(audio)
    _to_wav(f.name, wav)
    os.remove(f.name)
    return words


def tts_macos_say(text, voice, speed, wav):
    if sys.platform != "darwin":
        raise RuntimeError("macos_say works only on a Mac")
    with tempfile.TemporaryDirectory() as d:
        aiff = os.path.join(d, "v.aiff")
        r = subprocess.run(["say", "-v", voice, "-r", str(int(175 * speed)), "-o", aiff, text], capture_output=True, text=True)
        if r.returncode:
            raise RuntimeError(r.stderr[-200:])
        _to_wav(aiff, wav)
    return None


def _repo_provider(name):
    def f(text, voice, speed, wav):
        sys.path.insert(0, REPO)
        from audio_tools import make_voice      # elevenlabs reads its key itself (environment or keys.env)
        with tempfile.TemporaryDirectory() as d:
            path = make_voice.PROVIDERS[name](text, voice, speed, d)
            _to_wav(path, wav)
        return None
    return f


PROVIDERS = {"edge": tts_edge, "macos_say": tts_macos_say, "kokoro": _repo_provider("kokoro"),
             "elevenlabs": _repo_provider("elevenlabs")}


def spoken_span(wav, thresh_db=-38):
    a, sr = sf.read(wav, dtype="float32")
    if a.ndim > 1:
        a = a.mean(axis=1)
    hop = sr // 100
    n = len(a) // hop
    if n == 0:
        return 0.0, len(a) / sr
    rms = np.sqrt((a[:n * hop].reshape(n, hop) ** 2).mean(axis=1) + 1e-12)
    loud = np.where(20 * np.log10(rms) > thresh_db)[0]
    if not len(loud):
        return 0.0, len(a) / sr
    return loud[0] / 100.0, (loud[-1] + 1) / 100.0


def spread_words(text, wav):
    toks = text.split()
    s, e = spoken_span(wav)
    weight = [len(re.sub(r"\W", "", t)) + 2 + (3 if re.search(r"[.,;:!?]$", t) else 0) for t in toks]
    tot = float(sum(weight)) or 1.0
    out, t = [], s
    for tok, w in zip(toks, weight):
        d = (e - s) * w / tot
        out.append({"w": re.sub(r"^[\"'“(]+|[\"'”).,;:!?]+$", "", tok), "start": round(t, 3), "end": round(t + d * 0.85, 3)})
        t += d
    return out


def trim(wav):
    """Cut leading/trailing silence so scene timing is exact; returns (seconds, shift applied)."""
    s, e = spoken_span(wav)
    a, sr = sf.read(wav, dtype="float32")
    s0, e0 = max(0, int((s - 0.03) * sr)), min(len(a), int((e + 0.08) * sr))
    sf.write(wav, a[s0:e0], sr, subtype="PCM_16")
    return (e0 - s0) / sr, s0 / sr


def record_all(script, dirs, cfg, log=None):
    """Narration for every scene with words. Returns {scene_id: info}."""
    log = log or logger()
    v = cfg["voice"]
    lang = script.get("language", cfg["language"])
    speed = script.get("voice", {}).get("speed", v.get("speed", 1.0))
    order = [script.get("voice", {}).get("provider", v["provider"])] + [p for p in v.get("fallbacks", []) if p]
    order = list(dict.fromkeys(order))
    if "elevenlabs" in order[:1]:
        chars = sum(len(s.get("narration", "")) for s in script["scenes"])
        lim = v["elevenlabs"].get("monthly_character_limit", 0)
        if lim and chars > lim:
            raise Stop("ElevenLabs: this script has %d characters, above your configured limit of %d. Raise the limit "
                       "in settings.yaml only if your plan allows it (it costs money), or use the free edge voice." % (chars, lim))
    out = {}
    for sc in script["scenes"]:
        text = (sc.get("narration") or "").strip()
        if not text:
            continue
        wav = os.path.join(dirs["narration"], sc["id"] + ".wav")
        meta = os.path.join(dirs["narration"], sc["id"] + ".json")
        last_err = None
        for prov in order:
            voice = script.get("voice", {}).get("voice") or v.get(prov, {}).get(lang)
            key = hashlib.sha1(json.dumps([text, prov, voice, speed]).encode()).hexdigest()[:12]
            if os.path.exists(meta) and os.path.exists(wav):
                m = read_json(meta)
                if m.get("key") == key:
                    out[sc["id"]] = m
                    break
            try:
                words = PROVIDERS[prov](text, voice, speed, wav)
                secs, shift = trim(wav)
                if words:
                    words = [{"w": w["w"], "start": round(max(0, w["start"] - shift), 3),
                              "end": round(max(0, w["end"] - shift), 3)} for w in words]
                else:
                    words = spread_words(text, wav)
                m = {"text": text, "seconds": round(secs, 3), "words": words, "provider": prov, "voice": voice,
                     "speed": speed, "key": key}
                write_json(meta, m)
                out[sc["id"]] = m
                log.info("narration %s: %.1f s (%s, %s)", sc["id"], secs, prov, voice)
                break
            except Exception as e:      # try the next provider, but say so
                last_err = e
                log.warning("narration %s: %s failed (%s); trying the next voice", sc["id"], prov, str(e)[:160])
        else:
            raise Stop("no voice provider worked for %s: %s" % (sc["id"], last_err))
    return out


# ---------------------------------------------------------------- music + effects

def _read(path):
    r = subprocess.run(["ffmpeg", "-v", "error", "-i", path, "-ac", "1", "-ar", str(SR), "-f", "f32le", "-"],
                       capture_output=True)
    if r.returncode:
        raise Stop("could not read sound file %s" % path)
    return np.frombuffer(r.stdout, np.float32).copy()


def db(x):
    return 10 ** (x / 20.0)


def lowpass(x, k):
    ker = np.exp(-np.arange(0, k * 6) / float(k)).astype(np.float32)
    return np.convolve(x, ker / ker.sum(), mode="same")


def pad_bed(seconds, mood, seed=3):
    """A quiet generated pad (slow drifting low tones + soft noise); used when you have no music track."""
    n = int(seconds * SR)
    t = np.arange(n, dtype=np.float32) / SR
    rng = np.random.default_rng(seed)
    notes = {"tense": [55.0, 82.41, 110.0, 130.81, 164.81], "calm": [65.41, 98.0, 164.81, 196.0],
             "epic": [55.0, 82.41, 110.0, 164.81, 220.0]}.get(mood, [65.41, 98.0, 164.81])
    out = np.zeros(n, np.float32)
    for i, f in enumerate(notes):
        lfo = 0.55 + 0.45 * np.sin(2 * np.pi * (0.03 + 0.017 * i) * t + rng.uniform(0, 6.28))
        out += (np.sin(2 * np.pi * f * t) + 0.3 * np.sin(2 * np.pi * f * 2.003 * t)) * lfo / len(notes)
    if mood in ("tense", "epic"):          # a slow low pulse, like a distant drum
        beat = (np.sin(2 * np.pi * 0.9 * t) > 0.96).astype(np.float32)
        out += lowpass(beat * rng.normal(0, 1, n).astype(np.float32), 300) * 6 * np.sin(2 * np.pi * 50 * t)
    noise = lowpass(rng.normal(0, 1, n).astype(np.float32), 400) * 0.6
    out = out * 0.8 + noise * 0.2
    return out / (np.abs(out).max() + 1e-9)


def synth(name, seconds, seed=1):
    n = int(seconds * SR)
    rng = np.random.default_rng(seed)
    t = np.arange(n, dtype=np.float32) / SR
    if name == "@rain":
        x = rng.normal(0, 1, n).astype(np.float32)
        x = x - lowpass(x, 6)                                   # hiss
        drops = (rng.random(n) > 0.9993).astype(np.float32) * rng.normal(0, 3, n).astype(np.float32)
        x = x * 0.5 + lowpass(drops, 3)
        return x / (np.abs(x).max() + 1e-9)
    if name == "@wind":
        x = lowpass(rng.normal(0, 1, n).astype(np.float32), 160)
        x *= 0.6 + 0.4 * np.sin(2 * np.pi * 0.11 * t + 1.0) * np.sin(2 * np.pi * 0.037 * t)
        return x / (np.abs(x).max() + 1e-9)
    if name == "@march":            # many feet on soft ground: thuds around 2 steps per second, loosely in time
        x = np.zeros(n, np.float32)
        for k in range(14):
            per = 1 / (1.9 + rng.uniform(-0.08, 0.08))
            ph = rng.uniform(0, per)
            for s in np.arange(ph, seconds, per):
                i = int((s + rng.normal(0, 0.02)) * SR)
                L = int(0.09 * SR)
                if 0 <= i < n - L:
                    x[i:i + L] += rng.normal(0, 1, L).astype(np.float32) * np.exp(-np.arange(L) / (0.018 * SR))
        x = lowpass(x, 12)
        return x / (np.abs(x).max() + 1e-9)
    raise Stop("unknown built-in sound %r (have @rain, @wind, @march)" % name)


def sfx_clip(name, seconds_left, loop, seed):
    if name.startswith("@"):
        return synth(name, max(0.1, seconds_left), seed)
    p = os.path.join(SFX_DIR, name + ".wav")
    if not os.path.exists(p):           # numbered takes (step_grass_0.wav, _1, ...): pick one by seed
        takes = sorted(f for f in os.listdir(SFX_DIR) if re.fullmatch(re.escape(name) + r"_\d+\.wav", f))
        if takes:
            p = os.path.join(SFX_DIR, takes[int(seed) % len(takes)])
    if not os.path.exists(p):
        have = sorted({re.sub(r"_\d+$", "", f[:-4]) for f in os.listdir(SFX_DIR) if f.endswith(".wav")})
        raise Stop("no sound called %r in assets/sfx (have: %s)" % (name, ", ".join(have)))
    a = _read(p)
    if loop and len(a):
        reps = int(seconds_left * SR / len(a)) + 1
        a = np.tile(a, reps)[:int(seconds_left * SR)]
    return a / (np.abs(a).max() + 1e-9)


def music_track(seconds, mood):
    folder = os.path.join(ASSETS, "audio", "music", mood)
    files = sorted(f for f in os.listdir(folder) if f.lower().endswith((".mp3", ".wav", ".ogg", ".m4a", ".flac"))) \
        if os.path.isdir(folder) else []
    if not files:
        return pad_bed(seconds, mood) * 0.5, "generated pad (add your own tracks in assets/audio/music/%s/)" % mood
    m = _read(os.path.join(folder, files[0]))
    n = int(seconds * SR)
    if len(m) < n:
        m = np.tile(m, n // len(m) + 1)
    return m[:n] / (np.abs(m).max() + 1e-9), files[0]


def envelope(x, attack=0.05, release=0.45):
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


def mix(scenes, tl, dirs, cfg, mood="tense", log=None):
    """Write final/mix.wav (normalised) + stems; returns a dict for the QC report."""
    log = log or logger()
    total = tl[-1][1] + tl[-1][2]
    n = int(total * SR) + 1
    vo = np.zeros(n, np.float32)
    for sc, start, dur, ov in tl:
        p = os.path.join(dirs["narration"], sc["id"] + ".wav")
        if sc.get("narration", "").strip():
            if not os.path.exists(p):
                raise Stop("%s: narration file missing (run the voice step)" % sc["id"])
            a, _ = sf.read(p, dtype="float32")
            i = int((start + cfg["voice"]["lead_in"]) * SR)
            a = a[:max(0, n - i)]
            vo[i:i + len(a)] += a
    fx = np.zeros(n, np.float32)
    for k, (sc, start, dur, ov) in enumerate(tl):
        for j, e in enumerate(sc.get("sfx", [])):
            name, at = e[0], float(e[1])
            gain = e[2] if len(e) > 2 else cfg["music"]["sfx_db"]
            loop = bool(e[3]) if len(e) > 3 else False
            left = dur - at
            a = sfx_clip(name, left, loop, seed=k * 31 + j) * db(gain)
            if loop:     # soft edges for beds that cover the whole scene
                f = min(len(a), int(0.4 * SR))
                ramp = np.linspace(0, 1, f, dtype=np.float32)
                a[:f] *= ramp
                a[len(a) - f:] *= ramp[::-1]
            i = int((start + at) * SR)
            a = a[:max(0, n - i)]
            fx[i:i + len(a)] += a
    mus, what = music_track(total, mood)
    mus = mus[:n] if len(mus) >= n else np.pad(mus, (0, n - len(mus)))
    duck = db(-cfg["music"]["duck_db"] * envelope(vo))
    fade = np.minimum(1, np.minimum(np.arange(n) / (1.5 * SR), (n - np.arange(n)) / (2.5 * SR))).astype(np.float32)
    music = mus * db(cfg["music"]["volume_db"]) * duck * fade
    out = vo + fx + music
    raw = os.path.join(dirs["final"], "mix_raw.wav")
    sf.write(raw, np.stack([out, out], 1), SR, subtype="FLOAT")
    sf.write(os.path.join(dirs["final"], "stem_voice.wav"), vo, SR, subtype="FLOAT")
    sf.write(os.path.join(dirs["final"], "stem_music.wav"), music, SR, subtype="FLOAT")
    dst = os.path.join(dirs["final"], "mix.wav")
    loudnorm(raw, dst, cfg)
    os.remove(raw)
    log.info("audio mix: %.1f s, music: %s", total, what)
    return {"seconds": round(total, 2), "music": what}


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
