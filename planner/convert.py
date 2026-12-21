"""Converts any video files into files the Wii plays well, for a show or for commercials.

  py -3 convert.py <output folder> <video file or folder> [more ...]

The settings are the ones that worked on a real Wii with WiiMC:
  - 640x480. A wide picture (wider than 1.45 after the pixel shape) keeps its shape with black
    bars at the top and bottom; a 4:3 picture fills the screen.
  - MPEG-4 (Xvid) quality 4 + MP3 128k stereo, in an AVI.
  - A key frame every 2 seconds, so channel changes and skips are quick.
  - More than 30 frames a second becomes 29.97.
Files that are already in the output folder are skipped, so you can run it again after adding
more. Each file is written under a temporary name first, and its length is checked against the
source before it gets its real name.
"""
import glob
import json
import os
import subprocess
import sys

VIDEO_EXTS = (".mp4", ".mkv", ".avi", ".mov", ".m4v", ".wmv", ".mpg", ".mpeg", ".ts", ".webm", ".flv", ".vob")


def tool(name):
    """ffmpeg / ffprobe: WS42_FFMPEG_BIN, then the WinGet package, then PATH."""
    for d in [os.environ.get("WS42_FFMPEG_BIN", "")] + glob.glob(os.path.expandvars(
            r"%LOCALAPPDATA%\Microsoft\WinGet\Packages\Gyan.FFmpeg*\ffmpeg-*\bin")):
        p = os.path.join(d, name + ".exe")
        if d and os.path.isfile(p):
            return p
    return name


FFMPEG, FFPROBE = tool("ffmpeg"), tool("ffprobe")
NOWINDOW = getattr(subprocess, "CREATE_NO_WINDOW", 0)


def probe(path):
    r = subprocess.run([FFPROBE, "-v", "error", "-select_streams", "v:0", "-show_entries",
                        "stream=width,height,sample_aspect_ratio,r_frame_rate:format=duration",
                        "-of", "json", path], capture_output=True, text=True, encoding="utf-8",
                       creationflags=NOWINDOW)
    j = json.loads(r.stdout or "{}")
    s = (j.get("streams") or [{}])[0]
    w, h = int(s.get("width", 0)), int(s.get("height", 0))
    sar = s.get("sample_aspect_ratio", "1:1")
    try:
        sn, sd = (int(x) for x in sar.split(":"))
        sar = sn / sd if sn and sd else 1.0
    except ValueError:
        sar = 1.0
    try:
        fn, fd = (int(x) for x in s.get("r_frame_rate", "0/1").split("/"))
        fps = fn / fd if fd else 0
    except ValueError:
        fps = 0
    dur = float(j.get("format", {}).get("duration", 0) or 0)
    return w, h, sar, fps, dur


def video_filter(w, h, sar):
    dar = (w * sar / h) if w and h else 4 / 3
    if dar > 1.45:                          # wide: keep the shape, bars top and bottom
        ih = int(round(640 / dar / 2)) * 2
        return f"scale=640:{ih},setsar=1,pad=640:480:0:{(480 - ih) // 2}:black"
    return "scale=640:480,setsar=1"         # 4:3 (or near it): fill the screen


def convert(src, out_dir):
    name = os.path.splitext(os.path.basename(src))[0] + ".avi"
    dst = os.path.join(out_dir, name)
    if os.path.exists(dst):
        print(f"  already there: {name}")
        return True
    w, h, sar, fps, dur = probe(src)
    if not w:
        print(f"  NOT A VIDEO (skipped): {src}")
        return False
    rate = []
    if fps > 31 or fps <= 0:
        fps = 30000 / 1001
        rate = ["-r", "30000/1001"]
    tmp = dst + ".part.avi"
    print(f"  converting: {os.path.basename(src)}  ({w}x{h}, {dur / 60:.1f} min)", flush=True)
    cmd = [FFMPEG, "-v", "error", "-y", "-i", src, "-map", "0:v:0", "-map", "0:a:0?",
           "-vf", video_filter(w, h, sar), *rate,
           "-c:v", "mpeg4", "-vtag", "XVID", "-q:v", "4", "-g", str(int(round(fps * 2))),
           "-c:a", "libmp3lame", "-b:a", "128k", "-ac", "2", "-ar", "48000", "-sn", tmp]
    r = subprocess.run(cmd, capture_output=True, text=True, encoding="utf-8", errors="replace",
                       creationflags=NOWINDOW)
    if r.returncode != 0:
        print("  FAILED:", (r.stderr or "").strip()[-400:])
        if os.path.exists(tmp):
            os.remove(tmp)                  # our own half-written file
        return False
    got = probe(tmp)[4]
    if dur and abs(got - dur) > max(2.0, dur * 0.01):
        print(f"  FAILED: the result is {got:.0f} s long, the source {dur:.0f} s; kept as {os.path.basename(tmp)}")
        return False
    os.replace(tmp, dst)
    print(f"  done: {name}")
    return True


def sources(paths):
    for p in paths:
        if os.path.isdir(p):
            for dirpath, _, files in os.walk(p):
                for f in sorted(files):
                    if f.lower().endswith(VIDEO_EXTS) and not f.endswith(".part.avi"):
                        yield os.path.join(dirpath, f)
        elif os.path.isfile(p):
            yield p


def main(out_dir, paths):
    os.makedirs(out_dir, exist_ok=True)
    files = list(sources(paths))
    print(f"{len(files)} video files -> {out_dir}")
    ok = sum(convert(f, out_dir) for f in files)
    print(f"{ok} of {len(files)} ready")
    return ok == len(files)


if __name__ == "__main__":
    if len(sys.argv) < 3:
        sys.exit(__doc__)
    sys.exit(0 if main(sys.argv[1], sys.argv[2:]) else 1)
