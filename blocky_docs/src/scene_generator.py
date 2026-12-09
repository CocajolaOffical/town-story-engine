"""Scene engine: script.json + narration -> one JSON per scene (output/<project>/scenes/sNN.json) + index.json.

Each scene file is everything Blender needs to build and animate the shot, plus what the editor needs:
  id, section, narration, words (word timings), duration (s), fps, frames,
  environment {id, variant}, lighting, characters [...], animation (a readable list of who does what when),
  camera {preset, subject, ...}, props [...], effects [...], labels [...],
  text (overlays: title, lower_third, quote, note, end), sfx [[name, at, db, loop]], transition, claims

`transition` is how a scene ENDS: cut | crossfade | dip_to_black | fade_out. Crossfades overlap the next
scene, so a scene is made that much longer and the narration timing stays exact (see timeline()).
Percent times in the script ("40%") become seconds here, once the scene's real length is known.
"""
import os

from common import Stop, load_config, read_json, write_json
import animation_engine
import camera_engine
import character_generator
import environment_generator
import scriptwriter

OVERLAP = {"cut": 0.0, "crossfade": 0.5, "dip_to_black": 0.8, "fade_out": 0.0, "wipe": 0.5}


def scene_length(sc, narr, cfg):
    """Seconds of picture the scene needs (narration + pauses + its outgoing transition)."""
    v = cfg["voice"]
    if sc.get("seconds"):
        base = float(sc["seconds"])
    elif narr:
        base = v["lead_in"] + narr["seconds"] + v["tail"] + float(sc.get("extra", 0))   # extra: a beat of action after the line
    else:
        base = scriptwriter.estimate_seconds(sc, cfg)
    return round(max(2.5, base) + OVERLAP.get(sc.get("transition", "cut"), 0.0), 3)


def timeline(scenes):
    """[(scene, start, duration, overlap_out)] with start times on the final video's clock."""
    out, t = [], 0.0
    for sc in scenes:
        ov = OVERLAP.get(sc.get("transition", "cut"), 0.0)
        out.append((sc, round(t, 3), sc["duration"], ov))
        t += sc["duration"] - ov
    return out


def build(script, script_dir, dirs, narration=None, cfg=None):
    cfg = cfg or load_config()
    narration = narration or {}
    probs = [p for p in scriptwriter.check(script, script_dir, cfg) if p[0] == "error"]
    if probs:
        raise Stop("the script has problems:\n  " + "\n  ".join(m for l, m in probs))
    fps = cfg["fps"]
    scenes = []
    errors = []
    for raw in script["scenes"]:
        sc = {k: v for k, v in raw.items()}
        n = narration.get(sc["id"])
        sc["duration"] = scene_length(sc, n, cfg)
        sc["fps"] = fps
        sc["frames"] = int(round(sc["duration"] * fps))
        sc["duration"] = round(sc["frames"] / fps, 4)          # exactly whole frames: picture and sound agree
        sc["words"] = n["words"] if n else []
        sc["narration_offset"] = cfg["voice"]["lead_in"]
        sc.setdefault("transition", "cut")
        sc.setdefault("characters", [])
        if not sc.get("camera"):
            sc["camera"] = camera_engine.default_for(sc)
        animation_engine.resolve_times(sc, sc["duration"] - OVERLAP.get(sc["transition"], 0.0))
        sc["animation"] = [
            {"who": ch["id"], "do": a["do"], "from": a.get("from", 0), "to": a.get("to", sc["duration"])}
            for ch in sc["characters"] for a in ch.get("actions", [])
        ] + [{"who": ch["id"], "do": m.get("gait", "walk"), "from": m.get("t", 0)} for ch in sc["characters"]
             for m in ch.get("moves", [])]
        errors += environment_generator.check_scene(sc)
        errors += animation_engine.check(sc)
        anchors = environment_generator.load(sc["environment"]["id"]).get("anchors", {})
        errors += camera_engine.check(sc, anchors)
        scenes.append(sc)
    if errors:
        raise Stop("scene problems:\n  " + "\n  ".join(errors))
    warn = camera_engine.variety(scenes)
    cons, used = character_generator.consistency(scenes, os.path.join(dirs["scenes"], "characters_used.json"))
    if cons:
        raise Stop("\n".join(cons))
    for sc in scenes:
        write_json(os.path.join(dirs["scenes"], sc["id"] + ".json"), sc)
    tl = timeline(scenes)
    index = {"title": script["title"], "fps": fps, "total_seconds": round(tl[-1][1] + tl[-1][2], 3),
             "scenes": [{"id": sc["id"], "section": sc["section"], "start": st, "duration": d, "overlap_out": ov,
                         "transition": sc["transition"]} for sc, st, d, ov in tl],
             "warnings": warn}
    write_json(os.path.join(dirs["scenes"], "index.json"), index)
    return scenes, index


def load_scenes(dirs):
    idx = read_json(os.path.join(dirs["scenes"], "index.json"))
    return [read_json(os.path.join(dirs["scenes"], s["id"] + ".json")) for s in idx["scenes"]], idx
