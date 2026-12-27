"""Independent portrait camera in the model's original skeleton coordinates."""

import tkinter as tk
from tkinter import messagebox, ttk

from pack_checks import PORTRAIT_EVENTS
from PIL import Image, ImageChops, ImageTk
from preview_media import MotionSource, get_actions
from preview_page import Stage
from skin_creator import board_mask


class PortraitMotion(MotionSource):
    def frames(self, pack, action, cancel, placement=None):
        yield from super().frames(pack, action, cancel, rgba=True)


def fit_camera(frame, geometry):
    zoom, cx, cy = geometry
    # Ignore nearly transparent pixels when centering the initial framing.
    bbox = frame.getchannel("A").point(lambda v: 255 if v > 24 else 0).getbbox()
    left, top, right, bottom = bbox or (0, 0, *frame.size)
    return {
        "cx": cx + ((left + right - frame.width) / 2) / zoom,
        "cy": cy - ((top + bottom - frame.height) / 2) / zoom,
        "span": max((right - left) / 0.81, (bottom - top) / 0.69) / zoom,
    }


def frame_view(frame, geometry, camera, size):
    zoom, cx, cy = geometry
    span = camera["span"] * zoom
    x = frame.width / 2 + (camera["cx"] - cx) * zoom - span / 2
    y = frame.height / 2 - (camera["cy"] - cy) * zoom - span / 2
    return frame.transform(
        (size, size),
        Image.Transform.AFFINE,
        (span / size, 0, x, 0, span / size, y),
        Image.Resampling.BICUBIC,
    )


