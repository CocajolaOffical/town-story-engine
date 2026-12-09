"""The paid steps: character sheets, pins and clips, all through Kie.ai (run them with pins/run.py).

    sheets(d)   one turnaround sheet per character (front / side / three-quarter / back, white background)
                -> <d>/chars/<name>.png                                         Nano Banana 2.1, 16:9
    pins(d)     every pin, drawn from its text + the sheets of who is in it
                -> <d>/pins/<clip>_<n>.png                                       Nano Banana 2.1, 9:16
    clips(d)    one video per camera move: pins + sheets as reference images (max 9), the prompt says which
                image lands at which second, and (lipsync clips) the clip's voice as an audio reference
                -> <d>/clips/<clip>_raw.mp4                                      MiniMax H3 reference-to-video

Safe to run again: finished files are skipped, and a job that was sent but not collected (timeout, closed window)
is collected from Kie instead of being paid for twice (task ids are kept in <d>/tasks.json).
"""
import json
import os
import sys
import time

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
import plan_shots as P  # noqa: E402
from kie import Kie, PRICE, h3_cost  # noqa: E402


def _client(d, plan):
    return Kie(ledger=os.path.join(d, "cost.json"), max_usd=plan.get("max_usd", 5))


class _State:
    """tasks.json: label -> task id, and uploads.json: local file -> (url, time) so uploads are reused for 20 h."""

    def __init__(self, d):
        self.tp, self.up = os.path.join(d, "tasks.json"), os.path.join(d, "uploads.json")
        self.tasks = json.load(open(self.tp)) if os.path.exists(self.tp) else {}
        self.ups = json.load(open(self.up)) if os.path.exists(self.up) else {}

    def save(self):
        json.dump(self.tasks, open(self.tp, "w"), indent=1)
        json.dump(self.ups, open(self.up, "w"), indent=1)

    def url(self, k, path):
        key = "%s|%d" % (os.path.abspath(path), int(os.path.getmtime(path)))
        hit = self.ups.get(key)
        if hit and time.time() - hit[1] < 20 * 3600:       # Kie deletes uploads after 24 h
            return hit[0]
        u = k.upload(path)
        self.ups[key] = [u, time.time()]
        self.save()
        return u


def _job(k, st, label, model, inp, est, dest, say):
    """Send (or resume) one job and download its first result to dest."""
    if os.path.exists(dest):
        say("  have %s" % os.path.relpath(dest))
        return dest
    task = st.tasks.get(label)
    if not task:
        say("  making %s (about $%.2f)" % (label, est))
        task = k.create(model, inp, est_usd=est, label=label)
        st.tasks[label] = task
        st.save()
    else:
        say("  collecting %s (already sent)" % label)
    urls = k.wait(task, say=say)
    if not urls:
        raise RuntimeError("Kie finished %s but sent no file back" % label)
    k.download(urls[0], dest)
    return dest


def sheets(d, say=print):
    plan = P.load(os.path.join(d, "shots.json"))
    k, st = _client(d, plan), _State(d)
    for name in plan["characters"]:
        _job(k, st, "sheet " + name, "nano-banana-2-1",
             {"prompt": P.sheet_prompt(plan, name), "aspect_ratio": "16:9", "resolution": "2K", "output_format": "png"},
             PRICE["nano_banana_2_1"], os.path.join(d, "chars", name + ".png"), say)


def pin_path(d, clip, i):
    return os.path.join(d, "pins", "%s_%d.png" % (clip["id"], i))


def pins(d, say=print):
    plan = P.load(os.path.join(d, "shots.json"))
    k, st = _client(d, plan), _State(d)
    for c in plan["clips"]:
        for i, p in enumerate(sorted(c["pins"], key=lambda p: p["t"])):
            refs = [st.url(k, os.path.join(d, "chars", n + ".png")) for n in p.get("characters", [])]
            _job(k, st, "pin %s_%d" % (c["id"], i), "nano-banana-2-1",
                 {"prompt": P.pin_prompt(plan, p), "image_input": refs, "aspect_ratio": plan.get("aspect", "9:16"),
                  "resolution": "2K", "output_format": "png"},
                 PRICE["nano_banana_2_1"], pin_path(d, c, i), say)


def clips(d, say=print):
    plan = P.load(os.path.join(d, "shots.json"))
    k, st = _client(d, plan), _State(d)
    res = plan.get("resolution", "768P")
    for c in plan["clips"]:
        ps = sorted(c["pins"], key=lambda p: p["t"])
        images = [pin_path(d, c, i) for i in range(len(ps))]
        images += [os.path.join(d, "chars", n + ".png") for n in P.clip_chars(c)]
        missing = [x for x in images if not os.path.exists(x)]
        if missing:
            raise RuntimeError("make the sheets and pins first; missing: " + ", ".join(map(os.path.relpath, missing)))
        dest = os.path.join(d, "clips", c["id"] + "_raw.mp4")
        inp = {"prompt": P.clip_prompt(plan, c), "duration": c["seconds"], "aspect_ratio": plan.get("aspect", "9:16"),
               "resolution": res}
        if not os.path.exists(dest):
            inp["reference_image_urls"] = [st.url(k, x) for x in images]
            aud = os.path.join(d, "audio", c["id"] + ".wav")
            if c.get("lipsync") and os.path.exists(aud):
                inp["reference_audio_urls"] = [st.url(k, aud)]        # free; makes mouths match the words
        _job(k, st, "clip " + c["id"], "minimax-h3/reference-to-video", inp,
             h3_cost(c["seconds"], len(images), res), dest, say)
