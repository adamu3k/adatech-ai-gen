"""What this computer has, and the settings that suit it."""
import ctypes
import os
import re
import shutil
import sys
import time

from .config import projects_dir, run, settings

_gpu = (0, [])
# How long a clip takes next to an RTX 3060, from each card's published raw speed. Only a first guess: real times replace it.
SLOWER = [(r"\bP4\b", 3.0), (r"\bP40\b", 1.6), (r"\bP100\b", 1.6), (r"\bV100\b", 1.0), (r"\bT4\b", 1.7), (r"\bT4G\b", 1.7), (r"\bA2\b", 2.8),
          (r"\bL4\b", 0.5), (r"\bA10\b", 0.5), (r"\bA2000\b", 1.6), (r"4000 SFF", 0.7), (r"2000 Ada", 1.1), (r"\bA4000\b", 0.8),
          (r"3050", 1.6), (r"3060 Ti", 1.0), (r"3070|4060 Ti", 0.8), (r"3080|4070", 0.5), (r"3090|4080|5070|5080", 0.4), (r"4090|5090", 0.25),
          (r"RX 6[67]\d\d", 2.2), (r"RX 76\d\d", 2.0), (r"RX 6[89]\d\d|RX 7[78]\d\d", 1.4), (r"RX 90\d\d", 1.2), (r"RX 79\d\d", 0.9), (r"Arc", 2.0)]
SERVER = r"Tesla|\bNVIDIA (A2|A10|A16|A30|A40|L4|L40|L40S|T4|P4)\b"


def _nvidia():
    rows = []
    try:
        out = run(["nvidia-smi", "--query-gpu=name,memory.total,memory.used,utilization.gpu,temperature.gpu,"
                   "compute_cap,driver_version,uuid", "--format=csv,noheader,nounits"], text=True, timeout=8).stdout
        for line in out.splitlines():
            c = [x.strip() for x in line.split(",")]
            if len(c) >= 8:
                num = [float(x) if x.replace(".", "", 1).isdigit() else 0 for x in c[1:6]]
                rows.append({"vendor": "nvidia", "name": c[0], "vram_mb": int(num[0]), "used_mb": int(num[1]), "load": int(num[2]),
                             "temp": int(num[3]), "compute": num[4], "driver": c[6], "id": c[7]})
    except Exception:           # noqa: BLE001 - no NVIDIA card, or a hung driver tool: neither may stop the app
        pass
    return rows


def _registry():
    """AMD and Intel cards, as Windows itself lists them (their own tools aren't always installed)."""
    if os.name != "nt":
        return []
    import winreg
    rows, root = [], r"SYSTEM\CurrentControlSet\Control\Class\{4d36e968-e325-11ce-bfc1-08002be10318}"
    for i in range(24):
        try:
            with winreg.OpenKey(winreg.HKEY_LOCAL_MACHINE, f"{root}\\{i:04d}") as k:
                def get(name, k=k):
                    try:
                        return winreg.QueryValueEx(k, name)[0]
                    except OSError:
                        return ""
                rows.append((str(get("MatchingDeviceId")).lower(), str(get("DriverDesc")), get("HardwareInformation.qwMemorySize"), str(get("DriverVersion"))))
        except OSError:
            continue
    return rows


def _others():
    out = []
    for dev, name, mem, driver in _registry():
        vendor = "amd" if "ven_1002" in dev else "intel" if "ven_8086" in dev else ""
        if not vendor or not name:
            continue
        if isinstance(mem, bytes):
            mem = int.from_bytes(mem[:8], "little")
        row = {"vendor": vendor, "name": name, "vram_mb": int(mem or 0) // 2**20, "used_mb": 0, "load": 0, "temp": 0, "compute": 0.0,
               "driver": driver, "id": f"{vendor}:{name}"}
        if row["id"] not in [r["id"] for r in out]:         # old driver entries repeat the same card
            out.append(row)
    return out


