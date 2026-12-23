"""What this computer has, and the settings that suit it."""
import ctypes
import os
import re
import shutil
import sys
import time
from pathlib import Path

from .config import PLATFORM, projects_dir, run, settings

_gpu = (0, [])
# How long a clip takes next to an RTX 3060, from each card's published raw speed. Only a first guess: real times replace it.
SLOWER = [(r"\b(1050|1650|960|M2000|P1000|T600|T1000)\b", 3.3), (r"RX 5[4-9]0\b|RX 4[678]0|WX [4-7]100", 2.0), (r"BC-?250|5700", 1.1), (r"^Apple M\d$", 2.5), (r"^Apple M\d Pro", 1.6), (r"\bP4\b", 3.0), (r"\bP40\b", 1.6), (r"\bP100\b", 1.6), (r"\bV100\b", 1.0), (r"\bT4\b", 1.7), (r"\bT4G\b", 1.7), (r"\bA2\b", 2.8),
          (r"\bL4\b", 0.5), (r"\bA10\b", 0.5), (r"\bA2000\b", 1.6), (r"4000 SFF", 0.7), (r"2000 Ada", 1.1), (r"\bA4000\b", 0.8),
          (r"3050", 1.6), (r"3060 Ti", 1.0), (r"3070|4060 Ti", 0.8), (r"3080|4070", 0.5), (r"3090|4080|5070|5080", 0.4), (r"4090|5090", 0.25),
          (r"5060|A4500|A5000", 0.6), (r"A6000|5000 Ada|6000 Ada|RTX PRO", 0.35), (r"RX 6[67]\d\d", 2.2), (r"RX 76\d\d", 2.0), (r"RX 6[89]\d\d|RX 7[78]\d\d", 1.4), (r"RX 90\d\d", 1.2), (r"RX 79\d\d", 0.9), (r"Arc", 2.0)]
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


# Linux knows some of these only by number
CHIPS = {"0x13fe": "AMD BC-250", "0x731f": "AMD Radeon RX 5700", "0x7340": "AMD Radeon RX 5500"}


