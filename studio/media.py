"""ffmpeg: looking at files, stills with camera movement, shot mixing and the finished film."""
import gzip
import json
import os
import re
import shutil
import subprocess
import threading
import time
from pathlib import Path

from .config import BASE, NO_WINDOW, PLATFORM, Cancelled, StudioError, data_dir, run

FPS = 24
IMAGE_TYPES = {"png": ".png", "mjpeg": ".jpg", "webp": ".webp"}


def tool(name):
    exe = name + (".exe" if os.name == "nt" else "")
    for d in (BASE / "bin", BASE, data_dir() / "bin"):
        if (d / exe).is_file():
            return str(d / exe)
    found = shutil.which(name)
    if not found:
        raise StudioError("ffmpeg is missing. Install the app again, or run: winget install Gyan.FFmpeg" if PLATFORM == "windows" else "ffmpeg is missing. Connect to the internet and start the app again.")
    return found


# Mac and Linux fetch these once, on the first start: (file, SHA-256 of the packed file)
_FF = "https://github.com/eugeneware/ffmpeg-static/releases/download/b6.1.1/"
TOOLS = {"mac": (("ffmpeg-darwin-arm64.gz", "8923876afa8db5585022d7860ec7e589af192f441c56793971276d450ed3bbfa"), ("ffprobe-darwin-arm64.gz", "d986a8ec7b030899fe66a8a288ed809a3543338705a3ce178cfb85869c5d80be")),
         "linux": (("ffmpeg-linux-x64.gz", "bfe8a8fc511530457b528c48d77b5737527b504a3797a9bc4866aeca69c2dffa"), ("ffprobe-linux-x64.gz", "25d9b6ccb05e3d9de9e04e31e2506d8dd7f9f0418981965ac6df12e8d3afd067"))}


def get_tools(say=print):
    """Make sure ffmpeg is here. The Windows app brings its own."""
    from .models import fetch
    for name, sha in TOOLS.get(PLATFORM, ()):
        short = name.split("-")[0]
        try:
            tool(short)
        except StudioError:
            say(f"Getting {short}, once only")
            z = fetch(_FF + name, data_dir() / "bin" / name, lambda f, t: None, lambda: False, short, sha)
            out = data_dir() / "bin" / short
            with gzip.open(z) as a, out.open("wb") as b:
                shutil.copyfileobj(a, b)
            out.chmod(0o755)
            z.unlink()


def ffmpeg(args, total=0, progress=None, cancelled=None):
    """Run ffmpeg; progress(0..1) while it works, stops quickly when cancelled."""
    cmd = [tool("ffmpeg"), "-hide_banner", "-loglevel", "error", "-nostdin", "-y",
           "-progress", "pipe:1", *[str(a) for a in args]]
    p = subprocess.Popen(cmd, stdout=subprocess.PIPE, stderr=subprocess.PIPE, creationflags=NO_WINDOW,
                         text=True, encoding="utf-8", errors="replace")
    errors = []
    reader = threading.Thread(target=lambda: errors.extend(p.stderr.readlines()[-30:]), daemon=True)
    reader.start()
    try:
        for line in p.stdout:
            if cancelled and cancelled():
                raise Cancelled()
            m = re.match(r"out_time_us=(\d+)", line)
            if m and total and progress:
                progress(min(1.0, int(m[1]) / 1e6 / total))
        p.wait()
    finally:
        if p.poll() is None:
            p.kill()
            p.wait()
        reader.join(5)
        p.stdout.close()
        p.stderr.close()
    if p.returncode:
        raise StudioError("ffmpeg: " + ("".join(errors).strip()[-600:] or "failed"))


def probe(path):
    r = run([tool("ffprobe"), "-v", "error", "-show_entries",
             "format=duration:stream=codec_type,codec_name,width,height,duration", "-of", "json", path],
            text=True, encoding="utf-8", errors="replace", timeout=60)
    try:
        v = json.loads(r.stdout or "{}")
    except ValueError:
        v = {}
    streams = v.get("streams", [])
    vid = next((s for s in streams if s["codec_type"] == "video"), {})
    dur = v.get("format", {}).get("duration") or vid.get("duration") or 0
    return {"seconds": float(dur) if dur not in ("N/A", None) else 0.0, "width": vid.get("width", 0),
            "height": vid.get("height", 0), "codec": vid.get("codec_name", ""),
            "audio": any(s["codec_type"] == "audio" for s in streams)}


def add_picture(data, target_stem):
    """Check that bytes really are a picture, then save them as target_stem + the right extension."""
    if len(data) > 60 * 2**20:
        raise StudioError("That picture is too large (60 MB is the limit).")
    stem = Path(target_stem)
    stem.parent.mkdir(parents=True, exist_ok=True)
    kind = (".png" if data[:8] == b"\x89PNG\r\n\x1a\n" else ".jpg" if data[:3] == b"\xff\xd8\xff"
            else ".webp" if data[:4] == b"RIFF" and data[8:12] == b"WEBP" else "")
    if not kind:
        raise StudioError("That isn't a picture this app can read. Use PNG, JPG or WebP.")
    out = stem.with_name(f"{stem.name}-{int(time.time() * 1000) % 10**9}{kind}")
    out.write_bytes(data)
    try:
        info = probe(out)
        if not info["width"]:
            raise StudioError("That picture is damaged and can't be opened.")
    except BaseException:
        out.unlink(missing_ok=True)
        raise
    return out


