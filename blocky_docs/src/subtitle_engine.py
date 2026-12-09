"""Subtitles and chapters from the narration's word timings.

  final/subtitles.srt, final/subtitles.vtt   cues of up to subtitles.max_chars_per_line x max_lines,
                                             broken at sentence ends and pauses, never longer than 6 s
  final/chapters.txt                         YouTube description chapters (0:00 first, each >= 10 s)
  final/chapters.ffmeta                      the same as MP4 chapter markers (ffmpeg metadata)
"""
import os

from common import write_json

TITLES = {"hook": "Intro", "context": "Background", "investigation": "What happened", "climax": "The turning point",
          "ending": "Aftermath"}


def _ts(t, sep=","):
    ms = int(round(max(0.0, t) * 1000))
    return "%02d:%02d:%02d%s%03d" % (ms // 3600000, ms // 60000 % 60, ms // 1000 % 60, sep, ms % 1000)


def cues(tl, lead_in, max_chars=42, max_lines=2):
    out = []
    limit = max_chars * max_lines
    for sc, start, dur, ov in tl:
        words = sc.get("words") or []
        cur, t0 = [], None
        for i, w in enumerate(words):
            ws, we = start + lead_in + w["start"], start + lead_in + w["end"]
            if t0 is None:
                t0 = ws
            cur.append(w["w"])
            text = " ".join(cur)
            nxt = words[i + 1] if i + 1 < len(words) else None
            gap = (nxt["start"] - w["end"]) if nxt else 9
            end_sentence = text.rstrip().endswith((".", "!", "?", ":")) or w["w"].endswith((".", "!", "?"))
            if (nxt is None or gap > 0.35 or end_sentence or len(text) + len(nxt["w"]) + 1 > limit or we - t0 > 6):
                out.append((t0, we + 0.15, _wrap(text, max_chars)))
                cur, t0 = [], None
    # no overlaps
    for i in range(len(out) - 1):
        if out[i][1] > out[i + 1][0]:
            out[i] = (out[i][0], out[i + 1][0] - 0.02, out[i][2])
    return out


def _wrap(text, n):
    if len(text) <= n:
        return text
    words, best = text.split(), None
    for k in range(1, len(words)):
        a, b = " ".join(words[:k]), " ".join(words[k:])
        score = max(len(a), len(b))
        if best is None or score < best[0]:
            best = (score, a + "\n" + b)
    return best[1]


def write(tl, dirs, cfg):
    cs = cues(tl, cfg["voice"]["lead_in"], cfg["subtitles"]["max_chars_per_line"], cfg["subtitles"]["max_lines"])
    srt = os.path.join(dirs["final"], "subtitles.srt")
    with open(srt, "w", encoding="utf-8") as f:
        for i, (a, b, t) in enumerate(cs, 1):
            f.write("%d\n%s --> %s\n%s\n\n" % (i, _ts(a), _ts(b), t))
    with open(os.path.join(dirs["final"], "subtitles.vtt"), "w", encoding="utf-8") as f:
        f.write("WEBVTT\n\n")
        for a, b, t in cs:
            f.write("%s --> %s\n%s\n\n" % (_ts(a, "."), _ts(b, "."), t))
    chs = chapters(tl)
    total = tl[-1][1] + tl[-1][2]
    with open(os.path.join(dirs["final"], "chapters.txt"), "w", encoding="utf-8") as f:
        for t, title in chs:
            f.write("%d:%02d %s\n" % (t // 60, t % 60, title))
    with open(os.path.join(dirs["final"], "chapters.ffmeta"), "w", encoding="utf-8") as f:
        f.write(";FFMETADATA1\n")
        for i, (t, title) in enumerate(chs):
            end = chs[i + 1][0] if i + 1 < len(chs) else total
            f.write("[CHAPTER]\nTIMEBASE=1/1000\nSTART=%d\nEND=%d\ntitle=%s\n" % (t * 1000, end * 1000, title))
    write_json(os.path.join(dirs["final"], "subtitle_cues.json"), [{"start": a, "end": b, "text": t} for a, b, t in cs])
    return srt, cs, chs


def chapters(tl):
    """One chapter per section, merged until each lasts >= 10 s; the first starts at 0:00."""
    secs = []
    for sc, start, dur, ov in tl:
        if not secs or secs[-1][1] != sc.get("section"):
            secs.append([int(start), sc.get("section")])
    secs[0][0] = 0
    total = tl[-1][1] + tl[-1][2]
    merged = []
    for i, (t, s) in enumerate(secs):
        end = secs[i + 1][0] if i + 1 < len(secs) else total
        if merged and (t - merged[-1][0] < 10):
            continue
        if end - t < 10 and i + 1 < len(secs) and merged:
            continue
        merged.append((t, TITLES.get(s, s.title())))
    return merged
