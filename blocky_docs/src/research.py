"""Research checks: every statement in a script must come from a saved copy of a real source.

script.json carries:
  sources:   [{id, title, publisher, url, accessed, copy}]   copy = a text file saved under <script dir>/research/
  claims:    [{id, type, text, source, evidence}]
               type: fact | interpretation | estimate | quote
               evidence: a passage copied word for word from the source's saved copy
  contested: [{point, how_handled}]    where historians disagree, and what the script says about it
Each scene lists the claims it relies on ("claims": [ids]).

check(script, script_dir) returns problems as (level, message), level "error" or "warning":
  - a source without a URL or without its saved copy; a claim pointing to an unknown source;
  - evidence that is NOT found in the saved copy (case, spacing, quote marks and dashes ignored);
  - a quote whose words are not inside its evidence, or a quote shown/spoken differently from the source;
  - a number in a scene's narration (digits or words: "twenty thousand", "four") that none of the scene's
    claims contain: numbers are where invented facts hide;
  - a scene with narration but no claims (allowed only with "claims": [] plus "no_claims_reason").
Fetching or reading new sources is done by Claude with web tools; this module only verifies.
"""
import os
import re

from common import read_json

_NUM_WORDS = {
    "zero": 0, "one": 1, "two": 2, "three": 3, "four": 4, "five": 5, "six": 6, "seven": 7, "eight": 8, "nine": 9,
    "ten": 10, "eleven": 11, "twelve": 12, "thirteen": 13, "fourteen": 14, "fifteen": 15, "sixteen": 16,
    "seventeen": 17, "eighteen": 18, "nineteen": 19, "twenty": 20, "thirty": 30, "forty": 40, "fifty": 50,
    "sixty": 60, "seventy": 70, "eighty": 80, "ninety": 90,
}
_SCALES = {"hundred": 100, "thousand": 1000, "million": 10 ** 6, "billion": 10 ** 9}
_ORD = {"first": 1, "second": 2, "third": 3, "fourth": 4, "fifth": 5}


def norm(s):
    s = s.lower()
    s = re.sub(r"[‘’´`]", "'", s)
    s = re.sub(r"[“”«»„]", '"', s)
    s = re.sub(r"[–—−]", "-", s)
    s = re.sub(r"\\_|_", "", s)           # markdown italics in saved copies
    s = re.sub(r"\s+", " ", s)
    return s.strip()


def numbers_in(text):
    """Numbers mentioned in a text, as integers: '20,000' -> 20000, 'twenty thousand' -> 20000, 'AD 9' -> 9."""
    out = set()
    t = text.lower().replace(",", "")
    for m in re.finditer(r"\d+(?:\.\d+)?", t):
        v = float(m.group())
        out.add(int(v) if v.is_integer() else v)
    words = re.findall(r"[a-z]+", t)
    i = 0
    while i < len(words):
        w = words[i]
        if w in _NUM_WORDS or w in _SCALES:
            total, cur = 0, 0
            while i < len(words) and (words[i] in _NUM_WORDS or words[i] in _SCALES or words[i] == "and"):
                x = words[i]
                if x in _NUM_WORDS:
                    cur += _NUM_WORDS[x]
                elif x in _SCALES:
                    if x == "hundred":
                        cur = max(cur, 1) * 100
                    else:
                        total += max(cur, 1) * _SCALES[x]
                        cur = 0
                i += 1
            out.add(total + cur)
            continue
        i += 1
    return out


def load_copy(script_dir, src):
    p = os.path.join(script_dir, src.get("copy", ""))
    if not src.get("copy") or not os.path.exists(p):
        return None
    with open(p, encoding="utf-8") as f:
        return f.read()