def cover(w, h):
    return f"scale={w}:{h}:force_original_aspect_ratio=increase:flags=lanczos,crop={w}:{h},setsar=1"


def fit_picture(src, out, w, h):
    """The scene picture at exactly the video's shape, so the video model never squashes a face."""
    ffmpeg(["-i", src, "-vf", cover(w, h), "-frames:v", "1", out])
    return out


MOVES = ("push_in", "pull_out", "pan_left", "pan_right", "static")


def still_clip(image, out, seconds, w, h, move="push_in", cancelled=None, progress=None):
    """A still with a slow camera move. Needs no graphics card."""
    n = max(2, round(seconds * FPS))
    t = f"(on/{n - 1})"
    ease = f"({t}*{t}*(3-2*{t}))"
    z, x, y = {
        "push_in": (f"1+0.10*{ease}", "iw/2-(iw/zoom/2)", "ih/2.2-(ih/zoom/2.2)"),
        "pull_out": (f"1.10-0.10*{ease}", "iw/2-(iw/zoom/2)", "ih/2.2-(ih/zoom/2.2)"),
        "pan_left": ("1.10", f"(iw-iw/zoom)*(1-{ease})", "ih/2-(ih/zoom/2)"),
        "pan_right": ("1.10", f"(iw-iw/zoom)*{ease}", "ih/2-(ih/zoom/2)"),
    }.get(move, ("1", "0", "0"))
    # work at 1.5 times the size so the slow move doesn't jitter
    vf = f"{cover(w * 3 // 4 * 2, h * 3 // 4 * 2)},zoompan=z='{z}':x='{x}':y='{y}':d={n}:s={w}x{h}:fps={FPS},format=yuv420p"
    ffmpeg(["-i", image, "-f", "lavfi", "-i", "anullsrc=r=48000:cl=stereo", "-vf", vf, "-frames:v", n,
            "-t", f"{n / FPS:.3f}", "-c:v", "libx264", "-preset", "veryfast", "-crf", "17", "-c:a", "aac", out],
           seconds, progress, cancelled)
    return out


def last_frame(video, out):
    ffmpeg(["-sseof", "-0.4", "-i", video, "-update", "1", "-q:v", "2", out])
    return out


def voice_sample(video, out, seconds=12):
    ffmpeg(["-i", video, "-vn", "-t", seconds, "-ac", "1", "-ar", "48000", "-af", "highpass=f=80", out])
    return out


def shot_part(src, out, w, h, seconds, voices=(), keep_sound=True, fade_in=0, fade_out=0, cues=(), cancelled=None):
    """One shot, ready to join: same size, rate and sound layout as every other shot.
    voices: [(wav, start_seconds)] laid over the shot; the shot's own sound drops under them."""
    info = probe(src)
    args = ["-i", src, "-f", "lavfi", "-i", "anullsrc=r=48000:cl=stereo"]
    for wav, _ in voices:
        args += ["-i", wav]
    v = f"[0:v]{cover(w, h)},fps={FPS},tpad=stop_mode=clone:stop_duration=30,trim=0:{seconds:.3f},setpts=PTS-STARTPTS"
    if cues:        # drawn here, so joining the film never has to encode the picture a second time
        ass = Path(out).with_suffix(".ass")
        ass.write_text(ass_header(w, h) + "".join(ass_line(a, b, ass_text(x)) for a, b, x in cues), encoding="utf-8")
        v += "," + subs(ass)
    if fade_in:
        v += f",fade=t=in:d={fade_in}"
    if fade_out:
        v += f",fade=t=out:st={max(0, seconds - fade_out):.3f}:d={fade_out}"
    v += ",format=yuv420p[v]"
    base = "[0:a]" if keep_sound and info["audio"] else "[1:a]"
    vol = 0.35 if voices else 1
    parts = [v, f"{base}aresample=48000,aformat=channel_layouts=stereo,volume={vol},apad,atrim=0:{seconds:.3f},asetpts=PTS-STARTPTS[b]"]
    names = "[b]"
    for i, (_, start) in enumerate(voices):
        parts.append(f"[{i + 2}:a]aresample=48000,aformat=channel_layouts=stereo,adelay={int(start * 1000)}:all=1[n{i}]")
        names += f"[n{i}]"
    tail = f"afade=t=in:d=0.02,afade=t=out:st={max(0, seconds - 0.04):.3f}:d=0.04"
    parts.append(f"{names}amix=inputs={len(voices) + 1}:duration=first:normalize=0,{tail}[a]")
    ffmpeg([*args, "-filter_complex", ";".join(parts), "-map", "[v]", "-map", "[a]", "-t", f"{seconds:.3f}",
            "-c:v", "libx264", "-preset", "veryfast", "-crf", "19", "-r", FPS, "-video_track_timescale", "12288",
            "-c:a", "pcm_s16le", "-ar", "48000", out], cancelled=cancelled)
    return out


