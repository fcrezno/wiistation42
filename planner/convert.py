"""Converts any video files into files the Wii plays well, for a show or for commercials.

  py -3 convert.py [--audio LANG] [--subs LANG|none|auto] [--subs-title TEXT] <output folder> <video file or folder> [more ...]

  --audio jpn        use the first audio track in that language (default: English if there is one)
  --subs eng         burn in the first text subtitle track in that language, whatever the audio
  --subs none        never burn in subtitles
  --subs-title Funi  among the subtitle tracks of that language, the one whose title has this text
  --all-audio        keep EVERY audio track (the chosen one first), so you can switch dub / original
                     on the Wii while it plays (WiiMC: D-pad down on the GameCube controller)
  (default --subs auto: English subtitles only when the audio is not English)

The settings are the ones that worked on a real Wii with WiiMC:
  - 640x480. A wide picture (wider than 1.45 after the pixel shape) keeps its shape with black
    bars at the top and bottom; a 4:3 picture fills the screen.
  - MPEG-4 (Xvid) quality 4 + MP3 128k stereo, in an AVI.
  - A key frame every 2 seconds, so channel changes and skips are quick.
  - More than 30 frames a second becomes 29.97.
  - An English audio track is used when there is one. When the audio is in another language and the
    file has English subtitles (text, not pictures), they are burned into the picture: the Wii
    player cannot show subtitle tracks.
  - Folders named Extras, Alternative, Bonus, Samples or Specials Features are skipped.
Files that are already in the output folder are skipped, so you can run it again after adding
more. Each file is written under a temporary name first, and its length is checked against the
source before it gets its real name.
"""
import glob
import json
import os
import subprocess
import sys

SKIP_DIRS = ("extra", "alternative", "bonus", "sample", "special feature", "featurette")
TEXT_SUBS = ("ass", "ssa", "subrip", "srt", "mov_text", "webvtt", "text")
ENGLISH = ("eng", "en", "english")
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


CHOICE = {"audio": None, "subs": "auto", "subs_title": None, "all_audio": False}   # set by the command line


def list_tracks(path):
    """([(lang, title)] audio, [(lang, title, codec)] subtitles) of a file, for Studio's chooser."""
    r = subprocess.run([FFPROBE, "-v", "error", "-show_entries", "stream=codec_type,codec_name:stream_tags=language,title",
                        "-of", "json", path], capture_output=True, text=True, encoding="utf-8", creationflags=NOWINDOW)
    streams = json.loads(r.stdout or "{}").get("streams", [])
    tag = lambda s, k: (s.get("tags", {}).get(k) or "")
    return ([((tag(s, "language") or "und").lower(), tag(s, "title")) for s in streams if s.get("codec_type") == "audio"],
            [((tag(s, "language") or "und").lower(), tag(s, "title"), s.get("codec_name", "")) for s in streams
             if s.get("codec_type") == "subtitle"])


