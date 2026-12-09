"""shots.json: the plan for a pinned-keyframe video, its rule checker and the prompts built from it.

    python pins/plan_shots.py <shots.json>          check the rules + show the cost estimate (free, sends nothing)

THE METHOD (from the MIRFAN Studios tutorial, Dec 2026): flat 2D comic-book characters, but a camera that moves as
if the world were 3D. Pictures come from an image model (Nano Banana 2.1), motion from a video model that takes up
to 9 reference images (MiniMax H3 reference-to-video), both through Kie.ai.
    pin    = a picture of exactly what the shot looks like at an exact second
    sheet  = one character drawn front / side / three-quarter / back on white, so they never change between shots
    clip   = ONE camera move = one video job (4-15 s), with its pins + the sheets of who is in it (max 9 images)

FORMAT
{
  "title": "The Last Light",
  "style": "flat 2D comic-book illustration, bold black ink outlines, flat colours, ...",   (one look for everything)
  "aspect": "9:16", "resolution": "768P", "fps": 24,
  "max_usd": 5,                 hard spend limit for this video (the Kie client refuses jobs past it)
  "review": false,              true = stop after sheets + pins so a person can look before the paid clips
  "characters": {"keeper": "an old lighthouse keeper, white beard, yellow raincoat, ..."},
  "clips": [
    {"id": "c1", "seconds": 10,
     "move": "one continuous move: top-down on the tower, swoop down over his shoulder, push into his eyes",
     "line": "the narration spoken during this clip (all lines together = script.txt)",
     "action": false,           true = fast action: needs a pin every 0.5 s (otherwise motion looks floaty)
     "events": ["the lamp flashes", "the waves light up"],   optional: things that must happen IN THIS ORDER
                                                             (cause first, effect second)
     "lipsync": false,          true = send this clip's voice as an audio reference so mouths match the words
     "pins": [
       {"t": 0.0, "angle": "top-down", "prompt": "...", "characters": ["keeper"]},
       ...]}]}

angle is one of: wide, medium, close, eyes (push right into the eyes), top-down (straight above),
over-shoulder, low, pan.

RULES `check` enforces (tutorial "camera rules"; the numbers are the tutorial's):
  - a new angle at least every 2 s: no gap over 2.0 s between pins, from 0 s to the clip's end
  - action clips: a pin at least every 0.5 s
  - 4-15 s per clip (whole seconds: the video model's limit), at most 9 images per clip (pins + sheets)
  - over the whole video: at least one eyes, one top-down and one over-shoulder shot
  - every character a pin names has a description (so it gets a sheet)
Warnings: two pins in a row with the same angle; a clip with no narration line.
"""
import json
import os
import sys

ANGLES = {
    "wide": "wide establishing shot",
    "medium": "medium shot",
    "close": "close-up",
    "eyes": "extreme close-up pushed right into the eyes",
    "top-down": "shot from straight above, looking down",
    "over-shoulder": "over-the-shoulder shot",
    "low": "low angle looking up",
    "pan": "panning shot",
}
NEED_ANGLES = ("eyes", "top-down", "over-shoulder")
MAX_GAP, MAX_GAP_ACTION, MAX_IMAGES = 2.0, 0.5, 9


def load(path):
    return json.load(open(path, encoding="utf8"))


def clip_chars(clip):
    seen = []
    for p in clip.get("pins", []):
        for c in p.get("characters", []):
            if c not in seen:
                seen.append(c)
    return seen


def check(plan):
    """-> (errors, warnings). Free: looks at the plan only."""
    err, warn = [], []
    chars = plan.get("characters", {})
    clips = plan.get("clips", [])
    if not plan.get("style"):
        err.append("no 'style': write one look for every picture")
    if not clips:
        err.append("no clips")
    used_angles = set()
    for c in clips:
        cid = c.get("id", "?")
        s = c.get("seconds")
        if not isinstance(s, int) or not 4 <= s <= 15:
            err.append("%s: seconds must be a whole number from 4 to 15 (got %r)" % (cid, s))
            continue
        pins = sorted(c.get("pins", []), key=lambda p: p["t"])
        if not pins:
            err.append("%s: no pins" % cid)
            continue
        if not c.get("line"):
            warn.append("%s: no narration line" % cid)
        gap_max = MAX_GAP_ACTION if c.get("action") else MAX_GAP
        times = [0.0] + [p["t"] for p in pins] + [float(s)]
        for a, b in zip(times, times[1:]):
            if b - a > gap_max + 1e-6:
                err.append("%s: %.1f s with no pin between %.1f s and %.1f s (max %.1f s%s)"
                           % (cid, b - a, a, b, gap_max, ", action clip" if c.get("action") else ""))
        for p in pins:
            if not 0 <= p["t"] <= s:
                err.append("%s: pin at %.2f s is outside the clip (0-%d s)" % (cid, p["t"], s))
            ang = p.get("angle")
            if ang not in ANGLES:
                err.append("%s: pin at %.1f s has angle %r (use one of %s)" % (cid, p["t"], ang, ", ".join(ANGLES)))
            used_angles.add(ang)
            if not p.get("prompt"):
                err.append("%s: pin at %.1f s has no prompt" % (cid, p["t"]))
            for ch in p.get("characters", []):
                if ch not in chars:
                    err.append("%s: pin at %.1f s names '%s', who has no description in 'characters'"
                               % (cid, p["t"], ch))
        for a, b in zip(pins, pins[1:]):
            if a.get("angle") == b.get("angle"):
                warn.append("%s: pins at %.1f s and %.1f s use the same angle (%s): change it for a new look"
                            % (cid, a["t"], b["t"], a.get("angle")))
        n = len(pins) + len(clip_chars(c))
        if n > MAX_IMAGES:
            err.append("%s: %d images (%d pins + %d sheets), the video model takes at most %d: split the clip"
                       % (cid, n, len(pins), len(clip_chars(c)), MAX_IMAGES))
    for a in NEED_ANGLES:
        if clips and a not in used_angles:
            err.append("no '%s' shot anywhere in the video (camera rule: push into the eyes, straight above, "
                       "over the shoulder)" % a)
    return err, warn


