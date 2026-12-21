"""WiiStation 42 Studio: the planner and the channel maker in one Windows window.

  pythonw app/studio.pyw            (or double-click "WiiStation 42 Studio.bat")

Station tab:  the planner tools (planner/*.py) with buttons, their output in the window.
Channels tab: the channel maker (the wiistation42-channels repo): your games.json as a list and
              a form, the one-time setup, and Build, which makes the WAD and shows its banner.

The tools themselves do the work; this window only starts them, with the settings below
passed as environment variables (WS42_VIDEOS, WS42_FFMPEG_BIN, WS42_LATLON, ...).
Settings are kept in app/settings.json (not in the repo).
"""
import json
import os
import queue
import subprocess
import sys
import threading
import tkinter as tk
import webbrowser
from tkinter import filedialog, messagebox, ttk

from PIL import Image, ImageTk

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(HERE)
PLANNER = os.path.join(ROOT, "planner")
SETTINGS = os.path.join(HERE, "settings.json")
PY = sys.executable.replace("pythonw.exe", "python.exe")   # tools print, so not the windowless one
NAVY, PALE = "#101838", "#e8ecf6"

DEFAULTS = {
    "videos": os.path.join(ROOT, "videos"),
    "ffmpeg_bin": "",
    "latlon": "40.7808,-73.9772",
    "weather_station": "KNYC",
    "contact": "",
    "channels_repo": os.path.join(os.path.dirname(ROOT), "wiistation42-channels"),
}

SYSTEMS = ["NINTENDO GAMECUBE", "SUPER NINTENDO", "GAME BOY COLOR", "GAME BOY ADVANCE",
           "NINTENDO ENTERTAINMENT SYSTEM", "SEGA GENESIS", "MASTER SYSTEM", "GAME GEAR",
           "NINTENDO 64", "PLAYSTATION"]

# the emulators the forwarder can start, and the ROM folder each one uses (from the README)
EMULATORS = {
    "Snes9x GX": ("sd:/apps/snes9xgx/boot.dol", "usb:/snes9xgx/roms/"),
    "Visual Boy Advance GX": ("sd:/apps/vbagx/boot.dol", "usb:/vbagx/roms/"),
    "FCE Ultra GX": ("sd:/apps/fceugx/boot.dol", "usb:/fceugx/roms/"),
    "Genesis Plus GX": ("sd:/apps/genplus/boot.dol", "usb:/genplus/roms/"),
}

EXTRA_TOOLS = [
    ("Weather channel (4)", "weather.py", "Today's forecast from the US weather service (set the place in Settings)."),
    ("Controls channel (9)", "make_controls.py", "A channel that shows the buttons."),
    ("Opening", "make_open.py", "Colour bars, the wordmark and the chime when the station starts."),
    ("Station idents", "make_idents.py", "Short station clips for the breaks (needs the card)."),
    ("\"Up next\" bumpers", "make_upnext.py", "Bumpers that name the next show (needs the card)."),
]
LANGS = {"eng": "English", "en": "English", "jpn": "Japanese", "ja": "Japanese", "spa": "Spanish",
         "es": "Spanish", "fre": "French", "fra": "French", "fr": "French", "ger": "German", "deu": "German",
         "ita": "Italian", "por": "Portuguese", "kor": "Korean", "chi": "Chinese", "zho": "Chinese",
         "und": "Unknown language"}
RESERVED = {0: "the guide", 2: "the old guide", 4: "the weather", 9: "the controls"}
COMMERCIALS = "_breaks"          # the folder every station takes its commercials from
VIDEO_EXTS = ("*.mp4 *.mkv *.avi *.mov *.m4v *.wmv *.mpg *.mpeg *.ts *.webm *.flv *.vob")


def drives():
    """[(root, label, filesystem, GB, free GB)] for every drive but C:."""
    import ctypes
    k = ctypes.windll.kernel32
    out = []
    mask = k.GetLogicalDrives()
    for i in range(26):
        if not mask & (1 << i) or chr(65 + i) in "AC":
            continue
        root = chr(65 + i) + ":\\"
        name, fs = ctypes.create_unicode_buffer(261), ctypes.create_unicode_buffer(261)
        if not k.GetVolumeInformationW(root, name, 261, None, None, None, fs, 261):
            continue
        free, total = ctypes.c_ulonglong(), ctypes.c_ulonglong()
        k.GetDiskFreeSpaceExW(root, None, ctypes.byref(total), ctypes.byref(free))
        out.append((root, name.value, fs.value, total.value / 1e9, free.value / 1e9))
    return out


def slug(text):
    s = "".join(c.lower() if c.isalnum() else "_" for c in text).strip("_")
    return "_".join(p for p in s.split("_") if p) or "station"


def load_settings():
    s = dict(DEFAULTS)
    try:
        s.update(json.load(open(SETTINGS, encoding="utf-8")))
    except (OSError, ValueError):
        pass
    return s


def tool_env(s):
    env = dict(os.environ)
    env.update({"WS42_VIDEOS": s["videos"], "WS42_LATLON": s["latlon"],
                "WS42_WEATHER_STATION": s["weather_station"], "PYTHONUNBUFFERED": "1"})
    if s["ffmpeg_bin"]:
        env["WS42_FFMPEG_BIN"] = s["ffmpeg_bin"]
        env["PATH"] = s["ffmpeg_bin"] + os.pathsep + env.get("PATH", "")
    if s["contact"]:
        env["WS42_CONTACT"] = s["contact"]
    return env


def wii_card():
    """The same test as planner/server.py: apps, videos and wiistation42 on one drive."""
    for letter in "DEFGHIJKLMNOPQRSTUVWXYZ":
        root = letter + ":\\"
        if all(os.path.isdir(os.path.join(root, d)) for d in ("apps", "videos", "wiistation42")):
            return root
    return None


class Log(tk.Text):
    """The output of the running tool. Lines come from a thread through a queue."""

    def __init__(self, master):
        super().__init__(master, height=7, bg="#0b1028", fg="#d8e0f0", insertbackground="white",
                         font=("Consolas", 9), wrap="word", state="disabled")
        self.q = queue.Queue()
        self.after(100, self.poll)

    def write(self, text):
        self.q.put(text)

    def poll(self):
        try:
            while True:
                t = self.q.get_nowait()
                self.configure(state="normal")
                self.insert("end", t)
                self.see("end")
                self.configure(state="disabled")
        except queue.Empty:
            pass
        self.after(100, self.poll)


TEMPLATES = {
    "Shows take turns": "every hour gets the next show in your list, every day",
    "Same lineup every day": "your shows in blocks: each show gets a few hours in a row",
    "Movie channel": "one after another, no fixed start times, commercials between",
    "One show all day": "a marathon channel: the first show you tick, all day",
}
GRID_COLS = ("weekday", "saturday", "sunday")
OFF_AIR = "(off air)"
TV_HOURS = list(range(6, 24)) + list(range(0, 6))      # a TV day starts at 6 AM


