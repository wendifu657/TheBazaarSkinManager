"""Skin authoring dialog. All edits belong to a private Project until publish."""

import queue
import threading
import tkinter as tk
from dataclasses import replace
from pathlib import Path
from tkinter import filedialog, messagebox, ttk

from pack_checks import PORTRAIT_EVENTS
from PIL import Image, ImageChops, ImageTk
from portrait_ui import PortraitEditor
from preview_media import inside
from preview_page import Stage
from scene_editor import SceneEditor
from skin_creator import BADGES, BOARD, SLOTS, Crop, Project, board_mask, open_art
from studio_v2 import key
from voice_editor import VoiceEditor

TEAL = "#0d716c"
BG = "#edf3f4"
DARK = "#162b38"


class IdlePicker:
    def __init__(self, owner, work, names):
        self.choice = None
        self.top = t = tk.Toplevel(owner.top)
        t.title("选择待机动作")
        t.transient(owner.top.winfo_toplevel())
        t.geometry("600x610")
        t.configure(bg="white", padx=6, pady=6)
        t.protocol("WM_DELETE_WINDOW", self.cancel)
        t.grab_set()
        bottom = tk.Frame(t, bg="white", padx=14, pady=10)
        bottom.pack(side="bottom", fill="x")
        ttk.Button(bottom, text="取消", command=self.cancel).pack(side="left")
        ttk.Button(bottom, text="用作待机动作", style="Go.TButton", command=self.accept).pack(
            side="right"
        )
        self.stage = s = Stage(owner.app, t)
        s.frame.pack(fill="both", expand=True)
        s.title.configure(text="选择待机动作  ·  用于测量模型大小和站位")
        s.kind.pack_forget()
        s.entries = [(n, "motion", n) for n in names]
        s.pack = work
        s.stop(release=False)
        s.choices.configure(values=names)
        s.message.configure(text=f"共 {len(names)} 个动作，展开列表手动选择并预览。")

    def accept(self):
        i = self.stage.choices.current()
        if i < 0:
            self.stage.message.configure(text="请先从列表选择一个待机动作。")
            return
        self.choice = self.stage.entries[i][2]
        self.cancel()

    def cancel(self):
        self.stage.stop()
        self.top.destroy()


