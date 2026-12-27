"""Media playback is read-only. Changes require an explicit save in the editor."""

import queue
import threading
import time
import tkinter as tk
import zlib
from tkinter import ttk

from PIL import Image, ImageOps, ImageTk
from preview_media import FRAME_SIZE, MotionSource, clips_for, get_actions, get_visuals
from voice_editor import VoiceEditor
from voice_player import VoicePlayer

DARK = "#101924"


class Stage:
    """All Tk operations stay on the main thread. Stale workers have their own queues."""

    def __init__(self, app, parent):
        self.frame = tk.Frame(parent, bg="white", padx=13, pady=12)
        self.source = MotionSource()
        self.job = None
        self.cancel = threading.Event()
        self.pack = None
        self.frames = []
        self.original = None
        self.image = None
        self.paused = False
        self.position = 0
        self.entries = []
        self.title = app.label(self.frame, "皮肤预览", 13, True)
        self.title.pack(fill="x", pady=(0, 10))
        self.picker = pick = tk.Frame(self.frame, bg="white")
        pick.pack(fill="x")
        self.kind = ttk.Combobox(pick, width=6, state="readonly", values=["动作", "图片"])
        self.kind.pack(side="left", padx=(0, 6))
        self.kind.bind("<<ComboboxSelected>>", lambda e: self.pick_type(self.kind.current()))
        self.choices = ttk.Combobox(pick, state="readonly", width=12, height=16)
        self.choices.pack(fill="x", expand=True, side="left")
        self.choices.bind("<<ComboboxSelected>>", lambda e: self.start())
        bar = tk.Frame(self.frame, bg="white")
        bar.pack(side="bottom", fill="x", pady=(10, 0))
        self.toggle = ttk.Button(bar, text="暂停", width=5, command=self.pause)
        self.toggle.pack(side="left")
        self.seek = ttk.Scale(bar, from_=0, to=1, command=self.scrub)
        self.seek.pack(side="left", fill="x", expand=True, padx=9)
        self.count = app.label(bar, "", 9)
        self.count.pack(side="right")
        self.message = app.label(self.frame, "", 9)
        self.message.pack(side="bottom", fill="x", pady=(8, 0))
        self.canvas = tk.Canvas(self.frame, width=100, height=160, bg=DARK, highlightthickness=0)
        self.canvas.pack(fill="both", expand=True, pady=(10, 0))
        self.canvas.bind("<Configure>", lambda e: self.draw())
        self.canvas.bind("<Button-1>", lambda e: self.pause())

    def stop(self, release=True):
        self.cancel.set()
        if self.job is not None:
            self.frame.after_cancel(self.job)
            self.job = None
        self.frames = []
        self.position = 0
        self.original = self.image = None
        self.canvas.delete("all")
        self.count.configure(text="")
        self.message.configure(text="")
        self.seek.configure(value=0, state="disabled")
        self.toggle.configure(state="disabled", text="暂停")
        if release:
            self.source.release()
            self.pack = None

    def load(self, pack):
        self.stop()
        self.pack = pack
        self.title.configure(text=pack.state["pack"]["name"])
        notice = ""
        try:
            self.entries = get_actions(pack)
        except Exception as e:
            self.entries = []
            notice = "动作清单异常 · " + str(e)[:35]
        self.groups = [self.entries, get_visuals(pack)]
        self.pick_type(0 if self.entries else 1)
        if notice:
            self.message.configure(text=notice)

    def pick_type(self, kind):
        if not self.groups[kind] and self.groups[1 - kind]:
            kind = 1 - kind
        self.kind.current(kind)
        self.kind.configure(state="readonly" if all(self.groups) else "disabled")
        self.entries = self.groups[kind]
        notice = ""
        self.choices.configure(values=[x[0] for x in self.entries])
        if self.entries:
            self.choices.current(0)
            self.start()
        else:
            self.choices.set("")
            notice = "无可预览的图片或动作"
        if notice:
            self.message.configure(text=notice)

    def start(self):
        self.stop(release=False)
        if self.choices.current() < 0:
            return
        _, kind, value = self.entries[self.choices.current()]
        if kind == "image":
            try:
                with Image.open(value) as im:
                    info = f"{im.width} × {im.height}    ·    {value.name}"
                    im.thumbnail((1024, 1024), Image.Resampling.LANCZOS)
                    self.original = im.convert("RGBA")
                self.message.configure(text=info)
                self.draw()
            except (ValueError, OSError) as exc:
                self.message.configure(text="图片不可用 · " + str(exc)[:36])
            return
        self.paused = False
        self.message.configure(text="正在读取动作…")
        self.cancel = cancel = threading.Event()
        self.inbox = inbox = queue.SimpleQueue()
        self.finished = False
        pack = self.pack
        placement = getattr(self, "placement", None)

        def work():
            try:
                for item in self.source.frames(pack, value, cancel, placement):
                    if cancel.is_set():
                        break
                    # Keep long HD loops compressed, including frames waiting for Tk.
                    inbox.put((item[0], zlib.compress(item[1], 1), *item[2:]))
            except Exception as exc:
                inbox.put("内存不足，请关闭占用大量内存的程序后重试。" if isinstance(exc, MemoryError) else str(exc) or type(exc).__name__)
            finally:
                inbox.put(None)

        threading.Thread(target=work, daemon=True).start()
        self.job = self.frame.after(25, self.tick)

    def frame_image(self, mode="RGB"):
        return Image.frombytes(mode, (FRAME_SIZE, FRAME_SIZE), zlib.decompress(self.frames[self.position]))

    def tick(self):
        self.job = None
        while not self.inbox.empty():
            item = self.inbox.get_nowait()
            if item is None:
                self.finished = True
                break
            if isinstance(item, str):
                self.message.configure(text=item[:42])
                self.toggle.configure(state="disabled")
                return
            if len(item) == 3:
                self.geometry = item[2]
            self.step, raw = item[:2]
            self.frames.append(raw)
            if len(self.frames) == 1:
                self.origin = time.monotonic()
                self.message.configure(
                    text=getattr(self, "hint", "原包动作    ·    点击画面可暂停")
                )
                self.toggle.configure(state="normal")
                self.draw()
        if self.frames:
            if self.finished:
                self.seek.configure(to=max(1, len(self.frames) - 1), state="normal")
            if not self.paused:
                idx = int((time.monotonic() - self.origin) / self.step)
                idx = idx % len(self.frames) if self.finished else min(idx, len(self.frames) - 1)
                if idx != self.position:
                    self.position = idx
                    self.draw()
            self.seek.configure(value=self.position)
            self.count.configure(
                text=f"{self.position * self.step:.1f} / {len(self.frames) * self.step:.1f} s"
            )
        if not self.finished or (not self.paused and len(self.frames) > 1):
            self.job = self.frame.after(22, self.tick)

    def pause(self):
        if not self.frames:
            return
        self.paused = not self.paused
        self.toggle.configure(text="继续" if self.paused else "暂停")
        if not self.paused:
            self.origin = time.monotonic() - self.position * self.step
            if self.job is None:
                self.tick()

    def scrub(self, value):
        if self.frames and self.finished:
            self.position = min(len(self.frames) - 1, round(float(value)))
            self.origin = time.monotonic() - self.position * self.step
            self.count.configure(
                text=f"{self.position * self.step:.1f} / {len(self.frames) * self.step:.1f} s"
            )
            self.draw()

    def draw(self):
        w, h = self.canvas.winfo_width(), self.canvas.winfo_height()
        if min(w, h) < 4:
            return
        if self.original:
            image = ImageOps.contain(self.original, (w - 2, h - 2), Image.Resampling.LANCZOS)
        elif self.frames:
            image = self.frame_image()
            side = min(w, h)
            if side != FRAME_SIZE:
                image = image.resize((side, side), Image.Resampling.LANCZOS)
        else:
            return
        self.image = ImageTk.PhotoImage(image)
        self.canvas.delete("all")
        self.canvas.create_image(w // 2, h // 2, image=self.image)


class Audition:
    def __init__(self, app, parent, hero_names):
        self.app = app
        self.player = VoicePlayer()
        self.frame = f = tk.Frame(parent, bg="white", padx=13, pady=12)
        self.pack = None
        self.job = None
        self.rows = []
        self.current = None
        self.dragging = False
        heading = tk.Frame(f, bg="white")
        heading.pack(fill="x", pady=(0, 10))
        app.label(heading, "语音试听", 13, True).pack(side="left")
        ttk.Button(heading, text="语音管理", width=8, command=lambda: VoiceEditor(self)).pack(
            side="right", padx=(6, 0)
        )
        self.summary = app.label(heading, "", 9)
        self.summary.pack(side="right")
        bar = tk.Frame(f, bg="white")
        bar.pack(fill="x")
        self.targets = {
            t["hero"]: t for t in app.studio.targets.values() if t["skin"].endswith("_01/A")
        }
        self.hero = ttk.Combobox(
            bar, width=8, state="readonly", values=[hero_names.get(h, h) for h in self.targets]
        )
        self.hero.pack(side="left")
        self.hero.bind("<<ComboboxSelected>>", lambda e: self.load(self.pack))
        self.query = tk.StringVar()
        self.query.trace_add("write", lambda *_: self.filter())
        self.search = ttk.Entry(bar, width=10, textvariable=self.query)
        self.search.pack(side="left", fill="x", expand=True, padx=6)
        ttk.Button(bar, text="清空", width=4, command=lambda: self.query.set("")).pack(side="right")
        app.label(f, "按目标角色查看映射，可搜索事件或文件名", 9).pack(anchor="w", pady=6)
        controls = tk.Frame(f, bg="white")
        controls.pack(side="bottom", fill="x", pady=(10, 0))
        self.line = app.label(controls, "双击条目试听", 9)
        self.line.configure(width=10)
        self.line.pack(fill="x")
        scrub = tk.Frame(controls, bg="white")
        scrub.pack(fill="x", pady=6)
        self.elapsed = app.label(scrub, "0.0 / 0.0 s", 9)
        self.elapsed.pack(side="right", padx=(8, 0))
        self.progress = ttk.Scale(scrub, from_=0, to=1)
        self.progress.pack(side="left", fill="x", expand=True)
        self.progress.bind("<ButtonPress-1>", self.seek)
        self.progress.bind("<B1-Motion>", self.seek)
        self.progress.bind("<ButtonRelease-1>", self.release)
        buttons = tk.Frame(controls, bg="white")
        buttons.pack(fill="x")
        self.playbutton = ttk.Button(
            buttons, text="播放", width=5, command=self.play, style="Go.TButton"
        )
        for button in (
            ttk.Button(buttons, text="上一条", width=6, command=lambda: self.advance(-1)),
            self.playbutton,
            ttk.Button(buttons, text="停止", width=5, command=self.stop),
            ttk.Button(buttons, text="下一条", width=6, command=lambda: self.advance(1)),
        ):
            button.pack(side="left", fill="x", expand=True, padx=1)
        settings = tk.Frame(controls, bg="white")
        settings.pack(fill="x", pady=(9, 0))
        self.auto = tk.BooleanVar()
        ttk.Checkbutton(settings, text="连播", variable=self.auto).pack(side="right")
        self.gain = app.label(settings, "音量 70%", 9)
        self.gain.pack(side="left")
        self.volume = ttk.Scale(
            settings, from_=0, to=100, value=70, length=100, command=self.volume_label
        )
        self.volume.pack(side="left", fill="x", expand=True, padx=8)
        self.volume.bind("<ButtonRelease-1>", self.change_gain)
        self.table = app.table(f, [("触发事件", 139), ("序号", 42), ("时长 / 状态", 81)], "browse")
        self.table.tag_configure("missing", foreground="#a35723")
        self.table.bind("<<TreeviewSelect>>", self.changed)
        self.table.bind("<Double-Button-1>", self.double_click)
        self.table.bind("<Return>", lambda e: self.begin())
        self.table.bind("<space>", lambda e: self.play())

    def load(self, pack, hero=None):
        self.stop()
        self.pack = pack
        if hero is not None:
            self.hero.current(list(self.targets).index(hero) if hero in self.targets else 0)
        try:
            target = list(self.targets.values())[self.hero.current()]
            self.rows = clips_for(pack, target)
        except Exception as exc:
            self.rows = []
            self.filter()
            self.app.status.set("语音清单无法读取 · " + str(exc)[:54])
            return
        self.filter()

    def filter(self):
        self.stop()
        self.table.delete(*self.table.get_children())
        term = self.query.get().strip().casefold()
        events = set()
        tracks = 0
        for i, row in enumerate(self.rows):
            if (
                term
                and term
                not in f"{row.title} {row.event} {row.route} {row.status} {row.path.name if row.path else ''}".casefold()
            ):
                continue
            if row.path:
                tracks += 1
                if not row.status:
                    events.add(row.event)
            self.table.insert(
                "",
                "end",
                str(i),
                values=(
                    row.title,
                    f"{row.number:02d}" if row.number else "—",
                    row.status or f"{row.duration:.2f} s",
                ),
                tags=("missing",) if row.status else (),
            )
        self.summary.configure(text=f"{len(events)} 类已映射   ·   {tracks} 条")
        items = self.table.get_children()
        if items:
            first = next((i for i in items if self.rows[int(i)].path), items[0])
            self.select(first)
            self.changed()
        else:
            self.line.configure(text="没有符合条件的语音")

    def select(self, item):
        self.table.selection_set(item)
        self.table.focus(item)
        self.table.see(item)

    def chosen(self):
        items = self.table.selection()
        return int(items[0]) if items else None

    def changed(self, event=None):
        i = self.chosen()
        if i == self.current and self.player.active:
            return
        self.stop()
        if i is None:
            return
        row = self.rows[i]
        self.line.configure(text=row.path.name if row.path else f"{row.title} · {row.status}")
        self.elapsed.configure(text=f"0.0 / {row.duration:.1f} s")

    def double_click(self, event):
        iid = self.table.identify_row(event.y)
        if iid:
            self.select(iid)
            self.begin()

    def play(self):
        if self.player.active and self.chosen() == self.current:
            self.player.pause()
            self.playbutton.configure(text="继续" if self.player.paused else "暂停")
        else:
            self.begin()

    def begin(self, offset=0, paused=False):
        self.stop()
        i = self.chosen()
        if i is None:
            return
        row = self.rows[i]
        if not row.path:
            self.line.configure(text=f"{row.title} · {row.status}，无替换音频")
            return
        try:
            self.player.play(row, self.volume.get() / 100, offset)
            if paused:
                self.player.pause()
        except Exception as exc:
            self.stop()
            self.app.status.set(str(exc)[:80])
            self.line.configure(text="无法播放 · " + str(exc)[:26])
            return
        self.current = i
        self.playbutton.configure(text="继续" if paused else "暂停")
        self.line.configure(text=row.path.name)
        self.app.status.set(f"{row.title}  ·  第 {row.number} 条      {row.route or row.status}")
        self.tick()

    def advance(self, step, cycle=True):
        items = list(self.table.get_children())
        i = self.chosen()
        if i is None or not items:
            return
        pos = items.index(str(i))
        for _ in items:
            pos += step
            if not cycle and not 0 <= pos < len(items):
                return
            pos %= len(items)
            iid = items[pos]
            if self.rows[int(iid)].path:
                self.select(iid)
                self.begin()
                return

    def tick(self):
        self.job = None
        if self.player.done and not self.dragging:
            self.stop()
            if self.auto.get():
                self.advance(1, False)
            return
        if not self.dragging:
            row = self.rows[self.current]
            elapsed = min(row.duration, self.player.position())
            self.progress.set(elapsed / row.duration)
            self.elapsed.configure(text=f"{elapsed:.1f} / {row.duration:.1f} s")
        self.job = self.frame.after(65, self.tick)

    def seek(self, event):
        self.dragging = True
        self.progress.set(max(0, min(1, event.x / max(1, self.progress.winfo_width()))))
        return "break"

    def release(self, event):
        self.seek(event)
        self.dragging = False
        i = self.chosen()
        if i is not None:
            self.begin(self.progress.get() * self.rows[i].duration, self.player.paused)
        return "break"

    def volume_label(self, value):
        self.gain.configure(text=f"音量 {round(float(value))}%")

    def change_gain(self, event):
        if self.player.active:
            self.begin(self.player.position(), self.player.paused)

    def stop(self):
        if self.job is not None:
            self.frame.after_cancel(self.job)
        self.job = None
        self.current = None
        self.dragging = False
        self.player.stop()
        self.playbutton.configure(text="播放")
        if self.app.previewing:
            self.app.status.set("双击语音或按回车播放，空格暂停。切换试听角色不改变绑定。")
        self.progress.set(0)
        i = self.chosen()
        length = self.rows[i].duration if i is not None and i < len(self.rows) else 0
        self.elapsed.configure(text=f"0.0 / {length:.1f} s")