def estimate(plan):
    """-> dict of estimated USD (Kie prices in pins/kie.py)."""
    from kie import PRICE, h3_cost
    sheets = len(plan.get("characters", {})) * PRICE["nano_banana_2_1"]
    pins = sum(len(c.get("pins", [])) for c in plan["clips"]) * PRICE["nano_banana_2_1"]
    clips = sum(h3_cost(c["seconds"], len(c.get("pins", [])) + len(clip_chars(c)), plan.get("resolution", "768P"))
                for c in plan["clips"])
    return {"sheets": round(sheets, 2), "pins": round(pins, 2), "clips": round(clips, 2),
            "total": round(sheets + pins + clips, 2), "seconds": sum(c["seconds"] for c in plan["clips"])}


# ---- prompts ---------------------------------------------------------------------------------------------------
def sheet_prompt(plan, name):
    return ("Character turnaround sheet of %s. Four full-body views of the SAME character side by side, evenly "
            "spaced, same size: front view, side view, three-quarter view, back view. Plain pure white background, "
            "no scenery, no text, no labels. Style: %s." % (plan["characters"][name], plan["style"]))


def pin_prompt(plan, pin):
    who = pin.get("characters", [])
    refs = "".join(" Reference image %d is the character sheet of %s: draw them exactly like it."
                   % (i + 1, n) for i, n in enumerate(who))
    return ("%s. %s.%s Vertical %s frame. No captions, no text, no watermark. Style: %s."
            % (ANGLES[pin["angle"]].capitalize(), pin["prompt"].rstrip("."), refs,
               plan.get("aspect", "9:16"), plan["style"]))


def clip_prompt(plan, clip):
    """The video prompt: which picture at which second, one camera move, cause before effect."""
    pins = sorted(clip["pins"], key=lambda p: p["t"])
    who = clip_chars(clip)
    parts = ["One single continuous shot, no cuts. Camera: %s." % clip["move"].rstrip(".")]
    parts.append("Images 1 to %d are keyframes and must appear exactly at these times: %s."
                 % (len(pins), "; ".join("image %d at %.1f s (%s)" % (i + 1, p["t"], ANGLES[p["angle"]])
                                         for i, p in enumerate(pins))))
    if who:
        parts.append("%s. Keep every character identical to their sheet in every frame."
                     % "; ".join("Image %d is the character sheet of %s" % (len(pins) + i + 1, n)
                                 for i, n in enumerate(who)))
    if clip.get("events"):
        parts.append("Things happen in this exact order, each only after the one before: %s."
                     % "; then ".join(clip["events"]))
    parts.append("Flat 2D comic-book characters moving through a world the camera flies through like real 3D space. "
                 "Smooth, confident camera, natural character motion between the keyframes. No captions, no text. "
                 "Style: %s." % plan["style"])
    return " ".join(parts)


def main():
    if len(sys.argv) < 2:
        sys.exit(__doc__)
    plan = load(sys.argv[1])
    err, warn = check(plan)
    for w in warn:
        print("  [warn] " + w)
    for e in err:
        print("  [FIX]  " + e)
    if not err:
        est = estimate(plan)
        print("  OK: %d clips, %d s. Estimated cost: sheets $%.2f + pins $%.2f + clips $%.2f = $%.2f (limit $%.2f)"
              % (len(plan["clips"]), est["seconds"], est["sheets"], est["pins"], est["clips"], est["total"],
                 plan.get("max_usd", 5)))
        if est["total"] > plan.get("max_usd", 5):
            print("  [FIX]  the estimate is over max_usd")
            sys.exit(1)
    sys.exit(1 if err else 0)


sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
if __name__ == "__main__":
    main()