def _linux():
    """AMD and Intel cards on Linux, with the temperature AMD's driver gives there."""
    out = []
    for d in sorted(Path("/sys/class/drm").glob("card[0-9]*/device")):
        def get(name, d=d):
            try:
                return (d / name).read_text().strip()
            except OSError:
                return ""
        vendor = {"0x1002": "amd", "0x8086": "intel"}.get(get("vendor"))
        if not vendor or "-" in d.parent.name:
            continue
        chip, vram = get("device"), int(get("mem_info_vram_total") or 0) // 2**20
        if chip == "0x13fe":            # the BC-250 shares its 16 GB between the processor and the graphics
            vram += int(get("mem_info_gtt_total") or 0) // 2**20
        name = CHIPS.get(chip) or _lspci(d.resolve().name) or f"{vendor.upper()} graphics {chip}"
        heat = next((int(f.read_text()) // 1000 for f in d.glob("hwmon/hwmon*/temp1_input")), 0)
        out.append({"vendor": vendor, "name": name, "vram_mb": vram, "used_mb": int(get("mem_info_vram_used") or 0) // 2**20,
                    "load": int(get("gpu_busy_percent") or 0), "temp": heat, "compute": 0.0, "driver": "", "id": f"{vendor}:{d.resolve().name}"})
    return out


def _lspci(slot):
    try:
        text = run(["lspci", "-s", slot], text=True, timeout=5).stdout
    except OSError:
        return ""
    m = re.search(r"\[((?:Radeon|Arc|FirePro)[^\]]*)\]", text)
    return ("AMD " if m and "Arc" not in m[1] else "") + m[1] if m else ""


def _mac():
    """Apple's M chips share the computer's memory with the graphics, which may use about two thirds of it."""
    name = run(["sysctl", "-n", "machdep.cpu.brand_string"], text=True).stdout.strip()
    if not name.startswith("Apple"):
        return []
    return [{"vendor": "apple", "name": name, "vram_mb": int(ram_gb() * 1024 * 2 / 3), "used_mb": 0, "load": 0, "temp": 0, "compute": 0.0, "driver": "", "id": "apple"}]


def _others():
    if PLATFORM != "windows":
        return _linux() if PLATFORM == "linux" else _mac()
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


VULKAN_MB = 3.7 * 1024          # a GTX 1050 Ti with 4 GB makes 640x384 clips
DISCRETE = re.compile(r"\bRX\b|Vega (56|64|Frontier)|Radeon VII|PRO W\d|\bWX\b|BC-?250|\bArc\b|Instinct|\bV\d{3}\b", re.I)


def tier(g):
    """full: FreeVideo and everything else. comfy: AI video through ComfyUI. vulkan: the small Vulkan engine, which needs no CUDA or ROCm. light: none."""
    if g["vram_mb"] < VULKAN_MB:
        return "light"
    if g["vram_mb"] < 7.4 * 1024:
        return "vulkan" if g["vendor"] == "nvidia" or DISCRETE.search(g["name"]) else "light"
    if g["vendor"] == "apple":
        return "vulkan"
    if g["vendor"] == "nvidia":     # FreeVideo sets itself up on Windows only; ComfyUI makes the same kind of clips on Linux
        return "full" if g["compute"] >= 8 and PLATFORM == "windows" else "comfy" if g["compute"] >= 6 else "vulkan"
    if g["vendor"] == "amd":        # ROCm on Windows starts at RDNA 2; on Linux Vulkan is the one that needs no extra driver
        if PLATFORM != "windows":
            return "vulkan" if DISCRETE.search(g["name"]) or g["vram_mb"] > 7.4 * 1024 else "light"
        m = re.search(r"RX\s*(\d{4})", g["name"])
        new = (m and int(m[1]) >= 6000) or re.search(r"PRO\s*(W[67]\d{3}|V620|V710|R9\d{3})|Ryzen AI Max|\b(8050S|8060S)\b", g["name"], re.I)
        return "comfy" if new else "vulkan" if DISCRETE.search(g["name"]) else "light"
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
    chosen = settings()["card_as"]
    if chosen and rows:
        pick(rows)["tier"] = chosen
    _gpu = (time.time(), rows)
    return rows


def pick(rows):
    """The card that does the work: the one chosen in Settings, else the most able one."""
    want = settings()["gpu"]
    order = {"full": 3, "comfy": 2, "vulkan": 1, "light": 0}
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
        notes.append("AI video needs 8 GB on an NVIDIA card, an AMD RX 5000-series or newer, or an Intel Arc. "
                     "Here you can write, make pictures through Gemini, and build films with moving pictures.")
    if level == "comfy":
        notes.append({"amd": "AMD cards make clips through ComfyUI. Use Windows 11 and AMD's newest driver.",
                      "intel": "Intel cards make clips through ComfyUI. This is the least tested route."}.get(
                          best["vendor"], "This card is too old for FreeVideo, so clips are made through ComfyUI."))
    if level == "vulkan":
        notes.append("Pictures and clips are made here, and Kokoro speaks the lines, so lips don't match." if best["vendor"] == "apple" else "This card uses the Vulkan engine: pictures and clips are made here, and Kokoro speaks the lines, so lips don't match.")
    if level in ("full", "comfy", "vulkan"):
        if vram < 7:
            notes.append("With 4 to 6 GB, keep films in Draft. A clip of 5 seconds takes a few minutes.")
        elif vram < 11:
            notes.append("With 8 GB, use Draft or Balanced for whole films, and close games and browsers with video while it works.")
        if best["server"]:
            notes.append("Server cards have no fan of their own: put a fan on it, or it will overheat and slow down.")
        if ram < 31:
            notes.append(f"This computer has {ram:.0f} GB of memory. The models wait there when they don't fit on the card, so 32 GB or more is clearly faster.")
        if free < (30 if level == "vulkan" else 90):
            notes.append(f"Only {free} GB free on the projects disk. The AI models need roughly {'25 GB' if level == 'vulkan' else '50 to 110 GB'} on an SSD.")
    return {"gpu": best, "cards": rows, "ram_gb": ram, "disk_free_gb": free, "level": level, "headline": headline, "notes": notes,
            "director_model": "qwen3.5:9b" if vram >= 7.5 else "qwen3.5:4b"}
