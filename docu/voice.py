"""Narration: one recording per scene, plus the time of every word (for subtitles and "wN" timings).

    <project>/<lang>/voice/<scene id>.wav     48 kHz mono
    <project>/<lang>/voice/<scene id>.json    {"text", "seconds", "words": [{"w", "start", "end"}], "provider", "voice"}

Providers (docu/config.json -> voice -> provider): edge (free, default: exact word times from Microsoft),
kokoro (free, offline) and elevenlabs (key in keys.env; paid above its free monthly minutes). For kokoro and
elevenlabs the word times are estimated from word lengths inside the spoken part (good to about a word).
If the chosen provider fails, the free ones are tried next. A scene is only re-recorded when its words change.
"""
import asyncio
import hashlib
import json
import os
import re
import subprocess
import tempfile

import numpy as np
import soundfile as sf

from common import Stop, load_config, read_json, write_json

SR = 48000


def _edge(text, voice, rate, wav):
    import edge_tts
    from edge_tts import network
    words, audio = [], bytearray()
    ca = os.environ.get("SSL_CERT_FILE")
    if ca and os.path.exists(ca) and not getattr(network, "_docu_ca", False):
        network.SSL_CTX.load_verify_locations(ca)        # a machine's own certificate list (checks stay on)
        network._docu_ca = True
    proxy = os.environ.get("HTTPS_PROXY") or os.environ.get("https_proxy") or None

    async def go():
        com = edge_tts.Communicate(text, voice, rate="%+d%%" % round((rate - 1) * 100), boundary="WordBoundary", proxy=proxy)
        async for ch in com.stream():
            if ch["type"] == "audio":
                audio.extend(ch["data"])
            elif ch["type"] == "WordBoundary":
                s = ch["offset"] / 1e7
                words.append({"w": ch["text"], "start": round(s, 3), "end": round(s + ch["duration"] / 1e7, 3)})
    asyncio.run(go())
    if len(audio) < 2000:
        raise RuntimeError("Microsoft sent back an empty voice file")
    with tempfile.NamedTemporaryFile(suffix=".mp3", delete=False) as f:
        f.write(audio)
    _to_wav(f.name, wav)
    os.remove(f.name)
    return words


def _other(provider, text, voice, rate, wav):
    from audio_tools import make_voice
    with tempfile.TemporaryDirectory() as d:
        path = make_voice.PROVIDERS[provider](text, voice, rate, d)
        _to_wav(path, wav)
    return estimate_words(text, wav)


def _to_wav(src, dst):
    r = subprocess.run(["ffmpeg", "-y", "-v", "error", "-i", src, "-ac", "1", "-ar", str(SR), "-c:a", "pcm_s16le", dst],
                       capture_output=True, text=True)
    if r.returncode:
        raise RuntimeError("could not convert the voice file: " + r.stderr[-300:])


def spoken_span(wav, thresh_db=-38):
    """(start, end) seconds of the part that isn't silence."""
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


def estimate_words(text, wav):
    """Word times spread by word length (plus a pause after punctuation) over the spoken part."""
    toks = text.split()
    if not toks:
        return []
    s, e = spoken_span(wav)
    weight = [len(re.sub(r"\W", "", t)) + 2 + (3 if re.search(r"[.,;:!?]$", t) else 0) for t in toks]
    tot = float(sum(weight))
    out, t = [], s
    for tok, w in zip(toks, weight):
        d = (e - s) * w / tot
        out.append({"w": re.sub(r"^[\"'“(]+|[\"'”).,;:!?]+$", "", tok), "start": round(float(t), 3),
                    "end": round(float(t + d * 0.85), 3)})
        t += d
    return out


def settings_for(s, lang, cfg):
    v = cfg["voice"]
    prov = v.get("provider", "edge")
    voice = s.get("voice") or _default_voice(prov, lang, s["category"], cfg)
    return prov, voice, float(v.get("speed", 1.0))


def record(s, proj, lang=None, cfg=None, force=False):
    """Record every scene that changed. -> {scene id: seconds}."""
    cfg = cfg or load_config()
    lang = lang or s.get("language", "en")
    prov, voice, rate = settings_for(s, lang, cfg)
    out = os.path.join(proj, lang, "voice")
    os.makedirs(out, exist_ok=True)
    timings = {}
    for sc in s["scenes"]:
        text = sc.get("narration", "").strip()
        wav, js = os.path.join(out, sc["id"] + ".wav"), os.path.join(out, sc["id"] + ".json")
        if not text:
            timings[sc["id"]] = 0.0
            continue
        key = hashlib.sha1(json.dumps([text, prov, voice, rate]).encode()).hexdigest()[:12]
        old = read_json(js)
        if old and old.get("key") == key and os.path.exists(wav) and not force:
            timings[sc["id"]] = old["seconds"]
            continue
        # the offline kokoro voice in audio_tools speaks English only: no French fallback to it
        order = [prov] + [p for p in (("edge", "kokoro") if lang == "en" else ("edge",)) if p != prov]
        words, used, err = None, None, []
        for p in order:
            vname = voice if p == prov else _default_voice(p, lang, s["category"], cfg)
            try:
                tmp = wav + ".tmp.wav"
                words = _edge(text, vname, rate, tmp) if p == "edge" else _other(p, text, vname, rate, tmp)
                os.replace(tmp, wav)
                used = (p, vname)
                break
            except Exception as e:  # noqa: BLE001  (try the next one)
                err.append("%s: %s" % (p, e))
        if used is None:
            raise Stop("no voice could be made for %s (%s). Check the internet connection." % (sc["id"], "; ".join(err)))
        if used[0] != prov:
            print("  %s: the %s voice failed, used %s instead" % (sc["id"], prov, used[0]))
        sec = sf.info(wav).duration
        write_json({"key": key, "text": text, "seconds": round(sec, 3), "words": words, "provider": used[0],
                    "voice": used[1]}, js)
        timings[sc["id"]] = round(sec, 3)
        print("  voice %s: %.1f s (%s)" % (sc["id"], sec, used[0]))
    return timings


def _default_voice(p, lang, cat, cfg):
    v = cfg["voice"].get(p)
    if isinstance(v, dict):
        return v.get(lang, {}).get(cat) if isinstance(v.get(lang), dict) else v.get(lang)
    return None


def load_words(proj, lang, sid):
    j = read_json(os.path.join(proj, lang, "voice", sid + ".json"))
    return j["words"] if j else []


def timings(s, proj, lang):
    """{scene id: seconds} from recordings already made (None if a scene has no recording yet)."""
    out = {}
    for sc in s["scenes"]:
        j = read_json(os.path.join(proj, lang, "voice", sc["id"] + ".json"))
        out[sc["id"]] = j["seconds"] if j else None
    return out
