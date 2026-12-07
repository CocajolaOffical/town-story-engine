"""Subtitles from the voice's word times: .srt and .vtt for long videos, short word groups burned into Shorts.

The words shown are the script's own words (with punctuation), matched in order to the voice's word times.
"""
import re
import unicodedata


def _letters(t):
    t = unicodedata.normalize("NFKD", t.lower())
    return "".join(c for c in t if c.isalnum())


def align(narration, words):
    """Script tokens -> [{"w": token, "start", "end"}] using the voice's word times.

    Matched by letter position (the voice reports the script's own words, sometimes several in one, like
    "August 1942"); if the letters differ, by relative position."""
    toks = narration.split()
    if not words or not toks:
        return []
    vpos, n = [], 0
    for w in words:
        vpos.append(n)
        n += len(_letters(w["w"]))
    tl = [_letters(t) for t in toks]
    same = "".join(tl) == "".join(_letters(w["w"]) for w in words)
    total_t = max(1, sum(len(x) for x in tl))
    out, p = [], 0
    for tok, let in zip(toks, tl):
        q = p if same else int(p / total_t * max(n, 1))
        k = max(0, next((i for i in range(len(words) - 1, -1, -1) if vpos[i] <= q), 0))
        out.append({"w": tok, "start": words[k]["start"], "end": words[k]["end"], "_k": k})
        p += len(let)
    i = 0
    while i < len(out):                                  # tokens sharing one voice word split its time
        j = i
        while j + 1 < len(out) and out[j + 1]["_k"] == out[i]["_k"]:
            j += 1
        s0, e0, m = out[i]["start"], out[i]["end"], j - i + 1
        for k in range(m):
            out[i + k]["start"] = round(s0 + (e0 - s0) * k / m, 3)
            out[i + k]["end"] = round(s0 + (e0 - s0) * (k + 1) / m, 3)
        i = j + 1
    for t in out:
        del t["_k"]
    return out


def cues(tokens, max_chars=84, max_line=42, max_sec=6.0, min_sec=1.0):
    """Sentence-aware cues of up to two lines."""
    out, cur = [], []

    def flush():
        if cur:
            out.append({"start": cur[0]["start"], "end": max(cur[-1]["end"], cur[0]["start"] + min_sec),
                        "text": two_lines(" ".join(t["w"] for t in cur), max_line)})
            cur.clear()
    for t in tokens:
        text = " ".join(x["w"] for x in cur + [t])
        if cur and (len(text) > max_chars or t["end"] - cur[0]["start"] > max_sec):
            flush()
        cur.append(t)
        if re.search(r"[.!?]$", t["w"]) or (re.search(r"[,;:]$", t["w"]) and len(text) > max_chars * 0.6):
            flush()
    flush()
    for a, b in zip(out, out[1:]):                       # no overlaps
        a["end"] = min(a["end"], b["start"] - 0.02)
    return out


def two_lines(text, max_line):
    if len(text) <= max_line:
        return text
    words = text.split()
    best, bi = None, 1
    for i in range(1, len(words)):
        a, b = " ".join(words[:i]), " ".join(words[i:])
        score = abs(len(a) - len(b)) + (0 if len(a) <= max_line and len(b) <= max_line else 100)
        if best is None or score < best:
            best, bi = score, i
    return " ".join(words[:bi]) + "\n" + " ".join(words[bi:])


def groups(tokens, max_words=3, max_chars=16):
    """Short-video captions: 1-3 words at a time, broken at punctuation."""
    out, cur = [], []
    for t in tokens:
        cur.append(t)
        text = " ".join(x["w"] for x in cur)
        if len(cur) >= max_words or len(text) >= max_chars or re.search(r"[.,!?;:]$", t["w"]):
            out.append({"start": cur[0]["start"], "end": cur[-1]["end"], "words": list(cur)})
            cur = []
    if cur:
        out.append({"start": cur[0]["start"], "end": cur[-1]["end"], "words": list(cur)})
    for a, b in zip(out, out[1:]):
        a["end"] = b["start"]
    return out


def _ts(t, sep):
    t = max(0.0, t)
    ms = int(round(t * 1000))
    return "%02d:%02d:%02d%s%03d" % (ms // 3600000, ms // 60000 % 60, ms // 1000 % 60, sep, ms % 1000)


def srt(cs):
    return "".join("%d\n%s --> %s\n%s\n\n" % (i + 1, _ts(c["start"], ","), _ts(c["end"], ","), c["text"])
                   for i, c in enumerate(cs))


def vtt(cs):
    return "WEBVTT\n\n" + "".join("%s --> %s\n%s\n\n" % (_ts(c["start"], "."), _ts(c["end"], "."), c["text"]) for c in cs)


def video_tokens(s, timeline, words_for):
    """All script tokens of the video with global times. timeline: [(scene, start_seconds, voice_offset)]."""
    out = []
    for sc, start, off in timeline:
        for t in align(sc.get("narration", ""), words_for(sc["id"])):
            out.append(dict(t, start=round(t["start"] + start + off, 3), end=round(t["end"] + start + off, 3)))
    return out