def check(script, script_dir):
    probs = []
    srcs = {s["id"]: s for s in script.get("sources", [])}
    if not srcs:
        probs.append(("error", "the script has no sources"))
    copies = {}
    for sid, s in srcs.items():
        if not s.get("url"):
            probs.append(("error", "source %s has no URL" % sid))
        txt = load_copy(script_dir, s)
        if txt is None:
            probs.append(("error", "source %s: saved copy %r is missing (save the page text under research/)"
                          % (sid, s.get("copy"))))
        else:
            copies[sid] = norm(txt)
        for k in ("title", "publisher", "accessed"):
            if not s.get(k):
                probs.append(("warning", "source %s has no %s" % (sid, k)))
    claims = {c["id"]: c for c in script.get("claims", [])}
    for cid, c in claims.items():
        if c.get("type") not in ("fact", "interpretation", "estimate", "quote"):
            probs.append(("error", "claim %s: type must be fact, interpretation, estimate or quote" % cid))
        if c.get("source") not in srcs:
            probs.append(("error", "claim %s: unknown source %r" % (cid, c.get("source"))))
            continue
        ev = norm(c.get("evidence", ""))
        if not ev:
            probs.append(("error", "claim %s has no evidence passage" % cid))
        elif c["source"] in copies and ev not in copies[c["source"]]:
            probs.append(("error", "claim %s: its evidence is not in the saved copy of %s (copy it word for word)"
                          % (cid, c["source"])))
        if c.get("type") == "quote" and norm(c.get("quote", c.get("text", ""))) not in ev:
            probs.append(("error", "claim %s: the quoted words are not inside the evidence" % cid))
    for sc in script.get("scenes", []):
        nar = sc.get("narration", "").strip()
        ids = sc.get("claims")
        if nar and not ids:
            if ids == [] and sc.get("no_claims_reason"):
                continue
            probs.append(("error", "%s: narration with no claims (list the claims it relies on)" % sc["id"]))
            continue
        bad = [i for i in ids or [] if i not in claims]
        if bad:
            probs.append(("error", "%s: unknown claims %s" % (sc["id"], ", ".join(bad))))
        pool = set()
        for i in ids or []:
            if i in claims:
                pool |= numbers_in(claims[i].get("text", "") + " " + claims[i].get("evidence", ""))
        for n in sorted(numbers_in(nar), key=str):
            if n not in pool:
                probs.append(("error", "%s: the number %s in the narration is in none of its claims" % (sc["id"], n)))
        q = sc.get("quote")
        if q:
            c = claims.get(q.get("claim"))
            if not c or c.get("type") != "quote":
                probs.append(("error", "%s: a quote must point to a claim of type quote" % sc["id"]))
            elif norm(q["text"]) not in norm(c.get("evidence", "")):
                probs.append(("error", "%s: the quote shown is not word for word the source's" % sc["id"]))
            if q.get("spoken", True) and norm(q["text"]).strip('"!.?') not in norm(nar):
                probs.append(("warning", "%s: the narration does not say the quote word for word" % sc["id"]))
            if not q.get("attribution"):
                probs.append(("error", "%s: a quote needs its attribution on screen (who wrote it, and where)" % sc["id"]))
        for c in (claims.get(i) for i in ids or []):
            if c and c.get("type") == "interpretation" and not re.search(
                    r"\b(may|might|probably|perhaps|likely|suggest|according|sources? say|historians?|writes?|say)\b", nar.lower()):
                probs.append(("warning", "%s: claim %s is an interpretation; the narration states it as plain fact"
                              % (sc["id"], c["id"])))
    if script.get("category") == "history" and not script.get("contested"):
        probs.append(("warning", "history script without a 'contested' list (where do sources disagree?)"))
    return probs


def report(probs):
    lines = []
    for lvl, msg in probs:
        lines.append("%s %s" % ("ERROR  " if lvl == "error" else "warning", msg))
    return "\n".join(lines) if lines else "research: all claims found in their sources"


if __name__ == "__main__":
    import sys
    p = sys.argv[1]
    s = read_json(p)
    pr = check(s, os.path.dirname(os.path.abspath(p)))
    print(report(pr))
    sys.exit(1 if any(l == "error" for l, m in pr) else 0)