class PortraitStage(Stage):
    def __init__(self, editor, parent):
        super().__init__(editor.owner.app, parent)
        self.source = PortraitMotion()
        self.editor = editor
        self.mask = None
        self.side = 1
        self.hint = "拖动角色调整位置，滚轮缩放。预览速度与游戏帧率设置独立。"
        self.title.configure(text="对战头像预览")
        self.picker.pack_forget()
        self.canvas.bind("<Button-1>", editor.press)
        self.canvas.bind("<B1-Motion>", editor.drag)
        self.canvas.bind("<MouseWheel>", editor.wheel)
        self.canvas.configure(cursor="fleur")
        self.choices.bind("<<ComboboxSelected>>", lambda e: self.start())

    def draw(self):
        if not self.frames:
            return
        e = self.editor
        cv = self.canvas
        w, h = cv.winfo_width(), cv.winfo_height()
        self.side = size = max(1, min(w, h))
        frame = self.frame_image("RGBA")
        if e.base is None:
            e.base = fit_camera(frame, self.geometry)
            if e.camera is None:
                e.camera = dict(e.base)
            e.sync()
        if size < 10:
            return
        if self.mask is None or self.mask.width != size:
            self.mask = board_mask(size)
            self.background = (
                e.bg.resize((size, size), Image.Resampling.LANCZOS)
                if e.bg
                else Image.new("RGBA", (size, size), "#385768")
            )
            self.background.putalpha(
                ImageChops.multiply(self.background.getchannel("A"), self.mask)
            )
        fg = frame_view(frame, self.geometry, e.camera, size)
        fg.putalpha(ImageChops.multiply(fg.getchannel("A"), self.mask))
        self.visible = bool(fg.getbbox())
        result = self.background.copy()
        result.alpha_composite(fg)
        self.image = ImageTk.PhotoImage(result)
        cv.delete("all")
        cv.create_image(w // 2, h // 2, image=self.image)


class PortraitEditor:
    def __init__(self, owner, bg, *, pack=None, animation=None, apply=None):
        self.owner = owner
        self.bg = bg
        pack = pack or owner.project.pack
        self.apply = apply or owner.project.configure_portrait
        names = [name for _, _, name in get_actions(pack)]
        if not names:
            raise ValueError("请先导入 Spine 模型。")
        self.anim = anim = animation if animation is not None else pack.state["animation"]
        saved = anim.get("portrait_spine") or {}
        self.base = self.grab = None
        self.camera = {k: saved[k] for k in ("cx", "cy", "span")} if saved else None
        self.changed = False
        self.top = t = tk.Toplevel(owner.top)
        t.title("动态对战头像")
        t.transient(owner.top.winfo_toplevel())
        t.geometry("970x650")
        t.minsize(850, 600)
        t.configure(bg="#edf3f4", padx=12, pady=12)
        t.protocol("WM_DELETE_WINDOW", self.close)
        t.grab_set()
        form = tk.Frame(t, bg="white", padx=12, pady=12, width=355)
        form.pack(side="right", fill="y", padx=(12, 0))
        form.pack_propagate(False)
        label = owner.app.label
        label(form, "动态头像", 13, True).pack(anchor="w", pady=(0, 8))
        tabs = ttk.Notebook(form)
        tabs.pack(fill="x", pady=(0, 8))
        actions = tk.Frame(tabs, bg="white", padx=10, pady=8)
        view = tk.Frame(tabs, bg="white", padx=12, pady=10)
        tabs.add(actions, text="动作与交互")
        tabs.add(view, text="取景与帧率")
        self.fields = {}
        self.labels = {"action": "循环待机", **PORTRAIT_EVENTS}
        chosen = (
            saved.get("action")
            or anim.get("scene_actions", {}).get("idle")
            or anim.get("placement", {}).get("animation")
        )
        actions.columnconfigure(1, weight=1)
        for i, (key, title) in enumerate(self.labels.items()):
            label(actions, title, 10, True).grid(row=i, column=0, sticky="w")
            options = names if key == "action" else ["未指定", *names]
            box = ttk.Combobox(
                actions, state="readonly", values=options, width=9, height=14
            )
            box.grid(row=i, column=1, sticky="ew", padx=6, pady=5)
            selected = chosen if key == "action" else saved.get(key)
            if selected in names:
                box.current(options.index(selected))
            elif key != "action":
                box.current(0)
            self.fields[key] = box
            box.bind("<<ComboboxSelected>>", lambda e, k=key: self.preview(k))
            ttk.Button(
                actions, text="预览", width=5, command=lambda k=key: self.preview(k)
            ).grid(row=i, column=2)
        note = label(
            actions,
            "未指定的事件会跳过。点击冷却 2 秒。最后一命只在我方首次耗尽声望触发免死时播放。",
            9,
        )
        note.configure(wraplength=285, justify="left")
        note.grid(row=5, column=0, columnspan=3, sticky="w", pady=(8, 3))
        label(view, "游戏更新帧率", 10, True).pack(anchor="w", pady=(0, 5))
        self.fps = ttk.Combobox(view, state="readonly", values=["15", "30", "60"])
        self.fps.set(str(saved.get("fps", 30)))
        self.fps.pack(fill="x")
        self.size_label = label(view, "缩放", 10, True)
        self.size_label.pack(anchor="w", pady=(17, 4))
        self.zoom = ttk.Scale(view, from_=25, to=800, command=self.scale)
        self.zoom.pack(fill="x")
        self.offset = label(view, "", 9)
        self.offset.pack(anchor="w", pady=8)
        ttk.Button(view, text="重新居中", command=self.reset).pack(fill="x")
        note = label(
            form,
            "左侧循环预览。游戏中交互动作只播放一次，结束后恢复待机。所有动作共用同一取景。",
            9,
        )
        note.configure(wraplength=315, justify="left")
        note.pack(anchor="w", pady=4)
        for caption, callback in [
            ("取消", self.close),
            ("使用静态头像", self.disable),
            ("使用动态头像", self.save),
        ]:
            ttk.Button(
                form,
                text=caption,
                command=callback,
                style="Go.TButton" if callback == self.save else "TButton",
            ).pack(side="bottom", fill="x", pady=3)

        self.stage = s = PortraitStage(self, t)
        s.frame.pack(fill="both", expand=True)
        s.pack = pack
        s.entries = [(name, "motion", name) for name in names]
        s.choices.configure(values=names)
        self.preview("action")

    def preview(self, key):
        if key != "action" and self.fields[key].current() <= 0:
            key = "action"
        s = self.stage
        name = self.fields[key].get()
        s.title.configure(text=f"预览 · {self.labels[key]}    {name[:32]}")
        if not name:
            s.message.configure(text="请手动选择要循环播放的动作。")
            return
        s.choices.set(name)
        s.start()

    def sync(self):
        zoom = 100 * self.base["span"] / self.camera["span"]
        self.zoom.configure(value=zoom)
        self.size_label.configure(text=f"缩放   {zoom:.0f}%")
        dx = (self.base["cx"] - self.camera["cx"]) / self.camera["span"]
        dy = (self.camera["cy"] - self.base["cy"]) / self.camera["span"]
        self.offset.configure(text=f"水平 {dx:+.1%}    垂直 {dy:+.1%}")

    def reset(self):
        if self.stage.frames:
            self.base = self.camera = self.grab = None
            self.stage.draw()

    def scale(self, value):
        if self.base is None:
            return
        self.camera["span"] = self.base["span"] * 100 / min(800, max(25, float(value)))
        self.sync()
        self.stage.draw()

    def wheel(self, event):
        if self.camera:
            self.scale(
                100
                * self.base["span"]
                / self.camera["span"]
                * (1.07 if event.delta > 0 else 1 / 1.07)
            )

    def press(self, event):
        if self.camera:
            self.grab = event.x, event.y, self.camera["cx"], self.camera["cy"]

    def drag(self, event):
        if not self.grab:
            return
        x, y, u, v = self.grab
        unit = self.camera["span"] / self.stage.side
        self.camera["cx"] = u - (event.x - x) * unit
        self.camera["cy"] = v + (event.y - y) * unit
        self.sync()
        self.stage.draw()

    def disable(self):
        self.apply(None)
        self.changed = True
        self.close()

    def save(self):
        s = self.stage
        if not s.frames or not getattr(s, "visible", False):
            messagebox.showwarning(
                "请调整取景", "请先选择动作，并确保角色在头像框内。", parent=self.top
            )
            return
        old = self.anim.get("portrait_spine") or {}
        idle = self.fields["action"].get()
        if not idle:
            messagebox.showwarning(
                "未选择待机", "请先指定循环待机动作。", parent=self.top
            )
            return
        config = dict(self.camera, action=idle, fps=int(self.fps.get()))
        for key in PORTRAIT_EVENTS:
            if self.fields[key].current() > 0:
                config[key] = self.fields[key].get()
        if old.get("auto_still"):
            config["auto_still"] = True
        try:
            self.apply(config)
        except (OSError, ValueError) as e:
            messagebox.showerror("无法应用", str(e), parent=self.top)
            return
        self.changed = True
        self.close()

    def close(self):
        self.stage.stop()
        self.top.destroy()