def tier(g):
    """full: FreeVideo and everything else. comfy: AI video through ComfyUI only. light: no AI video."""
    if g["vram_mb"] < 7.4 * 1024:
        return "light"
    if g["vendor"] == "nvidia":
        return "full" if g["compute"] >= 8 else "comfy" if g["compute"] >= 6 else "light"
    if g["vendor"] == "amd":        # ROCm on Windows starts at RDNA 2
        m = re.search(r"RX\s*(\d{4})", g["name"])
        new = (m and int(m[1]) >= 6000) or re.search(r"PRO\s*(W[67]\d{3}|V620|V710|R9\d{3})|Ryzen AI Max|\b(8050S|8060S)\b", g["name"], re.I)
        return "comfy" if new else "light"
    return "comfy" if "arc" in g["name"].lower() else "light"


def gpus(fresh=False):
    global _gpu
    if not fresh and time.time() - _gpu[0] < 4:
        return _gpu[1]
    rows = _nvidia() + _others()
    for g in rows:
        g["tier"] = tier(g)
        g["slower"] = next((x for pattern, x in SLOWER if re.search(pattern, g["name"], re.I)), 1.0)
        g["server"] = bool(re.search(SERVER, g["name"]))
    _gpu = (time.time(), rows)
    return rows


def pick(rows):
    """The card that does the work: the one chosen in Settings, else the most able one."""
    want = settings()["gpu"]
    order = {"full": 2, "comfy": 1, "light": 0}
    return next((g for g in rows if g["id"] == want), None) or max(rows, key=lambda g: (order[g["tier"]], g["vram_mb"]), default=None)


def card_env():
    """With two cards, the engines must only see the one that was picked."""
    rows = gpus()
    g = pick(rows)
    return {"CUDA_VISIBLE_DEVICES": g["id"]} if g and g["vendor"] == "nvidia" and sum(r["vendor"] == "nvidia" for r in rows) > 1 else {}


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
    rows = gpus()
    best = pick(rows)
    vram, ram = (best["vram_mb"] / 1024 if best else 0), ram_gb()
    free = round(shutil.disk_usage(projects_dir()).free / 2**30)
    level = best["tier"] if best else "none"
    notes = []
    if not best:
        headline = "No graphics card found"
    elif level == "light":
        headline = f"{best['name']} ({vram:.0f} GB) can't make AI video"
    else:
        headline = f"{best['name']} ({vram:.0f} GB) can make AI video"
    if level in ("none", "light"):
        notes.append("AI video needs 8 GB on an NVIDIA card (GTX 10-series, Tesla P4 or newer), an AMD RX 6000 or newer, or an Intel Arc. "
                     "Here you can write, make pictures through Gemini, and build films with moving pictures.")
    if level == "comfy":
        notes.append({"amd": "AMD cards make clips through ComfyUI. Use Windows 11 and AMD's newest driver.",
                      "intel": "Intel cards make clips through ComfyUI. This is the least tested route."}.get(
                          best["vendor"], "This card is too old for FreeVideo, so clips are made through ComfyUI."))
    if level in ("full", "comfy"):
        if vram < 11:
            notes.append("With 8 GB, use Draft or Balanced for whole films, and close games and browsers with video while it works.")
        if best["server"]:
            notes.append("Server cards have no fan of their own: put a fan on it, or it will overheat and slow down.")
        if ram < 31:
            notes.append(f"This computer has {ram:.0f} GB of memory. The models wait there when they don't fit on the card, so 32 GB or more is clearly faster.")
        if free < 90:
            notes.append(f"Only {free} GB free on the projects disk. The AI models need roughly 50 to 110 GB on an SSD.")
    return {"gpu": best, "cards": rows, "ram_gb": ram, "disk_free_gb": free, "level": level, "headline": headline, "notes": notes,
            "director_model": "qwen3.5:9b" if vram >= 7.5 else "qwen3.5:4b"}
