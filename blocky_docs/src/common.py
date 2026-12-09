"""Shared helpers for the BLOCKY DOCS ENGINE pipeline: paths, config, logging, JSON, the Blender command."""
import json
import logging
import os
import platform
import shutil
import subprocess
import sys

import yaml

SRC = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(SRC)                      # blocky_docs/
REPO = os.path.dirname(ROOT)                     # town-story-engine/
BLENDER_DIR = os.path.join(ROOT, "blender")
ASSETS = os.path.join(ROOT, "assets")
CONFIG_DIR = os.path.join(ROOT, "config")
OUTPUT = os.path.join(ROOT, "output")
SAMPLES = os.path.join(ROOT, "samples")
SCRIPTS = os.path.join(ROOT, "scripts")
SFX_DIR = os.path.join(REPO, "assets", "sfx")
sys.path.insert(0, SCRIPTS)


class Stop(Exception):
    """A problem the user (or Claude) has to fix; the message says what and how."""


def read_json(p):
    with open(p, encoding="utf-8") as f:
        return json.load(f)


def write_json(p, d):
    os.makedirs(os.path.dirname(os.path.abspath(p)), exist_ok=True)
    tmp = p + ".tmp"
    with open(tmp, "w", encoding="utf-8") as f:
        json.dump(d, f, indent=1, ensure_ascii=False)
    os.replace(tmp, p)


def load_yaml(name):
    with open(os.path.join(CONFIG_DIR, name), encoding="utf-8") as f:
        return yaml.safe_load(f)


def profile_name():
    """mac_apple_silicon on Apple Silicon Macs, linux_cpu elsewhere (override: BLOCKY_PROFILE=<name>)."""
    if os.environ.get("BLOCKY_PROFILE"):
        return os.environ["BLOCKY_PROFILE"]
    if sys.platform == "darwin" and platform.machine() == "arm64":
        return "mac_apple_silicon"
    return "linux_cpu"


def load_config():
    cfg = load_yaml("settings.yaml")
    cfg["profile_name"] = profile_name()
    cfg["profile"] = load_yaml(cfg["profile_name"] + ".yaml")
    return cfg


def project_dirs(project):
    base = os.path.join(OUTPUT, project)
    d = {k: os.path.join(base, k) for k in ("scripts", "scenes", "narration", "renders", "final", "logs")}
    d["base"] = base
    for p in d.values():
        os.makedirs(p, exist_ok=True)
    return d


_LOG = {}


def logger(project=None):
    key = project or "_"
    if key in _LOG:
        return _LOG[key]
    lg = logging.getLogger("blocky." + key)
    lg.setLevel(logging.INFO)
    lg.propagate = False
    h = logging.StreamHandler(sys.stdout)
    h.setFormatter(logging.Formatter("%(asctime)s %(message)s", "%H:%M:%S"))
    lg.addHandler(h)
    if project:
        fh = logging.FileHandler(os.path.join(project_dirs(project)["logs"], "run.log"), encoding="utf-8")
        fh.setFormatter(logging.Formatter("%(asctime)s %(levelname)s %(message)s"))
        lg.addHandler(fh)
    _LOG[key] = lg
    return lg


def blender_cmd():
    """The Blender executable: $BLENDER, then PATH, then the usual macOS app location."""
    cands = [os.environ.get("BLENDER"), shutil.which("blender"),
             "/Applications/Blender.app/Contents/MacOS/Blender"]
    for c in cands:
        if c and os.path.exists(c):
            return c
    raise Stop("Blender was not found. Install it (macOS: `brew install --cask blender`) or set BLENDER=/path/to/blender")


def run(cmd, log=None, **kw):
    r = subprocess.run(cmd, capture_output=True, text=True, **kw)
    if r.returncode and log:
        log.error("command failed (%d): %s\n%s", r.returncode, " ".join(cmd[:6]), r.stderr[-1500:])
    return r


def ffprobe(path):
    r = subprocess.run(["ffprobe", "-v", "error", "-show_streams", "-show_format", "-of", "json", path],
                       capture_output=True, text=True)
    if r.returncode:
        raise Stop("cannot read %s: %s" % (path, r.stderr[-300:]))
    return json.loads(r.stdout)


def media_seconds(path):
    return float(ffprobe(path)["format"]["duration"])
