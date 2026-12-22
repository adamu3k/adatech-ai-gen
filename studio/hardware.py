"""What this computer has, and the settings that suit it."""
import ctypes
import os
import shutil
import sys
import time

from .config import projects_dir, run

_gpu = (0, [])


def gpus(fresh=False):
    global _gpu
    if not fresh and time.time() - _gpu[0] < 4:
        return _gpu[1]
    rows = []
    try:
        out = run(["nvidia-smi", "--query-gpu=name,memory.total,memory.used,utilization.gpu,temperature.gpu,"
                   "compute_cap,driver_version", "--format=csv,noheader,nounits"], text=True, timeout=8).stdout
        for line in out.splitlines():
            c = [x.strip() for x in line.split(",")]
            if len(c) >= 7:
                num = [float(x) if x.replace(".", "", 1).isdigit() else 0 for x in c[1:6]]
                rows.append({"name": c[0], "vram_mb": int(num[0]), "used_mb": int(num[1]), "load": int(num[2]),
                             "temp": int(num[3]), "compute": num[4], "driver": c[6]})
    except (OSError, ValueError, TimeoutError):
        pass
    except Exception:           # noqa: BLE001 - a hung driver tool must not stop the app
        pass
    _gpu = (time.time(), rows)
    return rows


def ram_gb():
    if os.name == "nt":
        class Status(ctypes.Structure):
            _fields_ = [("len", ctypes.c_ulong), ("load", ctypes.c_ulong)] + [
                (n, ctypes.c_ulonglong) for n in ("total", "free", "tp", "fp", "tv", "fv", "ev")]
        s = Status()
        s.len = ctypes.sizeof(s)
        ctypes.windll.kernel32.GlobalMemoryStatusEx(ctypes.byref(s))
        return round(s.total / 2**30, 1)
    if sys.platform == "darwin":
        return round(int(run(["sysctl", "-n", "hw.memsize"], text=True).stdout or 0) / 2**30, 1)
    return round(os.sysconf("SC_PAGE_SIZE") * os.sysconf("SC_PHYS_PAGES") / 2**30, 1)


def report():
    g = gpus()
    best = max(g, key=lambda x: x["vram_mb"], default=None)
    vram, ram = (best["vram_mb"] / 1024 if best else 0), ram_gb()
    free = round(shutil.disk_usage(projects_dir()).free / 2**30)
    notes = []
    if not best:
        level, headline = "none", "No NVIDIA graphics card found"
        notes.append("You can still write scripts, make pictures through Gemini, and build films with moving stills.")
    elif vram < 7.5 or best["compute"] < 8:
        level, headline = "light", f"{best['name']} ({vram:.0f} GB) can't make AI video"
        notes.append("MiniMax H3 needs an RTX 30-series card or newer with 8 GB. Here you can write, "
                     "make pictures through Gemini, and build films with moving stills.")
    else:
        level, headline = "full", f"{best['name']} ({vram:.0f} GB) can make AI video"
        if vram < 11:
            notes.append("8 GB plan: Balanced (960×544) for whole films, Quality (1344×768) for short ones. "
                         "Close games and browsers with video while it works.")
    if ram < 15:
        notes.append(f"This computer has {ram:.0f} GB of memory. FreeVideo needs at least 16 GB.")
    elif ram < 31 and level == "full":
        notes.append("32 GB of memory would make video noticeably steadier; 16 GB is the minimum.")
    if level == "full" and free < 90:
        notes.append(f"Only {free} GB free on the projects disk. The AI models need roughly 50 to 90 GB on an SSD.")
    return {"gpu": best, "ram_gb": ram, "disk_free_gb": free, "level": level, "headline": headline, "notes": notes,
            "director_model": "qwen3.5:9b" if vram >= 7.5 else "qwen3.5:4b"}
