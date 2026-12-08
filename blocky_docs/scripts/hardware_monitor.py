#!/usr/bin/env python3
"""Detect this machine (nothing is assumed: not the Mac model, not the chip generation) and pick a profile.

    python blocky_docs/scripts/hardware_monitor.py            # summary + output/hardware.json
    python blocky_docs/scripts/hardware_monitor.py --watch    # memory every 5 s (Ctrl+C to stop)

Reports: OS and architecture; CPU model and cores (performance/efficiency cores on Apple Silicon); memory;
GPU (Apple chip and Metal support from system_profiler on macOS; nvidia-smi / lspci on Linux); Blender path,
version and the Cycles GPU backends it offers (METAL, CUDA, OPTIX, HIP, ONEAPI); FFmpeg version and its
hardware H.264 encoders (h264_videotoolbox on macOS), each tested by a tiny real encode.
"""
import json
import os
import platform
import re
import shutil
import subprocess
import sys
import tempfile
import time

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(HERE)
sys.path.insert(0, HERE)
import memory_manager  # noqa: E402


def sh(cmd, timeout=60):
    try:
        r = subprocess.run(cmd, capture_output=True, text=True, timeout=timeout)
        return r.stdout.strip() if r.returncode == 0 else ""
    except Exception:
        return ""


def cpu():
    out = {"logical_cores": os.cpu_count()}
    if sys.platform == "darwin":
        out["model"] = sh(["sysctl", "-n", "machdep.cpu.brand_string"])
        for k, name in (("hw.perflevel0.physicalcpu", "performance_cores"), ("hw.perflevel1.physicalcpu", "efficiency_cores")):
            v = sh(["sysctl", "-n", k])
            if v.isdigit():
                out[name] = int(v)
        hw = sh(["system_profiler", "SPHardwareDataType"])
        for key in ("Model Name", "Model Identifier", "Chip", "Total Number of Cores", "Memory"):
            m = re.search(r"%s: (.+)" % key, hw)
            if m:
                out[key.lower().replace(" ", "_")] = m.group(1).strip()
    else:
        try:
            m = re.search(r"model name\s*: (.+)", open("/proc/cpuinfo").read())
            out["model"] = m.group(1).strip() if m else platform.processor()
        except OSError:
            out["model"] = platform.processor()
    return out


def gpu():
    if sys.platform == "darwin":
        txt = sh(["system_profiler", "SPDisplaysDataType"])
        g = {"type": "apple" if "Apple" in txt else "other"}
        for key in ("Chipset Model", "Total Number of Cores", "Metal Support", "Metal Family"):
            m = re.search(r"%s: (.+)" % key, txt)
            if m:
                g[key.lower().replace(" ", "_")] = m.group(1).strip()
        g["metal"] = bool(g.get("metal_support") or g.get("metal_family"))
        return g
    nv = sh(["nvidia-smi", "--query-gpu=name,memory.total", "--format=csv,noheader"])
    if nv:
        return {"type": "nvidia", "devices": nv.splitlines()}
    lspci = sh(["lspci"])
    vga = [l for l in lspci.splitlines() if re.search(r"VGA|3D|Display", l)]
    return {"type": "none" if not vga else "other", "devices": vga, "metal": False}


def blender():
    sys.path.insert(0, os.path.join(ROOT, "src"))
    try:
        from common import blender_cmd
        b = blender_cmd()
    except Exception as e:
        return {"found": False, "why": str(e)}
    info = {"found": True, "path": b, "version": sh([b, "--version"]).splitlines()[0] if sh([b, "--version"]) else "?"}
    probe = ("import bpy\n"
             "p = bpy.context.preferences.addons['cycles'].preferences\n"
             "out = []\n"
             "for t in ('METAL', 'OPTIX', 'CUDA', 'HIP', 'ONEAPI'):\n"
             "    try:\n"
             "        p.compute_device_type = t\n"
             "        p.get_devices()\n"
             "        out.append(t + ':' + ','.join(d.name for d in p.devices if d.type == t))\n"
             "    except Exception:\n"
             "        pass\n"
             "print('CYCLES_DEVICES=' + ';'.join(out))\n")
    with tempfile.NamedTemporaryFile("w", suffix=".py", delete=False) as f:
        f.write(probe)
    txt = sh([b, "-b", "--factory-startup", "-noaudio", "--python", f.name], timeout=120)
    os.remove(f.name)
    m = re.search(r"CYCLES_DEVICES=(.*)", txt)
    devs = {}
    if m:
        for part in m.group(1).split(";"):
            if ":" in part:
                t, names = part.split(":", 1)
                if names:
                    devs[t] = names.split(",")
    info["cycles_gpu_backends"] = devs
    return info


