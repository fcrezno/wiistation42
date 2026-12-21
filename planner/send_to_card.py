"""Puts your station on the Wii's SD card, in one go.

  py -3 send_to_card.py <card, e.g. H:\\>

  1. makes the folders apps, videos and wiistation42 on the card (if they are not there)
  2. copies your video folder (WS42_VIDEOS) to <card>\\videos: only files that are new or have
     changed size, so the second time is quick; nothing on the card is deleted
  3. runs finish.py: channel files, the guide, the app folder, and a check that every file the
     channels name is on the card
"""
import os
import shutil
import sys

HERE = os.path.dirname(os.path.abspath(__file__))


def copy_videos(src, card):
    dst_root = os.path.join(card, "videos")
    copied = same = 0
    for dirpath, _, files in os.walk(src):
        rel = os.path.relpath(dirpath, src)
        for f in files:
            if f.endswith(".part.avi") or not f.lower().endswith((".avi", ".mp4", ".mkv")):
                continue                      # an unfinished conversion, or not a video (logs ...)
            s = os.path.join(dirpath, f)
            d = os.path.normpath(os.path.join(dst_root, rel, f))
            if os.path.exists(d) and os.path.getsize(d) == os.path.getsize(s):
                same += 1
                continue
            os.makedirs(os.path.dirname(d), exist_ok=True)
            print(f"  copying {os.path.join(rel, f) if rel != '.' else f}", flush=True)
            shutil.copy2(s, d + ".part")
            os.replace(d + ".part", d)
            copied += 1
    print(f"  {copied} copied, {same} already on the card")


def main(card):
    card = os.path.join(card, "")
    if not os.path.isdir(card):
        sys.exit(f"{card} is not there")
    videos = os.environ.get("WS42_VIDEOS", "videos")
    if not os.path.isdir(videos):
        sys.exit(f"the video folder {videos} is not there (set it in Settings)")
    for d in ("apps", "videos", "wiistation42"):
        os.makedirs(os.path.join(card, d), exist_ok=True)
    free = shutil.disk_usage(card)[2]
    need = sum(os.path.getsize(os.path.join(p, f)) for p, _, fs in os.walk(videos) for f in fs)
    print(f"card {card}: {free / 1e9:.1f} GB free; your videos: {need / 1e9:.1f} GB in all")
    print("videos:")
    copy_videos(videos, card)
    os.environ["WS42_CARD"] = card
    sys.path.insert(0, HERE)
    import finish
    finish.main()


if __name__ == "__main__":
    if len(sys.argv) != 2:
        sys.exit(__doc__)
    main(sys.argv[1])