def tracks(path):
    """(audio map, subtitle index to burn or None, a note). Without a choice: English audio first,
    English text subtitles burned in when the audio is not English."""
    r = subprocess.run([FFPROBE, "-v", "error", "-show_entries", "stream=index,codec_type,codec_name:stream_tags=language,title",
                        "-of", "json", path], capture_output=True, text=True, encoding="utf-8", creationflags=NOWINDOW)
    streams = json.loads(r.stdout or "{}").get("streams", [])
    lang = lambda s: (s.get("tags", {}).get("language") or "und").lower()
    audio = [s for s in streams if s.get("codec_type") == "audio"]
    subs = [s for s in streams if s.get("codec_type") == "subtitle"]
    want_a = CHOICE["audio"]
    pick = next((i for i, s in enumerate(audio) if want_a and lang(s) == want_a), None)
    if pick is None:
        pick = next((i for i, s in enumerate(audio) if lang(s) in ENGLISH), 0)
    amap = ["-map", "0:a:%d?" % pick]
    if CHOICE["all_audio"]:
        amap += [x for i in range(len(audio)) if i != pick for x in ("-map", "0:a:%d" % i)]
    alang = lang(audio[pick]) if audio else "und"
    mode = CHOICE["subs"]
    if mode == "none" or not subs or (mode == "auto" and (alang in ENGLISH or alang == "und")):
        return amap, None, "audio %s" % alang
    want_s = ENGLISH if mode == "auto" else (mode,)
    # a text track in that language; with several, the chosen title, else not "signs"/"songs" only
    eng = [(i, s) for i, s in enumerate(subs) if lang(s) in want_s and s.get("codec_name") in TEXT_SUBS]
    if CHOICE["subs_title"]:
        named = [(i, s) for i, s in eng if CHOICE["subs_title"].lower() in (s.get("tags", {}).get("title") or "").lower()]
        eng = named or eng
    full = [(i, s) for i, s in eng if not any(w in (s.get("tags", {}).get("title") or "").lower()
                                               for w in ("sign", "song", "forced"))]
    chosen = (full or eng or [None])[0]
    if chosen is None:
        return amap, None, "audio %s, NO %s text subtitles to burn in" % (alang, "/".join(want_s))
    return amap, chosen[0], "audio %s + %s subtitles burned in" % (alang, lang(chosen[1]))


def sub_filter(src, index):
    """The subtitles filter, run with the video's folder as the working folder so the path has no
    drive letter (a colon breaks the filter parser). Fonts attached to an MKV are used."""
    name = os.path.basename(src).replace("\\", "/").replace("'", r"\'")
    return "subtitles='%s':si=%d" % (name, index)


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
    amap, sub, note = tracks(src)
    rate = []
    if fps > 31 or fps <= 0:
        fps = 30000 / 1001
        rate = ["-r", "30000/1001"]
    tmp = os.path.abspath(dst + ".part.avi")
    vf = video_filter(w, h, sar)
    if sub is not None:
        vf = sub_filter(src, sub) + "," + vf      # burn at the source size, then scale
    test = os.environ.get("WS42_TEST_SECONDS")    # a quick test: only the first N seconds
    if test:
        dur = min(dur, float(test))
    print(f"  converting: {os.path.basename(src)}  ({w}x{h}, {dur / 60:.1f} min, {note})", flush=True)
    cmd = [FFMPEG, "-v", "error", "-y", "-i", os.path.basename(src), "-map", "0:v:0", *amap,
           *(["-t", test] if test else []),
           "-vf", vf, *rate,
           "-c:v", "mpeg4", "-vtag", "XVID", "-q:v", "4", "-g", str(int(round(fps * 2))),
           "-c:a", "libmp3lame", "-b:a", "128k", "-ac", "2", "-ar", "48000", "-sn", tmp]
    r = subprocess.run(cmd, capture_output=True, text=True, encoding="utf-8", errors="replace",
                       cwd=os.path.dirname(os.path.abspath(src)), creationflags=NOWINDOW)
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
            for dirpath, dirs, files in os.walk(p):
                skipped = [d for d in dirs if any(k in d.lower() for k in SKIP_DIRS)]
                for d in skipped:
                    print(f"  skipping the folder {d}")
                dirs[:] = sorted(d for d in dirs if d not in skipped)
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
    args = sys.argv[1:]
    if "--all-audio" in args:
        CHOICE["all_audio"] = True
        args.remove("--all-audio")
    for flag, key in (("--audio", "audio"), ("--subs", "subs"), ("--subs-title", "subs_title")):
        if flag in args:
            i = args.index(flag)
            CHOICE[key] = args[i + 1].lower() if key != "subs_title" else args[i + 1]
            del args[i:i + 2]
    if len(args) < 2:
        sys.exit(__doc__)
    sys.exit(0 if main(args[0], args[1:]) else 1)
