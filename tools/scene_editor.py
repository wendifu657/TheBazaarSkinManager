"""Scene editing, based on the exact slot and skin transforms used by deployment."""

import json
import tkinter as tk
from copy import deepcopy
from tkinter import messagebox, simpledialog, ttk

from PIL import Image, ImageTk
from preview_media import get_actions
from preview_page import Stage
from skin_projection import SCENES
from studio_v2 import save_json

# Fixed virtual lens, in prefab units. Same lens for every skin and target.
HEIGHTS = dict(zip(SCENES, (10.8, 13.3, 12.2, 11.2)))
SCENE_LABELS = ("主菜单", "对战入场", "过天", "结算")
FIELDS = {
    "main_menu": "主菜单循环",
    "battle_intro": "对战入场",
    "idle": "默认待机",
    "end_day": "过天",
    "end_game": "通用结算",
    "victory": "结算胜利",
    "defeat": "结算失败",
}
FIELD_SCENES = dict(zip(FIELDS, (0, 1, 0, 2, 3, 3, 3)))
PRIMARY = ("main_menu", "battle_intro", "end_day", "end_game")


def project_view(width, height, scene, slot, plan, geometry, menu_scale, view_zoom):
    # Invert the player's auto-fit transform, then use the bundle compiler's
    # normalized skeleton scale and actual cumulative parent transforms.
    zoom, cx, cy, units = geometry
    pixel = min(height, width * 9 / 16) / HEIGHTS[scene] * view_zoom
    anchor = plan["scene_anchors"][scene]
    base = units * slot.height * plan["scale_multiplier"]
    if scene == "MainMenu":
        base *= menu_scale
    sx, sy = [
        base * a * b for a, b in zip(slot.scenes[scene].scale, plan["scene_scale_ratios"][scene])
    ]
    ax = width / 2 + pixel * anchor[0]
    ay = height / 2 - pixel * anchor[1]
    x = ax + pixel * cx * sx
    y = ay - pixel * cy * sy
    return pixel, ax, ay, x, y, pixel * sx / zoom, pixel * sy / zoom


class SceneStage(Stage):
    def __init__(self, editor, parent):
        super().__init__(editor.app, parent)
        self.editor = editor
        self.picker.pack_forget()
        self.canvas.unbind("<Button-1>")
        self.hint = "拖动角色调整位置   ·   滚轮修改大小   ·   虚线为场景中心"
        self.canvas.configure(cursor="fleur")
        self.canvas.bind("<ButtonPress-1>", editor.press)
        self.canvas.bind("<B1-Motion>", editor.drag)
        self.canvas.bind("<MouseWheel>", editor.wheel)
        self.pack = editor.pack
        self.pixel = 1

    def render_action(self, action):
        self.entries = [(action, "motion", action)]
        self.choices.configure(values=[action])
        self.choices.current(0)
        self.start()

    def draw(self):
        c = self.canvas
        w, h = c.winfo_width(), c.winfo_height()
        if min(w, h) < 4 or not self.frames:
            return
        e = self.editor
        scene = e.scene
        self.pixel, ax, ay, x, y, sx, sy = project_view(
            w,
            h,
            scene,
            e.slot,
            self.placement,
            self.geometry,
            float(e.actions.get("main_menu_scale", 1)),
            e.lens.get() / 100,
        )
        c.delete("all")
        # Crop before resizing so large effects or extreme zoom never allocate a huge image.
        im = self.frame_image()
        mid = im.width / 2
        rect = (mid - x / sx, mid - y / sy, mid + (w - x) / sx, mid + (h - y) / sy)
        result = im.transform(
            (w, h), Image.Transform.EXTENT, rect, Image.Resampling.BICUBIC, fillcolor=(16, 25, 36)
        )
        self.image = ImageTk.PhotoImage(result)
        c.create_image(0, 0, image=self.image, anchor="nw")
        dw = self.pixel * HEIGHTS[scene] * 8 / 9
        dh = self.pixel * HEIGHTS[scene] / 2
        c.create_rectangle(w / 2 - dw, h / 2 - dh, w / 2 + dw, h / 2 + dh, outline="#729099")
        if e.guides.get():
            for coords in [(0, h / 2, w, h / 2), (w / 2, 0, w / 2, h), (0, ay, w, ay)]:
                c.create_line(*coords, fill="#719393", dash=(3, 9))
            c.create_oval(ax - 4, ay - 4, ax + 4, ay + 4, outline="#78f1cd", width=2)
        c.create_text(
            12,
            14,
            text=f"{SCENE_LABELS[SCENES.index(scene)]}   /   {e.selected_action()}",
            fill="#cff5ed",
            anchor="nw",
            font=("Microsoft YaHei UI", 10),
        )
        c.create_text(
            12,
            h - 12,
            text=f"锚点  {self.placement['scene_anchors'][scene][0]:.2f} , {self.placement['scene_anchors'][scene][1]:.2f}",
            fill="#89d6c9",
            anchor="sw",
            font=("Microsoft YaHei UI", 9),
        )