def ffmpeg():
    v = sh(["ffmpeg", "-version"]).splitlines()
    encs = sh(["ffmpeg", "-hide_banner", "-encoders"])
    out = {"found": bool(v), "version": v[0] if v else None, "encoders": {}}
    for e in ("h264_videotoolbox", "hevc_videotoolbox", "h264_nvenc", "h264_qsv", "h264_vaapi", "libx264"):
        if re.search(r"\b%s\b" % e, encs):
            r = subprocess.run(["ffmpeg", "-hide_banner", "-v", "error", "-f", "lavfi", "-i",
                                "testsrc=size=640x360:rate=24:duration=0.5", "-c:v", e, "-f", "null", "-"],
                               capture_output=True, text=True)
            out["encoders"][e] = "works" if r.returncode == 0 else "listed but failed: " + r.stderr.strip()[-120:]
    return out


def recommend(info):
    rec = {}
    if sys.platform == "darwin" and platform.machine() == "arm64":
        rec["profile"] = "mac_apple_silicon"
    else:
        rec["profile"] = "linux_cpu"
    enc = info["ffmpeg"]["encoders"]
    rec["encoder"] = "h264_videotoolbox" if enc.get("h264_videotoolbox") == "works" else "libx264"
    rec["engine"] = "EEVEE (Cycles GPU only if the benchmark says it is faster)"
    mem = info["memory"]["total_gb"]
    rec["blender_workers"] = 1
    rec["note"] = ("%.0f GB memory: one Blender render at a time; narration, subtitles and encoding run beside it." % mem)
    return rec


def collect():
    info = {"time": time.strftime("%Y-%m-%d %H:%M"), "os": platform.platform(), "system": platform.system(),
            "architecture": platform.machine(), "python": platform.python_version(), "cpu": cpu(),
            "memory": memory_manager.status(), "gpu": gpu(), "blender": blender(), "ffmpeg": ffmpeg()}
    info["recommendation"] = recommend(info)
    return info


def main():
    if "--watch" in sys.argv:
        try:
            while True:
                s = memory_manager.status()
                print("%s memory %s/%s GB (%s%%) %s" % (time.strftime("%H:%M:%S"), s["used_gb"], s["total_gb"], s["percent"], s["level"]))
                time.sleep(5)
        except KeyboardInterrupt:
            return
    info = collect()
    os.makedirs(os.path.join(ROOT, "output"), exist_ok=True)
    with open(os.path.join(ROOT, "output", "hardware.json"), "w") as f:
        json.dump(info, f, indent=1)
    c, g, b, ff, r = info["cpu"], info["gpu"], info["blender"], info["ffmpeg"], info["recommendation"]
    print("machine   %s (%s)" % (info["os"], info["architecture"]))
    print("cpu       %s, %s logical cores%s" % (c.get("chip") or c.get("model"), c["logical_cores"],
          " (%s performance + %s efficiency)" % (c.get("performance_cores"), c.get("efficiency_cores")) if c.get("performance_cores") else ""))
    print("memory    %(total_gb)s GB, %(percent)s%% in use" % info["memory"])
    print("gpu       %s%s" % (g.get("chipset_model") or ", ".join(g.get("devices", [])) or g["type"],
                              ", Metal: %s" % (g.get("metal_support") or g.get("metal_family")) if g.get("metal") else ""))
    print("blender   %s" % (b.get("version") if b.get("found") else "NOT FOUND (%s)" % b.get("why")))
    if b.get("found"):
        print("          Cycles GPU backends: %s" % (", ".join("%s (%s)" % (k, ", ".join(v)) for k, v in b["cycles_gpu_backends"].items()) or "none (CPU only)"))
    print("ffmpeg    %s" % (ff["version"] or "NOT FOUND"))
    for e, st in ff["encoders"].items():
        print("          %-18s %s" % (e, st))
    print("-> profile %s, encoder %s. %s" % (r["profile"], r["encoder"], r["note"]))
    print("   Run the benchmark before trusting final-render settings: python blocky_docs/src/main.py benchmark")


if __name__ == "__main__":
    main()