def card(out, title, subtitle, w, h, seconds=3.0):
    """Opening title, drawn by the subtitle engine so any language's letters work."""
    ass = Path(out).with_suffix(".ass")
    ass.write_text(ass_header(w, h) + ass_line(0.3, seconds - 0.2, r"{\an5\fad(500,400)\fs%d\b1}" % int(min(w, h * 1.4) / 13)
                   + ass_text(title) + (r"\N{\fs%d\b0\1c&HBBBBBB&}" % int(min(w, h * 1.4) / 34) + ass_text(subtitle) if subtitle else "")),
                   encoding="utf-8")
    ffmpeg(["-f", "lavfi", "-i", f"color=c=0x08090d:s={w}x{h}:r={FPS}:d={seconds}", "-f", "lavfi", "-i",
            "anullsrc=r=48000:cl=stereo", "-vf", f"{subs(ass)},format=yuv420p", "-t", seconds, "-c:v", "libx264",
            "-preset", "veryfast", "-crf", "19", "-r", FPS, "-video_track_timescale", "12288", "-c:a", "pcm_s16le", out])
    return out


def ass_text(t):
    return re.sub(r"\s+", " ", (t or "").replace("\\", "/").replace("{", "(").replace("}", ")")).strip()


def ass_time(s):
    cs = max(0, round(s * 100))
    return f"{cs // 360000}:{cs // 6000 % 60:02d}:{cs // 100 % 60:02d}.{cs % 100:02d}"


def ass_header(w, h):
    size = int(min(w * 0.6, h) / 19)
    return ("[Script Info]\nScriptType: v4.00+\nWrapStyle: 0\nScaledBorderAndShadow: yes\n"
            f"PlayResX: {w}\nPlayResY: {h}\n\n[V4+ Styles]\n"
            "Format: Name,Fontname,Fontsize,PrimaryColour,SecondaryColour,OutlineColour,BackColour,Bold,Italic,Underline,"
            "StrikeOut,ScaleX,ScaleY,Spacing,Angle,BorderStyle,Outline,Shadow,Alignment,MarginL,MarginR,MarginV,Encoding\n"
            f"Style: Default,Segoe UI,{size},&H00FFFFFF,&H00FFFFFF,&H00101010,&H80000000,1,0,0,0,100,100,0,0,1,"
            f"{max(1, size / 14):.1f},{max(0.5, size / 40):.1f},2,{w // 12},{w // 12},{h // 14},1\n\n"
            "[Events]\nFormat: Layer,Start,End,Style,Name,MarginL,MarginR,MarginV,Effect,Text\n")


def ass_line(a, b, text):
    return f"Dialogue: 0,{ass_time(a)},{ass_time(b)},Default,,0,0,0,,{text}\n"


def subs(path):
    p = str(path).replace("\\", "/").replace("'", r"'\\\''").replace(":", r"\:")
    return f"subtitles=filename='{p}'"


def srt(cues):
    def t(s):
        ms = max(0, round(s * 1000))
        return f"{ms // 3600000:02d}:{ms // 60000 % 60:02d}:{ms // 1000 % 60:02d},{ms % 1000:03d}"
    return "".join(f"{i}\n{t(a)} --> {t(b)}\n{x}\n\n" for i, (a, b, x) in enumerate(cues, 1))


def join(parts, out, work, music=None, music_volume=14, progress=None, cancelled=None):
    """Every shot in order, music lowered under speech, even loudness: one MP4. The picture is copied, not re-encoded."""
    lst = Path(work) / "list.txt"
    lst.write_text("".join("file '%s'\n" % str(Path(p).resolve()).replace("\\", "/").replace("'", "'\\''") for p in parts),
                   encoding="utf-8")
    total = sum(probe(p)["seconds"] for p in parts)
    args = ["-f", "concat", "-safe", "0", "-i", lst]
    loud = "loudnorm=I=-15:TP=-1.5:LRA=11,aresample=48000[a]"
    chain = "[0:a]" + loud
    if music:
        args += ["-stream_loop", "-1", "-i", music]
        chain = ("[0:a]asplit[s1][s2];"
                 f"[1:a]aresample=48000,aformat=channel_layouts=stereo,volume={music_volume / 100:.3f},atrim=0:{total:.3f},"
                 f"afade=t=in:d=2,afade=t=out:st={max(0, total - 3):.3f}:d=3[m];"
                 "[m][s2]sidechaincompress=threshold=0.02:ratio=6:attack=60:release=700[d];"
                 "[s1][d]amix=inputs=2:duration=first:normalize=0," + loud)
    tmp = Path(out).with_suffix(".part.mp4")
    try:
        ffmpeg([*args, "-filter_complex", chain, "-map", "0:v", "-map", "[a]", "-t", f"{total:.3f}", "-c:v", "copy",
                "-c:a", "aac", "-b:a", "192k", "-movflags", "+faststart", tmp], total, progress, cancelled)
        os.replace(tmp, out)
    finally:
        tmp.unlink(missing_ok=True)
    return total