class SceneEditor:
    def __init__(self, app, describe, *, draft=None, parent=None):
        self.app = app
        self.studio = app.studio
        self.in_creator = draft is not None
        self.pack = draft or self.studio.packs[app.name]
        self.anim = deepcopy(self.pack.state["animation"])
        self.source = self.pack.state["target"]
        self.actions = self.anim.setdefault("scene_actions", {})
        self.tuning = self.anim.setdefault("scene_adjustments_v2", {})
        self.names = [v for _, _, v in get_actions(self.pack)]
        if not self.names:
            raise ValueError("此皮肤无可用 Spine 动作。")
        self.scene = SCENES[0]
        self.field = "main_menu"
        self.current_key = None
        self.locked = False
        self.dirty = False
        self.grab = None
        self.top = t = tk.Toplevel(parent or app.root)
        t.transient((parent or app.root).winfo_toplevel())
        t.title("动作、头像与适配   /   " + self.pack.state["pack"]["name"])
        t.geometry("1160x735")
        t.minsize(1000, 690)
        t.configure(bg="#eef3f5", padx=12, pady=12)
        t.protocol("WM_DELETE_WINDOW", self.cancel)
        t.grab_set()
        t.grid_columnconfigure(0, weight=1)
        t.grid_rowconfigure(0, weight=1)
        right = tk.Frame(t, bg="white", padx=14, pady=10)
        right.grid(row=0, column=1, sticky="nsew", padx=(10, 0))
        left = tk.Frame(t, bg="white")
        left.grid(row=0, column=0, sticky="nsew")
        self.guides = tk.BooleanVar(value=True)
        self.lens = tk.IntVar(value=100)
        foot = tk.Frame(left, bg="white", padx=14, pady=7)
        foot.pack(side="bottom", fill="x")
        ttk.Checkbutton(
            foot, text="辅助线", variable=self.guides, command=lambda: self.stage.draw()
        ).pack(side="left")
        app.label(foot, "预览视野", 9).pack(side="left", padx=(14, 4))
        self.view = ttk.Combobox(
            foot, width=6, state="readonly", values=["75%", "100%", "125%", "150%"]
        )
        self.view.current(1)
        self.view.pack(side="left")
        self.view.bind("<<ComboboxSelected>>", self.zoom)
        app.label(foot, "16∶9 模拟视口  ·  实际镜头以游戏为准", 9).pack(side="right")
        self.stage = SceneStage(self, left)
        self.stage.frame.pack(fill="both", expand=True)
        self.stage.title.configure(text=self.pack.state["pack"]["name"])
        app.label(right, "实时适配", 13, True).pack(anchor="w")
        slots = tk.Frame(right, bg="white")
        slots.pack(fill="x", pady=6)
        self.keys = sorted(
            self.studio.targets, key=lambda k: (not k.endswith("_01/A"), describe(k))
        )
        self.target = ttk.Combobox(
            slots, values=[describe(k) for k in self.keys], width=18, state="readonly"
        )
        self.target.pack(side="left", expand=True, fill="x")
        chosen = app.slots.selection()
        selected = (
            app.slots.focus()
            if app.slots.focus() in chosen
            else chosen[0]
            if chosen
            else self.keys[0]
        )
        if self.in_creator:
            from studio_v2 import key

            selected = key(self.source)
        self.target.current(self.keys.index(selected))
        self.target.bind("<<ComboboxSelected>>", lambda e: self.switch_slot())
        self.form = ttk.Combobox(slots, width=8, state="readonly")
        self.form.pack(side="left", padx=(6, 0))
        self.form.bind("<<ComboboxSelected>>", lambda e: self.switch_slot(True))
        scene_bar = tk.Frame(right, bg="white")
        scene_bar.pack(fill="x", pady=5)
        self.tabs = []
        for i, label in enumerate(SCENE_LABELS):
            btn = ttk.Button(
                scene_bar,
                text=label,
                width=7 if i == 1 else 5,
                command=lambda n=i: self.choose_scene(n),
            )
            btn.pack(side="left", padx=1, fill="x", expand=True)
            self.tabs.append(btn)
        self.values = {}
        for name, caption, low, high, inc in [
            ("size", "大小 %", 50, 150, 1),
            ("x", "横移 X", -10, 10, 0.05),
            ("y", "上移 Y", -10, 10, 0.05),
        ]:
            row = tk.Frame(right, bg="white")
            row.pack(fill="x", pady=3)
            app.label(row, caption, 9).pack(side="left")
            var = tk.DoubleVar(value=100 if name == "size" else 0)
            self.values[name] = var
            scroll = ttk.Scale(
                row,
                from_=low,
                to=high,
                length=175,
                command=lambda s, n=name: self.slide(n, float(s)),
            )
            scroll.pack(side="left", expand=True, fill="x", padx=6)
            var.scale = scroll
            inp = ttk.Spinbox(row, width=7, textvariable=var, from_=low, to=high, increment=inc)
            inp.pack(side="right")
            var.trace_add("write", lambda *_, n=name: self.input(n))
        ttk.Button(right, text="重置当前场景的大小和偏移", command=self.reset).pack(
            fill="x", pady=5
        )
        heading = tk.Frame(right, bg="white")
        heading.pack(fill="x", pady=(4, 2))
        app.label(heading, "场景动作", 12, True).pack(side="left")
        self.portrait_button = ttk.Button(heading, command=self.portrait)
        self.portrait_button.pack(side="right")
        self.refresh_portrait()
        self.boxes = {}
        for field, label in FIELDS.items():
            row = tk.Frame(right, bg="white")
            row.pack(fill="x", pady=2)
            app.label(row, label, 9).pack(side="left")
            box = ttk.Combobox(row, width=18, state="readonly", values=["默认"] + self.names)
            btn = ttk.Button(row, text="预览", width=4, command=lambda f=field: self.show_action(f))
            btn.pack(side="right")
            box.pack(side="right", padx=5)
            value = self.actions.get(field)
            box.current(1 + self.names.index(value) if value in self.names else 0)
            box.bind("<<ComboboxSelected>>", lambda e, f=field: self.assign(f))
            self.boxes[field] = box
        app.label(right, "默认沿用原有行为。胜负未识别时使用通用结算。", 9).pack(
            anchor="w", pady=(6, 0)
        )
        app.label(right, "修改针对整套皮肤，切换预览角色不会更改绑定。", 9).pack(anchor="w")
        buttons = tk.Frame(right, bg="white")
        buttons.pack(side="bottom", fill="x", pady=5)
        ttk.Button(buttons, text="取消", command=self.cancel).pack(side="left")
        ttk.Button(
            buttons,
            text="应用到草稿" if self.in_creator else "覆盖保存",
            command=self.save,
            style="Go.TButton",
        ).pack(side="right")
        if not self.in_creator:
            ttk.Button(buttons, text="另存为", command=self.save_as).pack(side="right", padx=6)
        self.switch_slot()
        self.choose_scene(0)

    def refresh_portrait(self):
        from pack_checks import PORTRAIT_EVENTS

        config = self.anim.get("portrait_spine") or {}
        count = sum(bool(config.get(k)) for k in PORTRAIT_EVENTS)
        self.portrait_button.configure(text=f"头像动作与取景 · {count}/4")

    def apply_portrait(self, config):
        from pack_checks import portrait_assets
        from skin_creator import Project

        if config is None:
            self.anim.pop("portrait_spine", None)
        else:
            self.anim["portrait_spine"] = {**config, **portrait_assets(self.pack)}
        Project.remove_sheet(self.anim)
        self.dirty = True
        self.refresh_portrait()

    def portrait(self):
        from portrait_ui import PortraitEditor

        background = None
        path = self.pack.visual_path("portrait_background")
        if path:
            with Image.open(path) as image:
                background = image.convert("RGBA")
        paused = self.stage.paused
        if self.stage.frames and not paused:
            self.stage.pause()
        try:
            editor = PortraitEditor(
                self, background, pack=self.pack, animation=self.anim, apply=self.apply_portrait
            )
            self.top.wait_window(editor.top)
        finally:
            self.top.grab_set()
            if self.stage.paused and not paused:
                self.stage.pause()

    def save_as(self):
        title = simpledialog.askstring(
            "另存为",
            "新皮肤名称",
            parent=self.top,
            initialvalue=self.pack.state["pack"]["name"] + " · 副本",
        )
        if title is not None and title.strip():
            self.save(title.strip())

    def zoom(self, event):
        self.lens.set(int(self.view.get().rstrip("%")))
        self.stage.draw()

    def switch_slot(self, keep=False):
        self.dest = self.studio.targets[self.keys[self.target.current()]]
        forms = self.studio.scale.slots(self.dest)
        idx = max(0, self.form.current()) if keep else 0
        self.form.configure(
            values=["主模型", "副模型"][: len(forms)],
            state="disabled" if len(forms) == 1 else "readonly",
        )
        self.form.current(idx)
        self.slot = forms[idx]
        self.update()

    def selected_action(self):
        selected = self.actions.get(self.field)
        if not selected and self.field in ("victory", "defeat"):
            selected = self.actions.get("end_game")
        if not selected:
            selected = self.stage.placement.get("animation", "idle")
        return selected if selected in self.names else self.names[0]

    def update(self):
        plan = self.studio.scale.plan(self.anim, self.source, self.dest)[self.slot.prefix]
        self.stage.placement = plan
        action = self.selected_action()
        identity = (action, plan["root_x_offset"], plan["root_y_offset"])
        if self.current_key != identity:
            self.current_key = identity
            self.stage.render_action(action)
        else:
            self.stage.draw()

    def choose_scene(self, index, field=None):
        self.scene = SCENES[index]
        self.field = field or PRIMARY[index]
        for i, btn in enumerate(self.tabs):
            btn.configure(style="Go.TButton" if i == index else "TButton")
        self.locked = True
        for name, var in self.values.items():
            value = self.tuning.get(self.scene, {}).get(name, 100 if name == "size" else 0)
            var.set(value)
            var.scale.configure(value=value)
        self.locked = False
        self.update()

    def assign(self, field):
        n = self.boxes[field].current()
        if n == 0:
            self.actions.pop(field, None)
        else:
            self.actions[field] = self.names[n - 1]
        self.dirty = True
        self.show_action(field)

    def show_action(self, field):
        self.choose_scene(FIELD_SCENES[field], field)

    def slide(self, name, value):
        if not self.locked:
            self.values[name].set(round(value, 0 if name == "size" else 2))

    def input(self, name):
        if self.locked:
            return
        var = self.values[name]
        try:
            v = var.get()
        except tk.TclError:
            return
        if not ((50 <= v <= 150) if name == "size" else (-10 <= v <= 10)):
            return
        self.tuning.setdefault(self.scene, {})[name] = v
        var.scale.configure(value=v)
        self.dirty = True
        self.update()

    def reset(self):
        self.tuning.pop(self.scene, None)
        self.dirty = True
        self.choose_scene(SCENES.index(self.scene), self.field)

    def press(self, event):
        self.grab = (event.x, event.y, self.values["x"].get(), self.values["y"].get())

    def drag(self, event):
        if not self.grab:
            return
        x, y, u, v = self.grab
        for key, value in (
            ("x", u + (event.x - x) / self.stage.pixel),
            ("y", v - (event.y - y) / self.stage.pixel),
        ):
            self.values[key].set(round(min(10, max(-10, value)), 2))

    def wheel(self, event):
        self.values["size"].set(
            min(150, max(50, self.values["size"].get() + (2 if event.delta > 0 else -2)))
        )

    def save(self, new_name=None):
        for k, v in self.values.items():
            try:
                x = v.get()
            except tk.TclError:
                x = None
            if x is None or not ((50 <= x <= 150) if k == "size" else (-10 <= x <= 10)):
                messagebox.showerror(
                    "无法保存", "大小须在 50–150，偏移须在 -10 至 10。", parent=self.top
                )
                return
        for key, name in self.studio.bindings.items():
            if self.studio.packs[name] is self.pack:
                self.studio.scale.plan(self.anim, self.source, self.studio.targets[key])
        if json.loads(self.pack.state_path.read_text(encoding="utf-8-sig")) != self.pack.state:
            messagebox.showerror(
                "未覆盖外部修改", "该皮肤在另一窗口中已改变，请重新打开管理器。", parent=self.top
            )
            return
        if self.in_creator:
            state = {**self.pack.state, "animation": self.anim}
            save_json(self.pack.state_path, state)
            self.pack.state = state
            self.finish()
            return

        from skin_creator import Project

        self.stage.stop()
        self.top.configure(cursor="watch")
        self.top.update_idletasks()
        try:
            project = Project(self.studio, self.pack)
            try:
                project.pack.state["animation"] = self.anim
                project.pack.save()
                title = new_name or self.pack.state["pack"]["name"]
                pack, _ = project.publish(
                    title, False, overwrite=new_name is None, motion_only=True
                )
            finally:
                project.close()
        except Exception as exc:  # noqa: BLE001 - retain unsaved settings for retry
            self.top.configure(cursor="")
            self.stage.pack = self.pack
            self.stage.render_action(self.selected_action())
            messagebox.showerror("无法保存动作", str(exc)[:800], parent=self.top)
            return
        self.finish()
        uid = pack.directory.name
        self.studio.packs[uid] = pack
        self.app.gallery.forget(uid)
        self.app.pack_rows(uid)
        self.app.details()
        self.app.status.set(
            "已另存为新皮肤，原绑定未改动。"
            if new_name
            else "动作与适配已覆盖保存，原绑定保留。部署后生效。"
        )

    def cancel(self):
        if not self.dirty or messagebox.askyesno(
            "放弃修改", "放弃未保存的适配和动作？", parent=self.top
        ):
            self.finish()

    def finish(self):
        self.stage.stop()
        self.top.destroy()