def hour_label(h):
    return "%d %s" % (12 if h % 12 == 0 else h % 12, "AM" if h < 12 else "PM")


class ChannelEditor(tk.Toplevel):
    """One channel: name, number, a template, the shows, and a schedule grid
    (hours down, weekdays / Saturday / Sunday across) you can change hour by hour."""

    def __init__(self, studio, path=None):
        super().__init__(studio)
        self.studio, self.path = studio, path
        self.title("Channel")
        self.geometry("900x760")
        self.transient(studio)
        conf = json.load(open(path, encoding="utf-8")) if path else {}
        shows = studio.shows()

        top = ttk.Frame(self, padding=10)
        top.pack(fill="x")
        ttk.Label(top, text="Name").grid(row=0, column=0, sticky="w")
        self.name = tk.StringVar(value=conf.get("network_name", "My Channel"))
        ttk.Entry(top, textvariable=self.name, width=26).grid(row=0, column=1, sticky="w", padx=6)
        ttk.Label(top, text="Number").grid(row=0, column=2)
        taken = {n for n, _, p in studio.channels() if p != path}
        free = next(n for n in range(1, 100) if n not in taken and n not in RESERVED)
        self.number = tk.StringVar(value=str(conf.get("channel_number", free)))
        ttk.Spinbox(top, from_=1, to=99, textvariable=self.number, width=5).grid(row=0, column=3, sticky="w", padx=6)
        self.ads = tk.BooleanVar(value=not conf.get("commercial_free", False))
        ttk.Checkbutton(top, text="Commercials between programmes", variable=self.ads).grid(row=0, column=4, padx=10)
        ttk.Label(top, text="Programmes start").grid(row=1, column=0, sticky="w", pady=6)
        inc = conf.get("schedule_increment", 30)
        self.slot = tk.StringVar(value={30: "on the half hour", 60: "on the hour"}.get(inc, "one after another"))
        ttk.Combobox(top, textvariable=self.slot, state="readonly", width=22,
                     values=["on the half hour", "on the hour", "one after another"]).grid(row=1, column=1, sticky="w", padx=6)

        mid = ttk.Frame(self, padding=(10, 0))
        mid.pack(fill="both", expand=True)
        left = ttk.Frame(mid)
        left.pack(side="left", fill="y")
        ttk.Label(left, text="Shows on this channel").pack(anchor="w")
        ttk.Label(left, text="Tick the shows, then press a template.\n'In order' plays episode 1, 2, 3 ...;\n"
                  "without it, episodes are picked at random.", style="Small.TLabel").pack(anchor="w", pady=(0, 4))
        used = set()
        orders = {}
        for day in conf.get("day_templates", {}).values():
            for s in day.values():
                if s.get("tags"):
                    used.add(s["tags"])
                    orders[s["tags"]] = bool(s.get("sequence"))
        box = ttk.Frame(left)
        box.pack(anchor="w")
        self.pick, self.order = {}, {}
        for i, s in enumerate(shows):
            self.pick[s] = tk.BooleanVar(value=s in used)
            self.order[s] = tk.BooleanVar(value=orders.get(s, True))
            ttk.Checkbutton(box, text=s, variable=self.pick[s]).grid(row=i, column=0, sticky="w")
            ttk.Checkbutton(box, text="in order", variable=self.order[s]).grid(row=i, column=1, sticky="w", padx=8)
        ttk.Label(left, text="Templates").pack(anchor="w", pady=(14, 2))
        for name, about in TEMPLATES.items():
            ttk.Button(left, text=name, width=26, command=lambda n=name: self.apply(n)).pack(anchor="w", pady=1)
            ttk.Label(left, text=about, style="Small.TLabel", wraplength=230).pack(anchor="w", pady=(0, 4))

        right = ttk.Frame(mid, padding=(16, 0, 0, 0))
        right.pack(side="left", fill="both", expand=True)
        ttk.Label(right, text="The schedule: which show starts in each hour").pack(anchor="w")
        cv = tk.Canvas(right, highlightthickness=0)
        sb = ttk.Scrollbar(right, orient="vertical", command=cv.yview)
        grid = ttk.Frame(cv)
        grid.bind("<Configure>", lambda e: cv.configure(scrollregion=cv.bbox("all")))
        cv.create_window((0, 0), window=grid, anchor="nw")
        cv.configure(yscrollcommand=sb.set)
        cv.pack(side="left", fill="both", expand=True)
        sb.pack(side="right", fill="y")
        for c, head in enumerate(("", "Monday - Friday", "Saturday", "Sunday")):
            ttk.Label(grid, text=head, font=("Segoe UI", 9, "bold")).grid(row=0, column=c, padx=4, sticky="w")
        choices = [OFF_AIR] + shows
        self.cells = {}
        templ = conf.get("day_templates", {})
        days = {"weekday": templ.get(conf.get("monday", ""), {}) if isinstance(conf.get("monday"), str) else conf.get("monday", {}),
                "saturday": templ.get(conf.get("saturday", ""), {}) if isinstance(conf.get("saturday"), str) else conf.get("saturday", {}),
                "sunday": templ.get(conf.get("sunday", ""), {}) if isinstance(conf.get("sunday"), str) else conf.get("sunday", {})}
        for r, h in enumerate(TV_HOURS, start=1):
            ttk.Label(grid, text=hour_label(h)).grid(row=r, column=0, sticky="e", padx=(0, 6))
            for c, col in enumerate(GRID_COLS, start=1):
                var = tk.StringVar(value=(days[col].get(str(h)) or {}).get("tags") or OFF_AIR)
                ttk.Combobox(grid, textvariable=var, values=choices, state="readonly", width=24).grid(row=r, column=c, padx=2, pady=1)
                self.cells[(col, h)] = var

        bot = ttk.Frame(self, padding=10)
        bot.pack(fill="x")
        ttk.Button(bot, text="Save channel", command=self.save).pack(side="right")
        ttk.Button(bot, text="Cancel", command=self.destroy).pack(side="right", padx=6)
        if not path:
            for s in shows[:3]:
                self.pick[s].set(True)
            self.apply("Shows take turns")

    def ticked(self):
        return [s for s, v in self.pick.items() if v.get()]

    def apply(self, template):
        shows = self.ticked()
        if not shows:
            return messagebox.showinfo("Shows", "Tick at least one show first.", parent=self)
        for (col, h), var in self.cells.items():
            i = TV_HOURS.index(h)
            if template == "Shows take turns":
                var.set(shows[i % len(shows)])
            elif template == "Same lineup every day":
                block = max(1, len(TV_HOURS) // len(shows))
                var.set(shows[min(i // block, len(shows) - 1)])
            elif template == "Movie channel":
                var.set(shows[i % len(shows)])
            else:
                var.set(shows[0])
        if template == "Movie channel":
            self.slot.set("one after another")
        elif self.slot.get() == "one after another":
            self.slot.set("on the half hour")

    def save(self):
        name = self.name.get().strip()
        try:
            number = int(self.number.get())
        except ValueError:
            number = -1
        if not name:
            return messagebox.showerror("Name", "Give the channel a name.", parent=self)
        if number < 1 or number in RESERVED:
            return messagebox.showerror("Number", "Choose a number from 1 to 99 that is not %s." % ", ".join(
                "%d (%s)" % kv for kv in RESERVED.items()), parent=self)
        for n, other, p in self.studio.channels():
            if n == number and p != self.path:
                return messagebox.showerror("Number", "Channel %d is already %s." % (n, other), parent=self)
        templates = {}
        for col in GRID_COLS:
            day = {}
            for h in range(24):
                show = self.cells[(col, h)].get()
                if show and show != OFF_AIR:
                    slot = {"tags": show}
                    if self.order.get(show) is not None and self.order[show].get():
                        slot["sequence"] = slug(show)
                    day[str(h)] = slot
            templates[col] = day
        if not any(templates.values()):
            return messagebox.showerror("Schedule", "Every hour is off air. Choose a show for some hours.", parent=self)
        slot = {"on the half hour": 30, "on the hour": 60, "one after another": 0}[self.slot.get()]
        conf = {"network_name": name, "channel_number": number, "network_type": "standard",
                "schedule_increment": slot, "break_strategy": "end", "break_duration": 180,
                "commercial_free": not self.ads.get(), "content_dir": self.studio.s["videos"],
                "commercial_dir": COMMERCIALS, "day_templates": templates,
                "monday": "weekday", "tuesday": "weekday", "wednesday": "weekday", "thursday": "weekday",
                "friday": "weekday", "saturday": "saturday", "sunday": "sunday"}
        path = self.path or os.path.join(ROOT, "stations", slug(name) + ".json")
        if not self.path and os.path.exists(path):
            path = os.path.join(ROOT, "stations", "%s_%d.json" % (slug(name), number))
        os.makedirs(os.path.dirname(path), exist_ok=True)
        json.dump(conf, open(path, "w", encoding="utf-8"), indent=2)
        self.studio.log.write("\nchannel %d \"%s\" saved (%s)\n" % (number, name, path))
        self.studio.refresh_library()
        self.destroy()


class Studio(tk.Tk):
    def __init__(self):
        super().__init__()
        self.title("WiiStation 42 Studio")
        self.geometry("1040x900")
        self.minsize(860, 600)
        self.s = load_settings()
        self.busy = False
        self.server = None
        icon = os.path.join(ROOT, "apps", "wiistation42", "icon.png")
        if os.path.exists(icon):
            self._icon = tk.PhotoImage(file=icon)
            self.iconphoto(True, self._icon)

        style = ttk.Style(self)
        style.theme_use("clam")
        style.configure("Head.TLabel", font=("Segoe UI", 13, "bold"))
        style.configure("Small.TLabel", foreground="#555")

        head = tk.Frame(self, bg=NAVY)
        head.pack(fill="x")
        word = os.path.join(ROOT, "art", "wordmark.png")
        if os.path.exists(word):
            im = Image.open(word).convert("RGBA")
            im.thumbnail((260, 40))
            self._word = ImageTk.PhotoImage(im)
            tk.Label(head, image=self._word, bg=NAVY).pack(side="left", padx=12, pady=8)
        tk.Label(head, text="Studio", fg=PALE, bg=NAVY, font=("Segoe UI", 14)).pack(side="left")

        body = ttk.PanedWindow(self, orient="vertical")
        body.pack(fill="both", expand=True)
        self.tabs = ttk.Notebook(body)
        body.add(self.tabs, weight=5)
        self.log = Log(body)
        body.add(self.log, weight=1)

        self.station_tab()
        self.channels_tab()
        self.settings_tab()
        self.protocol("WM_DELETE_WINDOW", self.close)

    # ------------------------------------------------------------ running tools

    def run(self, args, cwd, title, done=None, extra_env=None):
        if self.busy:
            messagebox.showinfo("Busy", "Wait until the tool that is running stops.")
            return
        self.busy = True
        self.log.write("\n=== %s\n" % title)

        def work():
            code = -1
            try:
                p = subprocess.Popen([PY, "-u"] + args, cwd=cwd, env=dict(tool_env(self.s), **(extra_env or {})),
                                     stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True,
                                     encoding="utf-8", errors="replace",
                                     creationflags=subprocess.CREATE_NO_WINDOW)
                for line in p.stdout:
                    self.log.write(line)
                code = p.wait()
            except OSError as e:
                self.log.write("could not start: %s\n" % e)
            self.log.write("=== %s\n" % ("done" if code == 0 else "STOPPED WITH AN ERROR (%s)" % code))
            self.busy = False
            if done:
                self.after(0, lambda: done(code))

        threading.Thread(target=work, daemon=True).start()

    # ------------------------------------------------------------ Station tab

    def station_tab(self):
        outer = ttk.Frame(self.tabs)
        self.tabs.add(outer, text="  Station  ")
        canvas = tk.Canvas(outer, highlightthickness=0)
        bar = ttk.Scrollbar(outer, orient="vertical", command=canvas.yview)
        f = ttk.Frame(canvas, padding=14)
        f.bind("<Configure>", lambda e: canvas.configure(scrollregion=canvas.bbox("all")))
        canvas.create_window((0, 0), window=f, anchor="nw")
        canvas.configure(yscrollcommand=bar.set)
        canvas.pack(side="left", fill="both", expand=True)
        bar.pack(side="right", fill="y")
        canvas.bind_all("<MouseWheel>", lambda e: canvas.yview_scroll(-e.delta // 120, "units"))
        f.columnconfigure(0, weight=1)

        ttk.Label(f, text="Your own TV station, in four steps", style="Head.TLabel").grid(sticky="w")
        self.lib_lbl = ttk.Label(f, style="Small.TLabel")
        self.lib_lbl.grid(sticky="w", pady=(0, 8))

        # 1. a show
        s1 = ttk.LabelFrame(f, text="1.  Add a show", padding=10)
        s1.grid(sticky="ew", pady=4)
        ttk.Label(s1, text="Show name").grid(row=0, column=0, sticky="w")
        self.show_name = tk.StringVar()
        ttk.Entry(s1, textvariable=self.show_name, width=36).grid(row=0, column=1, sticky="w", padx=6)
        ttk.Button(s1, text="Choose video files...", command=lambda: self.add_videos(False)).grid(row=0, column=2)
        ttk.Button(s1, text="Choose a folder...", command=lambda: self.add_videos(True)).grid(row=0, column=3, padx=4)
        ttk.Label(s1, text="Any video files (mp4, mkv, avi ...). They are converted for the Wii into your video "
                  "folder, one folder per show. Episodes play in the order of their file names.",
                  style="Small.TLabel", wraplength=760).grid(row=1, column=0, columnspan=4, sticky="w", pady=(6, 0))

        # 2. commercials
        s2 = ttk.LabelFrame(f, text="2.  Add commercials", padding=10)
        s2.grid(sticky="ew", pady=4)
        ttk.Button(s2, text="Choose commercial files...", command=lambda: self.add_videos(False, COMMERCIALS)).grid(row=0, column=0)
        ttk.Button(s2, text="Choose a folder...", command=lambda: self.add_videos(True, COMMERCIALS)).grid(row=0, column=1, padx=4)
        ttk.Button(s2, text="Open the commercials folder", command=lambda: self.open_dir(
            os.path.join(self.s["videos"], COMMERCIALS))).grid(row=0, column=2)
        ttk.Label(s2, text="Ads, station clips, trailers: anything short. Between programmes the station plays "
                  "them at random to fill the gap until the next show starts.",
                  style="Small.TLabel", wraplength=760).grid(row=1, column=0, columnspan=3, sticky="w", pady=(6, 0))

        # 3. channels
        s3 = ttk.LabelFrame(f, text="3.  Make your channels", padding=10)
        s3.grid(sticky="ew", pady=4)
        self.ch_list = tk.Listbox(s3, height=5, width=60, exportselection=False, font=("Segoe UI", 10))
        self.ch_list.grid(row=0, column=0, rowspan=3, sticky="w")
        self.ch_list.bind("<Double-Button-1>", lambda e: self.edit_channel())
        ttk.Button(s3, text="New channel...", width=18, command=lambda: self.edit_channel(new=True)).grid(row=0, column=1, padx=8, sticky="w")
        ttk.Button(s3, text="Edit...", width=18, command=self.edit_channel).grid(row=1, column=1, padx=8, sticky="w")
        ttk.Button(s3, text="Remove", width=18, command=self.remove_channel).grid(row=2, column=1, padx=8, sticky="w")
        ttk.Label(s3, text="A channel is a schedule: for each hour of the day, which show plays. Start from a "
                  "template, then change any hour. Channel numbers 0 (guide), 4 (weather) and 9 (controls) are "
                  "kept for the station itself.", style="Small.TLabel", wraplength=760).grid(
                      row=3, column=0, columnspan=2, sticky="w", pady=(6, 0))

        # 4. the card
        s4 = ttk.LabelFrame(f, text="4.  Send it to the Wii's drive (SD card or USB hard drive)", padding=10)
        s4.grid(sticky="ew", pady=4)
        self.card_var = tk.StringVar()
        self.card_box = ttk.Combobox(s4, textvariable=self.card_var, state="readonly", width=60)
        self.card_box.grid(row=0, column=0, sticky="w")
        ttk.Button(s4, text="Look again", command=self.refresh_card).grid(row=0, column=1, padx=6)
        ttk.Button(s4, text="Send to the drive", command=self.send_to_card).grid(row=0, column=2)
        kind = ttk.Frame(s4)
        kind.grid(row=1, column=0, columnspan=3, sticky="w", pady=(6, 0))
        ttk.Label(kind, text="On the Wii, this drive is").pack(side="left")
        self.device = tk.StringVar(value="sd1")
        ttk.Radiobutton(kind, text="the SD card (front slot)", value="sd1", variable=self.device).pack(side="left", padx=6)
        ttk.Radiobutton(kind, text="a USB hard drive (back port)", value="usb1", variable=self.device).pack(side="left")
        self.card_box.bind("<<ComboboxSelected>>", lambda e: self.guess_device())
        ttk.Label(s4, text="Copies new videos, writes the channel files and the guide, and checks that every file "
                  "is there. Nothing on the drive is deleted. WiiStation 42 itself always starts from the SD card: "
                  "put boot.dol (the WiiStation 42 build) in apps/wiistation42 of this folder and it goes on the "
                  "drive with the right setting.",
                  style="Small.TLabel", wraplength=760).grid(row=2, column=0, columnspan=3, sticky="w", pady=(6, 0))

        ex = ttk.LabelFrame(f, text="Extras", padding=10)
        ex.grid(sticky="ew", pady=4)
        for i, (label, script, about) in enumerate(EXTRA_TOOLS):
            ttk.Button(ex, text=label, width=26,
                       command=lambda sc=script, la=label: self.run([os.path.join(PLANNER, sc)], PLANNER, la)
                       ).grid(row=i, column=0, sticky="w", pady=1)
            ttk.Label(ex, text=about, style="Small.TLabel").grid(row=i, column=1, sticky="w", padx=10)

        self.refresh_library()
        self.refresh_card()

    # --- library
    def shows(self):
        v = self.s["videos"]
        if not os.path.isdir(v):
            return []
        return sorted(d for d in os.listdir(v) if os.path.isdir(os.path.join(v, d)) and not d.startswith("_"))

    def count(self, folder):
        if not os.path.isdir(folder):
            return 0
        return sum(1 for p, _, fs in os.walk(folder) for x in fs if x.lower().endswith((".avi", ".mp4", ".mkv"))
                   and not x.endswith(".part.avi"))

    def refresh_library(self):
        v = self.s["videos"]
        names = self.shows()
        self.lib_lbl.configure(text="Video folder: %s   -   %d shows (%s), %d commercials" % (
            v, len(names), ", ".join(names[:6]) + (" ..." if len(names) > 6 else ""),
            self.count(os.path.join(v, COMMERCIALS))))
        self.ch_list.delete(0, "end")
        for number, name, _ in self.channels():
            self.ch_list.insert("end", "  %2d   %s" % (number, name))
        if not self.ch_list.size():
            self.ch_list.insert("end", "  (no channels yet: press New channel)")

    def add_videos(self, folder, target=None, paths=None):
        if target is None:
            target = self.show_name.get().strip()
            if not target or any(c in target for c in '\\/:*?"<>|') or target.startswith("_"):
                messagebox.showerror("Show name", "Type the show's name first (no \\ / : * ? \" < > |).")
                return
        if paths:
            pass                              # given on the command line (--add-show)
        elif folder:
            p = filedialog.askdirectory(title="Folder with the videos")
            paths = [p] if p else []
        else:
            paths = list(filedialog.askopenfilenames(title="Video files", filetypes=[("Videos", VIDEO_EXTS), ("All", "*.*")]))
        if not paths:
            return
        out = os.path.join(self.s["videos"], target)
        choice = self.choose_tracks(paths, target)
        if choice is None:
            return                            # Cancel in the track chooser
        self.run([os.path.join(PLANNER, "convert.py")] + choice + [out] + paths, PLANNER,
                 "convert into %s (this can take a while: about real time / 5 on a fast PC)" % out,
                 lambda c: self.refresh_library())

    def choose_tracks(self, paths, show):
        """Reads the first video's audio and subtitle tracks and lets you choose: the dub or the
        original audio, and which subtitles to burn into the picture (or none). Returns the
        convert.py options, [] when the file has nothing to choose, or None for Cancel."""
        sys.path.insert(0, PLANNER)
        import convert
        first = next(convert.sources(paths), None)
        if not first:
            return []
        audio, subs = convert.list_tracks(first)
        text_subs = [s for s in subs if s[2] in convert.TEXT_SUBS]
        if len(audio) <= 1 and not text_subs:
            return []
        name = lambda lang, title: "%s%s" % (LANGS.get(lang, lang), "  -  " + title if title else "")
        a_items = [(lang, name(lang, title)) for lang, title in audio]
        s_items = [("auto", "Automatic: English subtitles only if the audio is not English"),
                   ("none", "None: no subtitles")] + \
                  [((lang, title), name(lang, title)) for lang, title, _ in text_subs]
        dlg = tk.Toplevel(self)
        dlg.title("Audio and subtitles")
        dlg.transient(self)
        dlg.grab_set()
        fr = ttk.Frame(dlg, padding=14)
        fr.pack(fill="both")
        ttk.Label(fr, text=show, style="Head.TLabel").grid(row=0, column=0, columnspan=2, sticky="w")
        ttk.Label(fr, text="Tracks in %s (the same choice is used for every episode):" % os.path.basename(first),
                  style="Small.TLabel", wraplength=560).grid(row=1, column=0, columnspan=2, sticky="w", pady=(0, 10))
        ttk.Label(fr, text="Audio (dub or original)").grid(row=2, column=0, sticky="w")
        av = tk.StringVar(value=next((n for l, n in a_items if l in ("eng", "en")), a_items[0][1] if a_items else ""))
        ttk.Combobox(fr, textvariable=av, values=[n for _, n in a_items], state="readonly", width=60).grid(row=2, column=1, pady=4)
        ttk.Label(fr, text="Subtitles (burned into the picture)").grid(row=3, column=0, sticky="w")
        sv = tk.StringVar(value=s_items[0][1])
        ttk.Combobox(fr, textvariable=sv, values=[n for _, n in s_items], state="readonly", width=60).grid(row=3, column=1, pady=4)
        keep = tk.BooleanVar(value=len(a_items) > 1)
        if len(a_items) > 1:
            ttk.Checkbutton(fr, text="Keep every audio track, so I can switch dub / original on the Wii "
                            "(START menu: Switch audio)", variable=keep).grid(row=4, column=0, columnspan=2,
                                                                              sticky="w", pady=(8, 0))
        ttk.Label(fr, text="The audio chosen above plays first. Subtitles cannot be turned on and off on the "
                  "Wii, so they become part of the picture; to change that later, add the show again.",
                  style="Small.TLabel", wraplength=560).grid(row=5, column=0, columnspan=2, sticky="w", pady=(8, 0))
        result = {"v": None}

        def ok():
            opts = []
            alang = next((l for l, n in a_items if n == av.get()), None)
            if alang:
                opts += ["--audio", alang]
            key = next((k for k, n in s_items if n == sv.get()), "auto")
            if key in ("auto", "none"):
                opts += ["--subs", key]
            else:
                opts += ["--subs", key[0]] + (["--subs-title", key[1]] if key[1] else [])
            if keep.get() and len(a_items) > 1:
                opts.append("--all-audio")
            result["v"] = opts
            dlg.destroy()
        row = ttk.Frame(fr)
        row.grid(row=6, column=0, columnspan=2, sticky="e", pady=(12, 0))
        ttk.Button(row, text="Cancel", command=dlg.destroy).pack(side="right")
        ttk.Button(row, text="Convert", command=ok).pack(side="right", padx=6)
        self.wait_window(dlg)
        return result["v"]

    # --- channels (station files)
    def station_files(self):
        import glob
        return [p for p in glob.glob(os.path.join(ROOT, "stations", "*.json"))
                if os.path.basename(p) != "example.json"]

    def channels(self):
        """[(number, name, path)] of the saved channels, by number."""
        out = []
        for p in self.station_files():
            try:
                c = json.load(open(p, encoding="utf-8"))
                out.append((int(c.get("channel_number", 0)), c.get("network_name", "?"), p))
            except (OSError, ValueError):
                pass
        return sorted(out)

    def edit_channel(self, new=False):
        if not self.shows():
            return messagebox.showinfo("Shows first", "Add at least one show first (step 1).")
        path = None
        if not new:
            sel = self.ch_list.curselection()
            if not sel:
                return messagebox.showinfo("Edit", "Choose a channel in the list, or press New channel.")
            path = self.channels()[sel[0]][2]
        ChannelEditor(self, path)

    def remove_channel(self):
        sel = self.ch_list.curselection()
        if not sel:
            return
        number, name, path = self.channels()[sel[0]]
        if messagebox.askyesno("Remove", "Remove channel %d, %s?\n(Its videos stay. The file goes to "
                               "stations/removed so you can get it back.)" % (number, name)):
            gone = os.path.join(ROOT, "stations", "removed")
            os.makedirs(gone, exist_ok=True)
            os.replace(path, os.path.join(gone, os.path.basename(path)))
            self.refresh_library()

    # --- the card
    def refresh_card(self):
        items, self.card_roots = [], []
        found = wii_card()
        for root, label, fs, gb, free in drives():
            note = ""
            if fs.upper() != "FAT32":
                note = "  (%s: the Wii cannot read it)" % fs
            elif os.path.isdir(os.path.join(root, "DCIM")):
                note = "  (has DCIM: a CAMERA card?)"
            elif os.path.isdir(os.path.join(root, "apps")):
                note = "  (has apps: a Wii card)"
            items.append("%s  %s  %s  %.0f GB, %.0f GB free%s" % (root, label or "(no name)", fs, gb, free, note))
            self.card_roots.append(root)
        self.card_box.configure(values=items)
        if found in self.card_roots:
            self.card_box.current(self.card_roots.index(found))
            self.guess_device()
        elif not items:
            self.card_var.set("No drives found. Put the SD card in the reader, then press Look again.")
        else:
            self.card_var.set("Choose the Wii's SD card (FAT32) in this list")

    def guess_device(self):
        """A drive bigger than any SD card the Wii takes is a USB hard drive."""
        i = self.card_box.current()
        if 0 <= i < len(self.card_roots):
            gb = next((d[3] for d in drives() if d[0] == self.card_roots[i]), 0)
            self.device.set("usb1" if gb > 300 else "sd1")

    def send_to_card(self):
        i = self.card_box.current()
        if i < 0:
            return messagebox.showerror("Card", "Choose the Wii's SD card in the list.")
        root, text = self.card_roots[i], self.card_box.get()
        if "cannot read it" in text:
            return messagebox.showerror("Card", "%s is not FAT32, and the Wii can only read FAT32 SD cards. "
                                        "Choose the Wii's card, or format a card as FAT32 first." % root)
        if "DCIM" in text and not messagebox.askyesno("Card", "%s has a DCIM folder, like a camera card. "
                                                      "Use it anyway?" % root):
            return
        if not self.station_files():
            return messagebox.showerror("Channels", "Make a channel first (step 3).")
        where = {"sd1": "the SD card", "usb1": "a USB hard drive"}[self.device.get()]
        if not messagebox.askyesno("Send", "Send your station to %s (on the Wii: %s)?\n\nIt adds the folders apps, "
                                   "videos and wiistation42 and copies new videos. Nothing is deleted." % (root, where)):
            return
        self.run([os.path.join(PLANNER, "send_to_card.py"), root], PLANNER, "send to " + root,
                 lambda c: self.refresh_card(), extra_env={"WS42_WII_DEVICE": self.device.get()})

    def open_builder(self):
        if self.server is None or self.server.poll() is not None:
            self.server = subprocess.Popen([PY, os.path.join(PLANNER, "server.py")], cwd=PLANNER,
                                           env=tool_env(self.s), creationflags=subprocess.CREATE_NO_WINDOW)
            self.log.write("\nweek builder started on http://localhost:4242 (it stops when Studio closes)\n")
            self.after(1200, lambda: webbrowser.open("http://localhost:4242"))
        else:
            webbrowser.open("http://localhost:4242")

    # ------------------------------------------------------------ Channels tab

    def maker(self, *p):
        return os.path.join(self.s["channels_repo"], *p)

    def games_path(self):
        return self.maker("games.json")

    def load_games(self):
        p = self.games_path()
        if not os.path.exists(p):
            return {}
        return json.load(open(p, encoding="utf-8"))

    def channels_tab(self):
        f = ttk.Frame(self.tabs, padding=10)
        self.tabs.add(f, text="  Channels  ")

        left = ttk.Frame(f)
        left.pack(side="left", fill="y")
        ttk.Label(left, text="Wii Menu channels", style="Head.TLabel").pack(anchor="w")
        self.glist = tk.Listbox(left, width=34, height=12, exportselection=False, font=("Segoe UI", 10))
        self.glist.pack(fill="y", expand=True, pady=6)
        self.glist.bind("<<ListboxSelect>>", lambda e: self.show_game())
        row = ttk.Frame(left)
        row.pack(fill="x")
        ttk.Button(row, text="New", command=self.new_game).pack(side="left")
        ttk.Button(row, text="Remove", command=self.remove_game).pack(side="left", padx=4)
        self.setup_lbl = ttk.Label(left, style="Small.TLabel", wraplength=250, justify="left")
        self.setup_lbl.pack(anchor="w", pady=(12, 4))
        ttk.Button(left, text="Set up the donor banner...", command=self.setup_donor).pack(fill="x")
        ttk.Button(left, text="Set up the base files...", command=self.setup_base).pack(fill="x", pady=4)
        ttk.Button(left, text="Open the finished WADs", command=lambda: self.open_dir(self.maker("out"))).pack(fill="x")

        right = ttk.Frame(f, padding=(16, 0, 0, 0))
        right.pack(side="left", fill="both", expand=True)
        self.v = {}
        form = ttk.Frame(right)
        form.pack(fill="x")

        def field(r, label, key, width=40, values=None):
            ttk.Label(form, text=label).grid(row=r, column=0, sticky="w", pady=2)
            var = tk.StringVar()
            w = (ttk.Combobox(form, textvariable=var, values=values, width=width - 3) if values
                 else ttk.Entry(form, textvariable=var, width=width))
            w.grid(row=r, column=1, sticky="w", pady=2)
            self.v[key] = var
            return w

        field(0, "Short name (empty = from the title)", "key", 20)
        field(1, "Channel ID (empty = one is chosen)", "id", 8)
        field(2, "Title", "title")
        field(3, "Longer title on the banner", "vc_title")
        field(4, "Console", "system", values=SYSTEMS)
        field(5, "Year / players / ESRB", "year", 8)
        self.v["players"], self.v["esrb"] = tk.StringVar(), tk.StringVar()
        ttk.Entry(form, textvariable=self.v["players"], width=6).grid(row=5, column=1, padx=(80, 0), sticky="w")
        ttk.Combobox(form, textvariable=self.v["esrb"], values=["", "Everyone", "Teen", "Mature"],
                     width=10).grid(row=5, column=1, padx=(140, 0), sticky="w")
        field(6, "Starts with", "kind", values=["nintendont", "emu"]).bind(
            "<<ComboboxSelected>>", lambda e: self.kind_changed())

        self.kind_box = ttk.Frame(right)
        self.kind_box.pack(fill="x", pady=6)
        g = self.gc_box = ttk.LabelFrame(self.kind_box, text="GameCube (Nintendont, game on the USB drive)", padding=8)
        for r, (label, key) in enumerate((("Game path on the drive", "gamepath"), ("Disc ID (6)", "id6"))):
            ttk.Label(g, text=label).grid(row=r, column=0, sticky="w")
            self.v[key] = tk.StringVar()
            ttk.Entry(g, textvariable=self.v[key], width=52).grid(row=r, column=1, sticky="w", pady=2)
        self.v["memcard"] = tk.BooleanVar(value=True)
        self.v["own_card"] = tk.BooleanVar(value=False)
        ttk.Checkbutton(g, text="Memory card on the drive (251 blocks)", variable=self.v["memcard"]).grid(row=2, column=1, sticky="w")
        ttk.Checkbutton(g, text="Its own card file (a mod with the same disc ID)", variable=self.v["own_card"]).grid(row=3, column=1, sticky="w")
        e = self.emu_box = ttk.LabelFrame(self.kind_box, text="Emulator (program on the SD card)", padding=8)
        ttk.Label(e, text="Emulator").grid(row=0, column=0, sticky="w")
        self.v["emulator"] = tk.StringVar()
        cb = ttk.Combobox(e, textvariable=self.v["emulator"], values=list(EMULATORS), width=30)
        cb.grid(row=0, column=1, sticky="w")
        cb.bind("<<ComboboxSelected>>", lambda ev: self.emulator_changed())
        for r, (label, key) in enumerate((("Program", "dol"), ("ROM folder", "romdir"),
                                          ("ROM file name (no extension)", "rom")), start=1):
            ttk.Label(e, text=label).grid(row=r, column=0, sticky="w")
            self.v[key] = tk.StringVar()
            ttk.Entry(e, textvariable=self.v[key], width=52).grid(row=r, column=1, sticky="w", pady=2)

        pic = ttk.Frame(right)
        pic.pack(fill="x", pady=4)
        ttk.Button(pic, text="Title screen picture...", command=self.pick_shot).pack(side="left")
        self.shot_lbl = ttk.Label(pic, style="Small.TLabel")
        self.shot_lbl.pack(side="left", padx=8)
        self.v["title_screen"] = tk.StringVar()

        act = ttk.Frame(right)
        act.pack(fill="x", pady=6)
        ttk.Button(act, text="Save", command=self.save_game).pack(side="left")
        ttk.Button(act, text="Save and build the channel", command=self.build_game).pack(side="left", padx=6)

        self.preview = ttk.Frame(right)
        self.preview.pack(fill="x", pady=6)
        self.prev_imgs = []
        self.reload_games()
        self.kind_changed()

    def setup_state(self):
        donor = os.path.exists(self.maker("donor", "sound.bin"))
        base = os.path.exists(self.maker("base", "base.tmd"))
        sharpii = os.path.exists(self.maker("tools", "Sharpii.exe")) or bool(os.environ.get("WS42_SHARPII"))
        nincfg = os.path.exists(self.maker("nincfg.bin"))
        mark = lambda ok: "OK" if ok else "MISSING"
        self.setup_lbl.configure(text="Setup:  donor banner %s,  base files %s,  Sharpii %s,  nincfg.bin %s "
                                 "(GameCube only)" % (mark(donor), mark(base), mark(sharpii), mark(nincfg)))

    def reload_games(self, select=None):
        self.games = self.load_games()
        self.glist.delete(0, "end")
        self.keys = list(self.games)
        for k in self.keys:
            self.glist.insert("end", "%s   %s" % (self.games[k].get("id", "????"), self.games[k].get("title", k)))
        if select in self.keys:
            i = self.keys.index(select)
            self.glist.selection_set(i)
            self.glist.see(i)
            self.show_game()
        self.setup_state()

    def kind_changed(self):
        self.gc_box.pack_forget()
        self.emu_box.pack_forget()
        (self.gc_box if self.v["kind"].get() == "nintendont" else self.emu_box).pack(fill="x")

    def emulator_changed(self):
        dol, romdir = EMULATORS[self.v["emulator"].get()]
        self.v["dol"].set(dol)
        self.v["romdir"].set(romdir)

    def clear_form(self):
        for k, var in self.v.items():
            var.set(False if isinstance(var, tk.BooleanVar) else "")
        self.v["memcard"].set(True)

    def show_game(self):
        sel = self.glist.curselection()
        if not sel:
            return
        key = self.keys[sel[0]]
        g = self.games[key]
        self.clear_form()
        self.v["key"].set(key)
        for k in ("id", "title", "vc_title", "system", "year", "players", "esrb", "kind",
                  "gamepath", "id6", "dol", "title_screen"):
            self.v[k].set(str(g.get(k, "")))
        self.v["memcard"].set(g.get("memcard_blocks_code") is not None)
        self.v["own_card"].set(bool(g.get("own_card")))
        args = g.get("args") or []
        if len(args) >= 3:
            self.v["romdir"].set(args[1])
            self.v["rom"].set(args[2])
        for name, (dol, _) in EMULATORS.items():
            if g.get("dol") == dol:
                self.v["emulator"].set(name)
        self.kind_changed()
        self.show_shot(key)
        self.show_preview(key)

    def shot_path(self, key):
        t = self.v["title_screen"].get()
        if t:
            return t if os.path.isabs(t) else self.maker(t)
        return self.maker("art", "titles", key + ".png")

    def show_shot(self, key):
        p = self.shot_path(key) if key else ""
        self.shot_lbl.configure(text=p if p and os.path.exists(p) else "no title screen picture yet")

    def pick_shot(self):
        p = filedialog.askopenfilename(title="Title screen picture", filetypes=[("Pictures", "*.png *.jpg *.jpeg *.bmp")])
        if p:
            self.v["title_screen"].set(p)
            self.show_shot(self.v["key"].get())

    def new_game(self):
        self.glist.selection_clear(0, "end")
        self.clear_form()
        self.v["kind"].set("nintendont")
        self.v["system"].set("NINTENDO GAMECUBE")
        self.kind_changed()
        self.show_shot("")
        for w in self.preview.winfo_children():
            w.destroy()

    def form_entry(self):
        """The form as a games.json entry, or None (with a message) when something is wrong."""
        v = {k: (var.get().strip() if isinstance(var.get(), str) else var.get()) for k, var in self.v.items()}
        if not v["key"] and v["title"]:
            v["key"] = slug(v["title"])
            self.v["key"].set(v["key"])
        if not v["id"]:
            v["id"] = self.free_id(v["key"])
            self.v["id"].set(v["id"])
        key, cid = v["key"], v["id"].upper()
        if not key or not key.replace("_", "").isalnum():
            messagebox.showerror("Key", "The key is a short name of letters, digits and _ (for example pikmin).")
            return None
        if len(cid) != 4 or not cid.isalnum() or not cid.isascii():
            messagebox.showerror("Channel ID", "The channel ID is exactly 4 letters or digits, and different for "
                                 "each channel on your Wii.")
            return None
        for k2, g2 in self.games.items():
            if k2 != key and g2.get("id") == cid:
                messagebox.showerror("Channel ID", "%s already uses the ID %s." % (g2.get("title", k2), cid))
                return None
        if not v["title"]:
            messagebox.showerror("Title", "Give the channel a title.")
            return None
        g = dict(self.games.get(key, {}))
        g.update({"id": cid, "title": v["title"], "system": v["system"] or "SUPER NINTENDO", "kind": v["kind"]})
        for k in ("vc_title", "title_screen", "esrb"):
            if v[k]:
                g[k] = v[k]
            else:
                g.pop(k, None)
        g["year"] = int(v["year"]) if v["year"].isdigit() else v["year"]
        g["players"] = int(v["players"]) if v["players"].isdigit() else v["players"]
        if v["kind"] == "nintendont":
            if not v["gamepath"] or len(v["id6"]) != 6:
                messagebox.showerror("GameCube", "Give the game path on the drive and the 6-letter disc ID.")
                return None
            g.update({"dol": "usb:/apps/nintendont/boot.dol", "gamepath": v["gamepath"], "id6": v["id6"].upper()})
            g.pop("args", None)
            if v["memcard"]:
                g["memcard_blocks_code"] = g.get("memcard_blocks_code", 2)
            else:
                g.pop("memcard_blocks_code", None)
            if v["own_card"]:
                g["own_card"] = True
            else:
                g.pop("own_card", None)
        else:
            if not (v["dol"] and v["romdir"] and v["rom"]):
                messagebox.showerror("Emulator", "Choose the emulator and give the ROM folder and file name.")
                return None
            g.update({"dol": v["dol"], "args": [v["dol"], v["romdir"], v["rom"]]})
            for k in ("gamepath", "id6", "memcard_blocks_code", "own_card"):
                g.pop(k, None)
        return key, g

    def free_id(self, key):
        """A 4-letter channel ID that no channel in the list uses: W + 3 letters of the name."""
        used = {g.get("id") for k, g in self.games.items() if k != key}
        base = "".join(c for c in key.upper() if c.isalnum())[:3].ljust(3, "X")
        cand = "W" + base
        n = 0
        while cand in used:
            n += 1
            cand = "W" + base[:2] + "0123456789ABCDEFGHIJKLMNOPQRSTUVWXYZ"[n % 36]
        return cand

    def save_game(self, then=None):
        r = self.form_entry()
        if not r:
            return False
        key, g = r
        games = self.load_games()
        games[key] = g
        p = self.games_path()
        if os.path.exists(p):
            os.replace(p, p + ".bak")      # one step back, if a save goes wrong
        json.dump(games, open(p, "w", encoding="utf-8"), indent=2, ensure_ascii=False)
        self.log.write("\nsaved %s in %s\n" % (key, p))
        self.reload_games(select=key)
        return True

    def remove_game(self):
        sel = self.glist.curselection()
        if not sel:
            return
        key = self.keys[sel[0]]
        if not messagebox.askyesno("Remove", "Remove %s from games.json?\n(The WAD you already made stays.)"
                                   % self.games[key].get("title", key)):
            return
        games = self.load_games()
        games.pop(key, None)
        p = self.games_path()
        os.replace(p, p + ".bak")
        json.dump(games, open(p, "w", encoding="utf-8"), indent=2, ensure_ascii=False)
        self.reload_games()
        self.new_game()

    def build_game(self):
        if not self.save_game():
            return
        key = self.v["key"].get().strip()
        self.run([self.maker("tools", "makechannel.py"), key], self.s["channels_repo"],
                 "build the channel " + key, lambda code: self.show_preview(key))

    def show_preview(self, key):
        for w in self.preview.winfo_children():
            w.destroy()
        self.prev_imgs = []
        found = False
        for part, size in (("vcpic", (256, 192)), ("iconpic", (128, 96)), ("logo", (112, 32))):
            p = self.maker("out", "vc_%s_%s.png" % (key, part))
            if os.path.exists(p):
                im = Image.open(p).convert("RGB")
                im.thumbnail(size)
                ph = ImageTk.PhotoImage(im)
                self.prev_imgs.append(ph)
                tk.Label(self.preview, image=ph, bd=1, relief="solid").pack(side="left", padx=4, anchor="n")
                found = True
        if found:
            ttk.Label(self.preview, text="Banner picture, tile picture and console logo of the last build.",
                      style="Small.TLabel", wraplength=160).pack(side="left", padx=6, anchor="n")

    def setup_donor(self):
        messagebox.showinfo("Donor banner", "Choose the CONTENT folder of an SNES Virtual Console channel that you "
                            "own, from a Dolphin NAND or from tools/nandextract.py: "
                            "Wii/title/00010001/<id>/content.\n\nOr choose the decrypted 00000000.app on the next "
                            "screen by pressing Cancel there.")
        p = filedialog.askdirectory(title="The content folder of your SNES VC channel")
        if not p:
            p = filedialog.askopenfilename(title="Or the decrypted banner (.app)", filetypes=[("Banner", "*.app")])
        if p:
            self.run([self.maker("tools", "setup_donor.py"), p], self.s["channels_repo"], "set up the donor banner",
                     lambda c: self.setup_state())

    def setup_base(self):
        p = filedialog.askopenfilename(title="Any channel WAD you already have", filetypes=[("WAD", "*.wad")])
        if p:
            self.run([self.maker("tools", "setup_base.py"), p], self.s["channels_repo"], "set up the base files",
                     lambda c: self.setup_state())

    def open_dir(self, p):
        os.makedirs(p, exist_ok=True)
        os.startfile(p)

    # ------------------------------------------------------------ Settings tab

    def settings_tab(self):
        f = ttk.Frame(self.tabs, padding=14)
        self.tabs.add(f, text="  Settings  ")
        self.sv = {}
        rows = [("Video folder (one folder per show)", "videos", "dir"),
                ("FFmpeg folder (empty = the WinGet one)", "ffmpeg_bin", "dir"),
                ("Channel maker folder (wiistation42-channels)", "channels_repo", "dir"),
                ("Weather place (latitude,longitude)", "latlon", None),
                ("Weather station near it", "weather_station", None),
                ("Your contact for the weather service (e-mail or site)", "contact", None)]
        for r, (label, key, kind) in enumerate(rows):
            ttk.Label(f, text=label).grid(row=r, column=0, sticky="w", pady=4)
            var = tk.StringVar(value=self.s.get(key, ""))
            ttk.Entry(f, textvariable=var, width=60).grid(row=r, column=1, sticky="w")
            if kind == "dir":
                ttk.Button(f, text="...", width=3,
                           command=lambda vv=var: vv.set(filedialog.askdirectory() or vv.get())).grid(row=r, column=2)
            self.sv[key] = var
        ttk.Button(f, text="Save settings", command=self.save_settings).grid(row=len(rows), column=1, sticky="w", pady=10)

    def save_settings(self):
        for k, var in self.sv.items():
            self.s[k] = var.get().strip()
        json.dump(self.s, open(SETTINGS, "w", encoding="utf-8"), indent=2)
        self.log.write("\nsettings saved\n")
        self.reload_games()
        self.refresh_library()

    def close(self):
        if self.server is not None and self.server.poll() is None:
            self.server.terminate()
        self.destroy()


if __name__ == "__main__":
    app = Studio()
    if "--tab" in sys.argv:            # open on a tab: --tab station | channels | settings
        want = sys.argv[sys.argv.index("--tab") + 1].lower()
        for i in range(app.tabs.index("end")):
            if app.tabs.tab(i, "text").strip().lower() == want:
                app.tabs.select(i)
    if "--add-show" in sys.argv:       # --add-show "Name" <folder or file>: step 1 without the dialogs
        i = sys.argv.index("--add-show")
        app.show_name.set(sys.argv[i + 1])
        app.after(400, lambda: app.add_videos(True, paths=[sys.argv[i + 2]]))
    if "--new-channel" in sys.argv:    # opens the channel editor at once (also for screenshots)
        app.after(400, lambda: app.edit_channel(new=True))
    app.mainloop()
