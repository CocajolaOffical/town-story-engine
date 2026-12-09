#!/usr/bin/env python3
"""Memory watch for long renders (macOS and Linux, no extra packages; uses psutil when it is installed).

    python blocky_docs/scripts/memory_manager.py            # print memory use now
    from memory_manager import status, wait_for_memory

status() -> {"total_gb", "used_gb", "percent", "level": "ok"|"warning"|"critical"}
    thresholds come from the config (memory.warning_percent / critical_percent, default 75 / 88).
wait_for_memory(cfg, log) -> blocks while memory is critical (asks the caller to free things first), so a
    render pauses instead of crashing the machine. The render engine calls it between scenes, and Blender
    calls status() between frames: above "critical" it stops cleanly (exit code 75) and the next run resumes.
"""
import os
import re
import subprocess
import sys
import time


def _mac():
    total = int(subprocess.run(["sysctl", "-n", "hw.memsize"], capture_output=True, text=True).stdout.strip())
    out = subprocess.run(["vm_stat"], capture_output=True, text=True).stdout
    page = int(re.search(r"page size of (\d+)", out).group(1))
    pages = {m.group(1): int(m.group(2)) for m in re.finditer(r"^(.+?):\s+(\d+)\.", out, re.M)}
    # "available" on macOS ~ free + inactive + speculative + purgeable (what Activity Monitor treats as free)
    avail = sum(pages.get(k, 0) for k in ("Pages free", "Pages inactive", "Pages speculative", "Pages purgeable"))
    return total, total - avail * page


def _linux():
    info = {}
    with open("/proc/meminfo") as f:
        for line in f:
            k, v = line.split(":", 1)
            info[k] = int(v.split()[0]) * 1024
    total = info["MemTotal"]
    avail = info.get("MemAvailable", info["MemFree"])
    # inside a container the real limit can be lower than MemTotal
    for p in ("/sys/fs/cgroup/memory.max", "/sys/fs/cgroup/memory/memory.limit_in_bytes"):
        try:
            lim = open(p).read().strip()
            if lim.isdigit() and int(lim) < total:
                used = int(open(p.replace("memory.max", "memory.current").replace("limit_in_bytes", "usage_in_bytes")).read())
                return int(lim), used
        except OSError:
            pass
    return total, total - avail


def status(warning=75, critical=88):
    try:
        import psutil
        vm = psutil.virtual_memory()
        total, used = vm.total, vm.total - vm.available
    except ImportError:
        total, used = _mac() if sys.platform == "darwin" else _linux()
    pct = 100.0 * used / total
    level = "critical" if pct >= critical else "warning" if pct >= warning else "ok"
    return {"total_gb": round(total / 2 ** 30, 1), "used_gb": round(used / 2 ** 30, 1), "percent": round(pct, 1),
            "level": level}


def wait_for_memory(cfg=None, log=print, max_wait=600):
    m = (cfg or {}).get("memory", {})
    w, c = m.get("warning_percent", 75), m.get("critical_percent", 88)
    t0 = time.time()
    while True:
        s = status(w, c)
        if s["level"] != "critical":
            if s["level"] == "warning":
                log("memory high (%s%% used): continuing one task at a time" % s["percent"])
            return s
        if time.time() - t0 > max_wait:
            raise RuntimeError("memory stayed above %s%% for %d s: close other apps and run again (it resumes)"
                               % (c, max_wait))
        log("memory critical (%s%% used): pausing 15 s before the next heavy step" % s["percent"])
        time.sleep(15)


if __name__ == "__main__":
    s = status()
    print("memory: %(used_gb)s of %(total_gb)s GB used (%(percent)s%%) -> %(level)s" % s)