class Creator:
    def __init__(self, app, describe, source=None):
        self.app = app
        self.describe = describe
        self.project = Project(app.studio, source)
        self.busy = False
        self.dirty = False
        self.images = {}
        self.thumbs = {}
        self.slot = BOARD
        self.drag = None
        self.pending = None
        self.top = t = tk.Frame(app.content, bg=BG)
        header = tk.Frame(t, bg="white", padx=16, pady=13)
        header.pack(fill="x")
        label = app.label
        label(header, "编辑皮肤" if source else "新建皮肤", 15, True).pack(side="left")
        label(header, "名称").pack(side="left", padx=(24, 8))
        self.name = tk.StringVar(value=source.state["pack"]["name"] if source else "")
        self.initial_name = self.name.get()
        self.entry = ttk.Entry(header, textvariable=self.name, width=27)
        self.entry.pack(side="left")
        self.entry.focus_set()
        ref = describe(key(self.project.pack.state["target"]))
        label(
            header,
            "参考角色   "
            + ref
            + ("    ·    覆盖保留绑定" if source else "    ·    保存后不自动绑定"),
            9,
        ).pack(side="right")
        footer = tk.Frame(t, bg="white", padx=14, pady=10)
        footer.pack(side="bottom", fill="x")
        self.note = label(footer, "", 9)
        self.note.configure(fg=TEAL, wraplength=505, justify="left")
        self.note.pack(side="left")
        self.controls = [self.entry]

        def button(parent, text, command, primary=False, **pack):
            btn = ttk.Button(
                parent,
                text=text,
                command=command,
                style="Go.TButton" if primary else "TButton",
                width=10,
            )
            btn.pack(**(pack or {"fill": "x", "pady": 3}))
            self.controls.append(btn)
            return btn

        if source:
            button(footer, "覆盖保存", lambda: self.save(False, True), True, side="right")
            button(footer, "另存为", lambda: self.save(False), side="right", padx=5)
        else:
            button(footer, "保存到皮肤库", lambda: self.save(False), True, side="right")
        button(
            footer,
            "另存并导出 ZIP" if source else "保存并导出 ZIP",
            lambda: self.save(True),
            side="right",
            padx=8,
        ).configure(width=14)
        button(footer, "取消", self.cancel, side="right").configure(width=6)
        area = tk.Frame(t, bg=BG)
        area.pack(fill="both", expand=True, pady=12)
        left = tk.Frame(area, bg="white", padx=13, pady=12)
        left.pack(side="left", fill="y")
        label(left, "图片素材", 12, True).pack(anchor="w", pady=(0, 8))
        self.buttons = {}
        for slot in SLOTS:
            btn = button(left, "", lambda s=slot: self.select(s), fill="x", pady=2)
            btn.configure(width=15)
            self.buttons[slot] = btn
        button(left, "同图填充空位", self.fill)
        button(left, "同步三个小头像", self.sync)
        self.counter = label(left, "", 9)
        self.counter.pack(side="bottom", anchor="w")
        right = tk.Frame(area, bg="white", padx=14, pady=12, width=235)
        right.pack(side="right", fill="y")
        right.pack_propagate(False)
        label(right, "模型与动作", 12, True).pack(anchor="w")
        self.motion = label(right, "", 9)
        self.motion.configure(wraplength=196, justify="left")
        self.motion.pack(fill="x", pady=8)
        button(right, "导入 Spine 模型", self.model)
        self.scene_btn = button(right, "动作、头像与适配", self.scene)
        self.live_btn = button(right, "动态对战头像", self.portrait)
        ttk.Separator(right).pack(fill="x", pady=9)
        label(right, "语音", 12, True).pack(anchor="w")
        self.sound = label(right, "", 9)
        self.sound.pack(fill="x", pady=7)
        button(right, "管理与试听", self.voice)
        tip = label(right, "保存前会检查图片、模型和语音。\n未添加的素材沿用原有内容。", 9)
        tip.configure(justify="left", wraplength=200)
        tip.pack(side="bottom", anchor="w")
        center = tk.Frame(area, bg="white", padx=12, pady=12)
        center.pack(fill="both", expand=True, padx=12)
        bar = tk.Frame(center, bg="white")
        bar.pack(fill="x")
        self.heading = label(bar, "", 11, True)
        self.heading.pack(side="left")
        button(bar, "选择图片", self.choose, True, side="right").configure(width=8)
        button(bar, "清空", self.clear, side="right", padx=5).configure(width=5)
        bar = tk.Frame(center, bg="white")
        bar.pack(side="bottom", fill="x")
        button(bar, "铺满", lambda: self.reset(False), side="right").configure(width=4)
        button(bar, "完整", lambda: self.reset(True), side="right", padx=4).configure(width=4)
        self.percent = label(bar, "", 9)
        self.percent.configure(width=7)
        self.percent.pack(side="left")
        self.slider = ttk.Scale(bar, from_=0.01, to=4, command=self.scale)
        self.slider.pack(side="left", fill="x", expand=True, padx=6)
        self.controls.append(self.slider)
        self.canvas = cv = tk.Canvas(center, bg=DARK, width=100, height=120, highlightthickness=0)
        cv.pack(fill="both", expand=True, pady=10)
        cv.bind("<Configure>", lambda e: self.redraw())
        cv.bind("<ButtonPress-1>", self.press)
        cv.bind("<B1-Motion>", self.move)
        cv.bind("<MouseWheel>", self.wheel)
        cv.bind("<Double-Button-1>", lambda e: self.choose())
        self.refresh()
        self.select(BOARD)

    def refresh(self):
        for slot, btn in self.buttons.items():
            btn.configure(
                text=("✓   " if self.project.has(slot) else "＋   ") + SLOTS[slot][0],
                style="Go.TButton" if slot == self.slot else "TButton",
            )
        n = sum(self.project.has(s) for s in SLOTS)
        self.counter.configure(text=f"已添加 {n} / 6 项")
        pack = self.project.pack
        anim = pack.state["animation"]
        actions = anim.get("scene_actions", {})
        active = anim["mode"] == "spine"
        idle = actions.get("idle") or anim.get("placement", {}).get("animation") or "默认"
        intro = actions.get("battle_intro") or "未指定"
        self.motion.configure(
            text=f"待机   {idle[:18]}\n入场   {intro[:18]}"
            if active
            else "可选 · SKEL、JSON 或 ZIP\n需要 Atlas 和 PNG 纹理"
        )
        self.scene_btn.configure(state="normal" if active else "disabled")
        live = anim.get("portrait_spine")
        title = "动态头像 · " + str(live["fps"]) + " FPS" if live else "动态对战头像"
        if live:
            count = sum(bool(live.get(key)) for key in PORTRAIT_EVENTS)
            if count:
                title += f" · {count} 项交互"
        self.live_btn.configure(
            state="normal" if active else "disabled",
            text=title,
            style="Go.TButton" if live else "TButton",
        )
        audio = pack.audio_manifest() or {}
        counts = [len(r.get("variants", [])) for r in audio.get("routes", []) if r.get("variants")]
        self.sound.configure(
            text=f"{len(counts)} 个事件 · {sum(counts)} 条语音"
            if counts
            else "未添加 · 沿用游戏原声"
        )

    def select(self, slot):
        self.slot = slot
        self.drag = None
        title, (w, h) = SLOTS[slot]
        self.heading.configure(text=f"{title}   {w} × {h}")
        self.refresh()
        self.redraw()
        if slot == BOARD and self.project.pack.state["animation"].get("portrait_spine"):
            self.note.configure(text="动态头像已开启。这里可设置备用静态图，留空则自动生成。")
        elif slot == BOARD and self.project.pack.state["animation"].get("portrait_idle"):
            self.note.configure(text="此包带动态头像。替换对战头像会将草稿改为静态头像。")
        elif self.project.has(slot) and slot not in self.project.crops:
            self.note.configure(text="这是已合成的图片。选择新素材后可以重新取景。")
        else:
            self.note.configure(text="双击选择图片，拖动调整位置，滚轮缩放。")

    def choose(self):
        if self.busy:
            return
        path = filedialog.askopenfilename(
            parent=self.top, filetypes=[("图片", "*.png *.jpg *.jpeg *.webp *.bmp")]
        )
        if path:
            self.run("正在读取图片…", lambda: open_art(path), self.use_image)

    def use_image(self, image):
        self.project.crops[self.slot] = Crop(image)
        self.reset(self.slot == "standing_overlay")
        self.select(self.slot)

    def clear(self):
        self.thumbs.pop(self.slot, None)
        self.project.crops[self.slot] = None
        self.dirty = True
        self.select(self.slot)

    def fill(self):
        crop = self.project.crops.get(self.slot)
        if not crop:
            self.note.configure(text="请先为当前项选择一张原图。")
            return
        n = 0
        for slot in SLOTS:
            if not self.project.has(slot):
                new = self.project.crops[slot] = Crop(crop.art)
                new.reset(slot, slot == "standing_overlay")
                n += 1
        self.refresh()
        self.redraw()
        self.note.configure(text=f"已填充 {n} 项，可逐项调整取景。")

    def sync(self):
        crop = self.project.crops.get(self.slot)
        if not crop or self.slot == "standing_overlay":
            self.note.configure(text="请先在方形头像中选图并取景，再同步到小头像、英雄选择和图标。")
            return
        targets = [s for s in ("portrait_small", *BADGES) if s != self.slot]
        if any(self.project.has(s) for s in targets) and not messagebox.askyesno(
            "同步取景", "用当前取景覆盖副本中的小头像、英雄选择和图标？", parent=self.top
        ):
            return
        for slot in targets:
            self.project.crops[slot] = replace(crop)
        self.dirty = True
        self.refresh()
        self.note.configure(text="三个小头像已同步，之后可分别微调。")

    def reset(self, fit):
        crop = self.project.crops.get(self.slot)
        if crop:
            crop.reset(self.slot, fit)
            self.dirty = True
            self.redraw()

    def press(self, e):
        crop = self.project.crops.get(self.slot)
        if crop and not self.busy:
            self.drag = (e.x, e.y, crop.x, crop.y)

    def move(self, e):
        crop = self.project.crops.get(self.slot)
        if self.drag and crop and not self.busy:
            x, y, u, v = self.drag
            crop.x = u + (e.x - x) / self.size[0]
            crop.y = v + (e.y - y) / self.size[1]
            self.dirty = True
            self.redraw()

    def wheel(self, e):
        crop = self.project.crops.get(self.slot)
        if crop and not self.busy:
            self.scale(crop.zoom * (1.07 if e.delta > 0 else 1 / 1.07))

    def scale(self, value):
        crop = self.project.crops.get(self.slot)
        if crop and not self.busy:
            crop.zoom = min(4, max(0.01, float(value)))
            self.dirty = True
            self.redraw()

    def redraw(self):
        if self.pending is None:
            self.pending = self.top.after(16, self.draw)

    def preview(self, slot):
        if not self.project.has(slot):
            return None
        if slot in self.project.crops:
            crop = self.project.crops[slot]
            if max(crop.art.size) > 1200:
                if slot not in self.thumbs or self.thumbs[slot][0] is not crop.art:
                    thumb = crop.art.copy()
                    thumb.thumbnail((1200, 1200), Image.Resampling.LANCZOS)
                    self.thumbs[slot] = (crop.art, thumb)
                crop = replace(crop, art=self.thumbs[slot][1])
            return crop.render(slot, self.size)
        if slot not in self.images:
            pack = self.project.pack
            self.images[slot] = open_art(inside(pack, pack.state["visual_slots"][slot]))
        return self.images[slot].resize(self.size, Image.Resampling.LANCZOS)

    def draw(self):
        self.pending = None
        cv = self.canvas
        cv.delete("all")
        w, h = cv.winfo_width(), cv.winfo_height()
        if min(w, h) < 25:
            return
        a, b = SLOTS[self.slot][1]
        k = min((w - 18) / a, (h - 18) / b)
        self.size = max(1, round(k * a)), max(1, round(k * b))
        crop = self.project.crops.get(self.slot)
        self.percent.configure(text=f"{crop.zoom:.0%}" if crop else "—")
        self.slider.configure(
            value=crop.zoom if crop else 1, state="normal" if crop and not self.busy else "disabled"
        )
        if not self.project.has(self.slot):
            cv.create_text(
                w // 2,
                h // 2,
                text="双击添加" + SLOTS[self.slot][0],
                fill="#c1dadf",
                font=("Microsoft YaHei UI", 13),
            )
            return
        img = self.preview(self.slot)
        if self.slot == BOARD:
            bg = self.preview("portrait_background")
            if bg is not None:
                bg.putalpha(ImageChops.multiply(bg.getchannel("A"), board_mask(self.size[0])))
                bg.alpha_composite(img)
                img = bg
        self.photo = ImageTk.PhotoImage(img)
        cv.create_image(w // 2, h // 2, image=self.photo)

    def model(self):
        path = filedialog.askopenfilename(
            parent=self.top,
            title="选择 Spine 骨骼 SKEL、JSON 或素材 ZIP",
            filetypes=[("Spine 模型", "*.skel *.json *.zip")],
        )
        if path:
            self.run(
                "正在将 SKEL 转为 Spine 4.2 JSON…"
                if Path(path).suffix.lower() == ".skel"
                else "正在读取骨骼和图集…",
                lambda: self.project.prepare_model(Path(path)),
                self.pick_idle,
            )

    def pick_idle(self, data):
        work, names = data
        picker = IdlePicker(self, work, names)
        self.top.wait_window(picker.top)
        if picker.choice:
            self.run(
                "正在测量待机动作…",
                lambda: self.project.accept_model(work, picker.choice),
                self.imported,
            )
        else:
            self.note.configure(text="已取消导入，原有模型保持不变。")

    def imported(self, summary):
        self.dirty = True
        self.refresh()
        self.note.configure(text=summary + "。请用「动作、头像与适配」设置各场景。")

    def portrait(self):
        old_size = getattr(self, "size", (420, 420))
        try:
            self.size = (580, 580)
            background = self.preview("portrait_background")
        finally:
            self.size = old_size
        editor = PortraitEditor(self, background)
        self.top.wait_window(editor.top)
        if editor.changed:
            self.dirty = True
            self.select(BOARD)
            if not self.project.pack.state["animation"].get("portrait_spine"):
                self.note.configure(text="已切换为静态头像，请检查对战头像图片。")

    def scene(self):
        self.edit(
            lambda: SceneEditor(self.app, self.describe, draft=self.project.pack, parent=self.top)
        )

    def voice(self):
        self.edit(lambda: VoiceEditor(self.app.voice, draft=self.project.pack, parent=self.top))

    def edit(self, start):
        self.project.pack.state["pack"]["name"] = self.name.get().strip() or "未命名皮肤"
        self.project.pack.save()
        editor = start()
        self.top.wait_window(editor.top)
        self.dirty = True
        self.refresh()
        self.note.configure(text="编辑器内保存的内容仅在草稿中，完成后请保存到皮肤库。")

    def run(self, text, job, done):
        if self.busy:
            return
        self.busy = True
        self.note.configure(text=text)
        for btn in self.controls:
            btn.configure(state="disabled")
        q = queue.SimpleQueue()

        def worker():
            try:
                q.put((job(), None))
            except Exception as e:  # noqa: BLE001 - forward worker failures to the dialog
                q.put((None, e))

        def finish():
            if q.empty():
                self.top.after(60, finish)
                return
            value, err = q.get()
            self.busy = False
            for btn in self.controls:
                btn.configure(state="normal")
            self.refresh()
            self.redraw()
            if err:
                self.note.configure(text="未完成，请检查素材后重试。")
                messagebox.showerror("皮肤制作", str(err)[:900], parent=self.top)
            else:
                done(value)

        threading.Thread(target=worker, daemon=True).start()
        self.top.after(60, finish)

    def save(self, export, overwrite=False):
        name = self.name.get().strip()
        if not name:
            self.note.configure(text="请填写皮肤名称。")
            self.entry.focus_set()
            return
        if self.project.source and not overwrite and name == self.initial_name:
            name = self.initial_name + " · 副本"
        self.run(
            "正在检查素材并保存…",
            lambda: self.project.publish(name, export, overwrite=overwrite),
            self.saved,
        )

    def saved(self, result):
        pack, archive = result
        uid = pack.directory.name
        replaced = uid in self.app.studio.packs
        self.app.studio.packs[uid] = pack
        self.app.gallery.forget(uid)
        self.app.pack_rows(uid)
        self.finish()
        self.app.status.set(
            "已覆盖原皮肤，原有绑定保留。部署后生效。" if replaced else "已保存到皮肤库，尚未绑定。"
        )
        if archive:
            messagebox.showinfo(
                "皮肤已保存", "已保存到皮肤库，导出文件位于\n" + str(archive), parent=self.app.root
            )

    def cancel(self):
        if self.busy:
            return
        if (self.dirty or self.name.get() != self.initial_name) and not messagebox.askyesno(
            "关闭制作窗口", "放弃这次制作中尚未保存的内容？", parent=self.top
        ):
            return
        self.finish()

    def finish(self):
        if self.pending is not None:
            self.top.after_cancel(self.pending)
        self.top.destroy()
        self.project.close()
        self.app.creator = None
        self.app.display(2)
