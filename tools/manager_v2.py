"""Portable 2.0 workspace, sandbox checks and Steam deployment."""

import json
import os
import queue
import re
import sys
import threading
import tkinter as tk
import traceback
from collections import Counter
from functools import lru_cache
from pathlib import Path
from tkinter import filedialog, messagebox, ttk

import live_deploy
from bazaar_skin_manager import MANAGER_VERSION
from checks_ui import Checks
from creator_ui import Creator
from library_ui import Gallery, Settings
from mod_studio_core import CATALOG_PATH, adapter_registry
from PIL import Image, ImageTk
from preview_page import Audition, Stage
from scene_editor import SceneEditor
from skin_projection import SCENES
from studio_v2 import Studio, key, save_json
from v2_paths import DATA

HERO = {
    "Vanessa": "海盗",
    "Dooley": "机器人",
    "Jules": "朱尔斯",
    "Karnok": "卡诺克",
    "Mak": "马克",
    "Pygmalien": "皮格",
    "Stelle": "斯黛尔",
    "Hero8": "双龙",
}
LABELS = dict(zip(SCENES, ("主菜单", "对战入场", "过天", "结算")))
TEAL = "#0d716c"
INK = "#142c3a"
BG = "#eef3f5"


@lru_cache(maxsize=1)
def skin_names():
    """Use the same adapter labels and default names as the original skin picker."""
    catalog = json.loads(CATALOG_PATH.read_text(encoding="utf-8-sig"))
    defaults = {
        (h["id"], s["id"]): s["display_name"]
        for h in catalog["heroes"]
        for s in h.get("skins", [])
    }
    names = {}
    for record in adapter_registry().records:
        hero, skin = record.hero, record.skin
        name = record.payload.get("display_name") or defaults.get((hero, skin), "")
        name = re.sub(r"<br\s*/?>", "", name, flags=re.IGNORECASE)
        name = re.sub(r"\s*（\d+/[A-Z]）$", "", name).strip()
        if name == "默认":
            name = "默认皮肤"
        names[hero + "|" + skin] = name or skin.rsplit("_", 1)[-1]
    counts = Counter((k.split("|")[0], v) for k, v in names.items())
    for k, v in names.items():
        if counts[k.split("|")[0], v] > 1:
            names[k] = f"{v}（{k.rsplit('_', 1)[-1]}）"
    return names


def describe(slot):
    hero, skin = slot.split("|", 1)
    name = skin_names().get(slot) or skin.rsplit("_", 1)[-1]
    return f"{HERO.get(hero, hero)} · {name}"


def slot_order(slot):
    hero, skin = slot.split("|", 1)
    return HERO.get(hero, hero), skin


class Window:
    def __init__(self, root):
        self.root = root
        self.studio = Studio()
        self.studio.migrate()
        self.busy = False
        self.product = "大巴扎皮肤管理器"
        self.version = MANAGER_VERSION
        self.root.title(self.product)
        self.root.geometry("1260x816")
        self.root.minsize(1080, 738)
        self.root.configure(bg=BG)
        self.root.report_callback_exception = self.error
        self.root.protocol("WM_DELETE_WINDOW", self.close)
        root.option_add("*Font", "{Microsoft YaHei UI} 10")
        style = ttk.Style()
        style.theme_use("clam")
        style.configure(
            "TButton",
            padding=(10, 6),
            background="#e1ebed",
            foreground=INK,
            borderwidth=0,
            font=("Microsoft YaHei UI", 10),
        )
        style.map("TButton", background=[("active", "#d1e3e8")])
        style.configure("Go.TButton", background=TEAL, foreground="white")
        style.map("Go.TButton", background=[("active", "#08514e")])
        style.configure(
            "Treeview",
            rowheight=29,
            borderwidth=0,
            font=("Microsoft YaHei UI", 10),
            background="white",
            foreground=INK,
        )
        style.map(
            "Treeview", background=[("selected", "#d4efeb")], foreground=[("selected", "#075752")]
        )
        style.configure(
            "Treeview.Heading",
            background=BG,
            foreground=INK,
            borderwidth=0,
            font=("Microsoft YaHei UI", 9, "bold"),
        )
        style.configure("Danger.TButton", foreground="#a23333", background="#fcebee")
        style.map("Danger.TButton", background=[("active", "#f9dce0")])
        style.configure("Pick.Treeview", rowheight=47, font=("Microsoft YaHei UI", 10))
        style.configure("TEntry", padding=(7, 6), fieldbackground="white")
        self.page = -1
        self.previewing = False
        self.creator = None
        self.pictures = {}
        self.tabs = {}
        header = tk.Frame(root, bg=INK, padx=20, height=66)
        header.pack(fill="x")
        header.pack_propagate(False)
        mark = tk.Canvas(header, bg=INK, width=35, height=38, highlightthickness=0)
        mark.pack(side="left", padx=(0, 8))
        mark.create_polygon(17, 2, 33, 12, 33, 28, 17, 37, 1, 28, 1, 12, fill="#37baa4")
        mark.create_polygon(17, 8, 27, 15, 17, 22, 7, 15, fill="white")
        mark.create_line(7, 21, 17, 28, 27, 21, fill="white", width=2)
        tk.Label(
            header, text=self.product, bg=INK, fg="white", font=("Microsoft YaHei UI", 14, "bold")
        ).pack(side="left", padx=(0, 20))
        self.live_status = tk.StringVar()
        self.live_label = tk.Label(
            header,
            textvariable=self.live_status,
            bg=INK,
            fg="#99dad2",
            font=("Microsoft YaHei UI", 9),
        )
        self.live_label.pack(side="right")
        for page, title in (
            (2, "皮肤库"),
            (0, "角色绑定"),
            (1, "预览试听"),
            (3, "皮肤制作"),
            (4, "设置与诊断"),
        ):
            holder = tk.Frame(header, bg=INK)
            holder.pack(side="left", fill="y", padx=2)
            line = tk.Frame(holder, height=3, bg=INK)
            line.pack(fill="x", side="bottom")
            btn = tk.Button(
                holder,
                text=title,
                bg=INK,
                fg="#c2d2db",
                font=("Microsoft YaHei UI", 10, "bold"),
                activebackground="#254454",
                activeforeground="white",
                relief="flat",
                borderwidth=0,
                padx=15,
                cursor="hand2",
                command=lambda n=page: self.switch(n),
            )
            btn.pack(fill="both", expand=True)
            self.tabs[page] = (btn, line)
        self.status = tk.StringVar()
        bottom = tk.Frame(root, bg=BG, padx=20, pady=10)
        bottom.pack(side="bottom", fill="x")
        self.run = tk.Frame(bottom, bg=BG)
        self.run.pack(side="right")
        ttk.Button(self.run, text="仅测试", command=lambda: self.deploy("test")).pack(
            side="left", padx=4
        )
        self.restore_button = ttk.Button(
            self.run, text="取消部署", command=lambda: self.deploy("restore")
        )
        self.restore_button.pack(side="left", padx=4)
        self.launch_button = ttk.Button(
            self.run, text="启动游戏", command=lambda: self.deploy("launch")
        )
        self.launch_button.pack(side="left", padx=4)
        self.publish_button = ttk.Button(
            self.run, text="部署到游戏", style="Go.TButton", command=self.deploy
        )
        self.publish_button.pack(side="left", padx=4)
        self.refresh_live()
        tk.Label(
            bottom,
            textvariable=self.status,
            bg=BG,
            fg=TEAL,
            anchor="w",
            font=("Microsoft YaHei UI", 9),
        ).pack(side="left", fill="x", expand=True)
        self.content = tk.Frame(root, bg=BG)
        self.content.pack(fill="both", expand=True, padx=18, pady=(16, 0))
        self.gallery = Gallery(self, self.content, describe)
        self.settings = Settings(self, self.content)
        root.after_idle(self.settings.refresh_loader)
        self.workspace = main = tk.Frame(self.content, bg=BG)
        main.columnconfigure(0, weight=3, uniform="col")
        main.columnconfigure(1, weight=5, uniform="col")
        main.columnconfigure(2, weight=4, uniform="col")
        main.rowconfigure(0, weight=1)
        cards = []
        for i, title in enumerate(("选择皮肤", "角色槽位", "适配详情")):
            card = tk.Frame(main, bg="white", padx=12, pady=12)
            card.grid(column=i, row=0, sticky="nsew", padx=5)
            self.label(card, title, 13, True).pack(anchor="w", pady=(0, 10))
            cards.append(card)
        left, middle, right = cards
        self.panels = [middle, right]
        self.stage = Stage(self, main)
        self.voice = Audition(self, main, HERO)
        self.media_cards = [self.stage.frame, self.voice.frame]
        for col, card in enumerate(self.media_cards, 1):
            card.grid(column=col, row=0, sticky="nsew", padx=5)
            card.grid_remove()
        ttk.Button(left, text="返回皮肤库", command=lambda: self.switch(2)).pack(
            side="bottom", fill="x", pady=(10, 0)
        )
        self.library = ttk.Treeview(left, show="tree", selectmode="browse", style="Pick.Treeview")
        self.library.column("#0", width=164, minwidth=50, stretch=True)
        bar = ttk.Scrollbar(left, command=self.library.yview)
        self.library.configure(yscrollcommand=bar.set)
        bar.pack(side="right", fill="y")
        self.library.pack(fill="both", expand=True)
        self.filter = tk.StringVar(value="已绑定")
        filters = tk.Frame(middle, bg="white")
        filters.pack(fill="x", pady=(0, 8))
        self.add_button = ttk.Button(
            filters, text="＋ 新增绑定", style="Go.TButton", command=self.add_binding
        )
        self.add_button.pack(side="right", padx=(6, 0))
        options = ttk.Combobox(
            filters,
            width=11,
            textvariable=self.filter,
            values=["已绑定", "未绑定", "默认槽位", "全部槽位", *HERO.values()],
            state="readonly",
        )
        options.pack(side="left", fill="x", expand=True)
        options.bind("<<ComboboxSelected>>", lambda e: self.refresh())
        buttons = tk.Frame(middle, bg="white")
        buttons.pack(side="bottom", fill="x", pady=(9, 0))
        self.bind_button = ttk.Button(
            buttons, text="绑定所选", style="Go.TButton", command=lambda: self.bind(True)
        )
        self.bind_button.pack(side="left", expand=True, fill="x")
        self.unbind_button = ttk.Button(buttons, text="解除绑定", command=lambda: self.bind(False))
        self.unbind_button.pack(side="right", expand=True, fill="x", padx=(5, 0))
        self.slots = self.table(middle, [("角色 · 原版皮肤", 205), ("当前绑定", 127)], "extended")
        self.art = tk.Canvas(right, height=94, bg="#f1f6f7", highlightthickness=0)
        self.art.pack(fill="x")
        self.art.bind("<Configure>", lambda e: self.art.coords("art", e.width // 2, 47))
        self.title = self.label(right, "", 11, True)
        self.title.pack(anchor="w", fill="x", pady=(8, 4))
        self.title.bind("<Configure>", lambda e: self.title.configure(wraplength=max(160, e.width - 6)))
        self.caption = self.label(right, "", 9)
        self.caption.pack(anchor="w")
        self.scene = ttk.Treeview(
            right, columns=["s", "y", "xy"], show="headings", height=4, selectmode="none"
        )
        self.scene.pack(fill="x", pady=8)
        for col, label, width in zip(
            self.scene["columns"], ["场景", "缩放补偿", "目标位置  X / Y"], [72, 80, 124]
        ):
            self.scene.heading(col, text=label)
            self.scene.column(col, width=width, anchor="center", minwidth=45)
        self.label(right, "整套皮肤的站位参考", 9).pack(anchor="w")
        self.refs = [None] + sorted(self.studio.targets, key=slot_order)
        self.position = ttk.Combobox(
            right, state="readonly", values=["保留原包站位"] + [describe(k) for k in self.refs[1:]]
        )
        self.position.pack(fill="x", pady=(3, 8))
        adjust = tk.Frame(right, bg="white")
        adjust.pack(fill="x")
        self.label(adjust, "大小 %", 9).pack(side="left")
        self.size = ttk.Spinbox(adjust, from_=50, to=150, width=5)
        self.size.pack(side="left", padx=6)
        ttk.Button(adjust, text="保存校准", command=self.calibrate).pack(side="right")
        self.open_editor = ttk.Button(
            right, text="动作、头像与适配", style="Go.TButton", command=self.edit_scene
        )
        self.open_editor.pack(fill="x", pady=(8, 0))
        self.info = self.label(right, "", 9)
        self.info.pack(anchor="w", pady=(9, 0))
        self.pack_rows(next(iter(self.studio.bindings.values()), None))
        self.refresh()
        self.library.bind("<<TreeviewSelect>>", lambda e: self.show_pack())
        self.slots.bind("<<TreeviewSelect>>", lambda e: self.details())
        self.switch(2)
        root.bind("<Control-f>", self.find_skin)

    def find_skin(self, event=None):
        if self.page == 2 and self.root.grab_current() is None:
            self.gallery.entry.focus_set()
            self.gallery.entry.select_range(0, "end")
            return "break"

    def switch(self, page):
        if self.busy or self.page == page:
            return
        if page == 3:
            return self.create_skin()
        if self.creator is not None:
            self.creator.cancel()
            if self.creator is not None or self.page == page:
                return
        if page == 1 and not self.name:
            self.status.set("请先新建或导入皮肤。")
            return
        self.display(page)

    def display(self, page):
        if self.previewing:
            self.stage.stop()
            self.voice.stop()
        for child in self.content.pack_slaves():
            child.pack_forget()
        for idx, (btn, line) in self.tabs.items():
            selected = idx == page
            btn.configure(bg="#234354" if selected else INK, fg="white" if selected else "#c2d2db")
            line.configure(bg="#54debf" if selected else INK)
        self.page = page
        self.previewing = page == 1
        self.run.pack_forget()
        self.refresh_live()
        if page == 2:
            self.gallery.frame.pack(fill="both", expand=True)
            self.gallery.reveal()
            self.status.set(
                "双击皮肤预览和试听    ·    Ctrl + F 搜索    ·    选中卡片后按 F2 重命名"
            )
        elif page == 3:
            self.creator.top.pack(fill="both", expand=True)
            self.creator.entry.focus_set()
            self.status.set("保存到皮肤库后，可在「角色绑定」中分配槽位。")
        elif page == 4:
            self.settings.frame.pack(fill="both", expand=True)
            self.settings.refresh()
            self.status.set("回收站保存在本机，恢复皮肤不会改动游戏。")
        else:
            self.workspace.pack(fill="both", expand=True)
            for panel in self.panels if page else self.media_cards:
                panel.grid_remove()
            for panel in self.media_cards if page else self.panels:
                panel.grid()
            if page == 0:
                self.run.pack(side="right")
                self.status.set("按 Ctrl 多选槽位。调整绑定后，点击「部署到游戏」生效。")
                self.refresh()
                matched = [
                    k for k in self.slots.get_children() if self.studio.bindings.get(k) == self.name
                ]
                if matched:
                    self.slots.selection_set(matched[0])
                    self.slots.focus(matched[0])
                    self.slots.see(matched[0])
            self.show_pack()
            if self.name:
                self.library.see(self.name)

    def library_changed(self, selected, message):
        self.pack_rows(selected)
        self.refresh()
        self.refresh_live()
        if self.page != 2:
            self.switch(2)
        else:
            self.gallery.reveal()
        self.status.set(message)

    def label(self, parent, text, size=10, bold=False):
        return tk.Label(
            parent,
            text=text,
            bg="white",
            fg=INK if bold else "#486070",
            anchor="w",
            font=("Microsoft YaHei UI", size, "bold" if bold else "normal"),
        )

    def table(self, card, columns, mode):
        frame = tk.Frame(card, bg="white")
        frame.pack(fill="both", expand=True)
        table = ttk.Treeview(
            frame, columns=[name for name, _ in columns], show="headings", selectmode=mode
        )
        scroll = ttk.Scrollbar(frame, command=table.yview)
        table.configure(yscrollcommand=scroll.set)
        scroll.pack(side="right", fill="y")
        table.pack(side="left", fill="both", expand=True)
        for name, width in columns:
            table.heading(name, text=name, anchor="w")
            table.column(name, width=width, anchor="w")
        return table

    def pack_rows(self, selected=None):
        self.library.delete(*self.library.get_children())
        self.pictures.clear()
        for name, pack in self.studio.packs.items():
            image = self.gallery.icon(name).resize((36, 36), Image.Resampling.LANCZOS)
            self.pictures[name] = ImageTk.PhotoImage(image)
            self.library.insert(
                "", "end", name, text="  " + pack.state["pack"]["name"], image=self.pictures[name]
            )
        if not self.studio.packs:
            return
        selected = selected or next(iter(self.studio.packs))
        self.library.selection_set(selected)
        self.library.see(selected)

    @property
    def name(self):
        return next(iter(self.library.selection()), None)

    def open_checks(self):
        if not self.busy:
            self.checks = Checks(self, describe)

    def add_binding(self):
        if self.busy:
            return
        self.filter.set("未绑定")
        self.refresh()
        self.slots.focus_set()

    def refresh(self):
        before = self.slots.selection()
        self.slots.delete(*self.slots.get_children())
        mode = self.filter.get()
        adding = mode == "未绑定"

        def order(item):
            return (adding and not item[1]["skin"].endswith("_01/A"), slot_order(item[0]))

        for slot, target in sorted(self.studio.targets.items(), key=order):
            bound = self.studio.bindings.get(slot)
            if (adding and bound) or (mode == "已绑定" and not bound):
                continue
            if mode == "默认槽位" and not target["skin"].endswith("_01/A"):
                continue
            if mode in HERO.values() and mode != HERO.get(target["hero"]):
                continue
            title = (
                self.studio.packs[bound].state["pack"]["name"]
                if bound
                else ("默认槽位 · 空闲" if target["skin"].endswith("_01/A") else "空闲")
            )
            self.slots.insert("", "end", slot, values=(describe(slot), title))
        children = self.slots.get_children()
        if not children and self.filter.get() == "已绑定":
            self.filter.set("默认槽位")
            return self.refresh()
        self.bind_button.configure(
            text="确认新增" if adding else "绑定所选", state="normal" if children else "disabled"
        )
        self.unbind_button.configure(state="disabled" if adding else "normal")
        if adding:
            self.status.set(
                f"有 {len(children)} 个空位。选好左侧皮肤和空位，点「确认新增」。"
                if children
                else "全部槽位均已绑定。"
            )
        match = [k for k in children if self.studio.bindings.get(k) == self.name]
        selection = [s for s in before if s in children] or match[:1] or children[:1]
        self.slots.selection_set(selection)
        if selection:
            self.slots.focus(selection[0])
            self.slots.see(selection[0])
        self.details()

    def show_pack(self):
        if self.page == 2:
            self.gallery.show_info()
            self.gallery.schedule()
            return
        if self.page not in (0, 1):
            return
        if not self.name:
            self.art.delete("all")
            self.details()
            return
        pack = self.studio.packs[self.name]
        if self.previewing:
            self.status.set("预览与试听使用本地皮肤包，切换试听角色不改变绑定。")
            chosen = self.slots.selection()
            hero = (
                self.studio.targets[chosen[0]]["hero"] if chosen else pack.state["target"]["hero"]
            )
            if self.stage.pack is not None and self.voice.hero.current() >= 0:
                hero = list(self.voice.targets)[self.voice.hero.current()]
            self.voice.stop()
            self.stage.load(pack)
            self.voice.load(pack, hero)
            return
        self.art.delete("all")
        path = pack.visual_path("portrait_gameplay") or pack.visual_path("standing_overlay")
        if path and path.is_file() and path.resolve().is_relative_to(pack.directory):
            try:
                with Image.open(path) as img:
                    img.thumbnail((260, 90), Image.Resampling.LANCZOS)
                    self.photo = ImageTk.PhotoImage(img)
                    self.art.create_image(
                        self.art.winfo_width() // 2, 47, image=self.photo, tags="art"
                    )
            except (OSError, ValueError, Image.DecompressionBombError):
                self.art.create_text(130, 47, text="图片异常，请运行皮肤体检", fill="#935304")
        a = pack.state["animation"]
        ref = a.get("position_reference_v2")
        self.position.current(self.refs.index(key(ref)) if ref else 0)
        self.size.set(a.get("size_percent_v2", 100))
        self.details()

    def details(self):
        if self.busy:
            return
        self.scene.delete(*self.scene.get_children())
        chosen = self.slots.selection()
        if not chosen or not self.library.selection():
            self.title.configure(text="没有可用槽位" if self.name else "请先在皮肤库中添加皮肤")
            self.info.configure(text="")
            self.caption.configure(text="")
            self.open_editor.configure(state="disabled")
            return
        slot = self.slots.focus() if self.slots.focus() in chosen else chosen[0]
        self.title.configure(text=f"{describe(slot)}   ·   {len(chosen)} 个已选")
        plan = self.studio.preview(self.name, slot)
        self.open_editor.configure(state="normal" if plan else "disabled")
        if not plan:
            self.caption.configure(text="静态皮肤，无骨骼参数")
            self.info.configure(text="保留原包图像和语音")
            return
        first = next(iter(plan.values()))
        self.caption.configure(
            text=f"主模型系数  {first['scale_multiplier']:.4f}    /    共 {len(plan)} 个模型"
        )
        for s in SCENES:
            x, y = first["scene_anchors"][s]
            sy = first["scene_scale_ratios"][s][1]
            self.scene.insert("", "end", values=(LABELS[s], f"{sy:.3f}×", f"{x:.2f} / {y:.2f}"))
        self.info.configure(text="保存后应用到这套皮肤的所有绑定")

    def create_skin(self, copy=False):
        if self.busy or (copy and not self.library.selection()):
            return
        if self.creator is not None:
            return self.creator
        self.creator = Creator(self, describe, self.studio.packs[self.name] if copy else None)
        self.display(3)
        return self.creator

    def edit_scene(self):
        if not self.busy and self.name:
            SceneEditor(self, describe)

    def calibrate(self):
        if self.busy or not self.name:
            return
        self.studio.calibrate(self.name, self.refs[self.position.current()], int(self.size.get()))
        self.show_pack()
        self.status.set("已保存皮肤校准。下次部署时生效。")

    def bind(self, add):
        if self.busy or not self.slots.selection() or (add and not self.name):
            return
        slots = self.slots.selection()
        adding = self.filter.get() == "未绑定"
        if adding and (not add or any(s in self.studio.bindings for s in slots)):
            return
        self.studio.bind(self.name if add else None, slots)
        self.refresh_live()
        if adding:
            self.filter.set("已绑定")
        self.refresh()
        self.status.set(
            f"已{'绑定' if add else '解除'} {len(slots)} 个槽位，共 {len(self.studio.bindings)} 个绑定。部署后生效。"
        )

    def load(self):
        if self.busy:
            return
        path = filedialog.askopenfilename(filetypes=[("皮肤包", "*.zip")])
        if path:
            self.library_changed(self.studio.import_pack(Path(path)), "已导入皮肤，尚未绑定。")

    def export(self):
        if self.busy or not self.name:
            return
        path = self.studio.export_pack(self.name)
        self.status.set("已导出到 data-v2 / exports")
        os.startfile(path.parent)

    def refresh_live(self):
        for button in self.run.winfo_children():
            button.configure(state="normal")
        try:
            record = live_deploy.state()
        except (OSError, ValueError):
            self.live_status.set("部署记录读取失败")
            for button in (self.publish_button, self.restore_button, self.launch_button):
                button.configure(state="disabled")
            return
        if "pending" in record:
            self.live_status.set("Steam  ·  上次操作中断")
            self.publish_button.configure(state="disabled")
            self.launch_button.configure(state="disabled")
            self.restore_button.configure(text="恢复中断操作")
        else:
            self.restore_button.configure(text="取消部署", state="normal" if record else "disabled")
            self.live_status.set(
                f"已部署 {record['count']}   /   当前绑定 {len(self.studio.bindings)}"
                if record
                else "Steam  ·  尚未部署"
            )

    def deploy(self, mode="live"):
        if self.busy:
            return
        if mode in ("test", "live") and not self.studio.bindings:
            self.status.set("请先绑定至少一个槽位。")
            return
        self.busy = True
        for button in self.run.winfo_children():
            button.configure(state="disabled")
        self.status.set("正在检查游戏和部署状态…" if mode != "test" else "正在生成测试副本…")
        result = queue.Queue()

        def work():
            try:
                if mode == "test":
                    record = self.studio.deploy()
                    if record.get("deployment_warnings"):
                        result.put(("warning", "\n".join(record["deployment_warnings"])))
                        return
                    msg = f"测试完成，生成 {record['compiled']} 包，命中缓存 {record['cache_hits']} 包。"
                elif mode == "launch":
                    live_deploy.manager.launch_game()
                    msg = "已请求 Steam 启动游戏。"
                elif mode == "restore":
                    msg = live_deploy.restore(live_deploy.find_game())
                else:
                    game = live_deploy.find_game()
                    changed = live_deploy.publish(
                        self.studio, game, lambda message: result.put(("progress", message))
                    )
                    stats = self.studio.last_release
                    msg = (
                        f"更新 {stats['updated']} 包 · 复用 {stats['reused']} 包 · 移除 {stats['removed']} 包 · 写入 {changed} 个文件"
                        if changed
                        else "当前方案与游戏一致，已跳过写入。"
                    )
                    if stats.get("loader"):
                        msg = "BepInEx 已安装并校验  ·  " + msg
                result.put(("done", msg))
            except Exception as exc:
                result.put(
                    (
                        "error",
                        (
                            "可用内存不足，请关闭占用大量内存的程序后重试。"
                            if isinstance(exc, MemoryError)
                            else str(exc),
                            traceback.format_exc(),
                        ),
                    )
                )

        def finish():
            try:
                kind, value = result.get_nowait()
            except queue.Empty:
                self.root.after(180, finish)
                return
            if kind == "progress":
                self.status.set(value)
                self.root.after(100, finish)
                return
            self.busy = False
            self.refresh_live()
            if kind == "error":
                self.status.set("操作未完成，详见 data-v2 / error.log")
                (DATA / "error.log").write_text(value[1], encoding="utf8")
                messagebox.showerror("操作未完成", value[0][-900:])
            elif kind == "warning":
                self.status.set("测试有警告，请查看详情。")
                messagebox.showwarning("测试部署", value)
            else:
                self.status.set(value)
            self.details()

        threading.Thread(target=work).start()
        self.root.after(180, finish)

    def close(self):
        if self.creator is not None:
            self.creator.cancel()
            if self.creator is not None:
                return
        if self.busy:
            self.status.set("操作进行中，请等待完成后再关闭。")
        else:
            self.stage.stop()
            self.voice.stop()
            self.root.destroy()

    def error(self, typ, value, tb):
        if "--self-test" in sys.argv:
            raise value
        messagebox.showerror(self.product, str(value)[:800])


def main():
    root = tk.Tk()
    root.withdraw()
    from first_run import initialize, ready

    if not ready():
        if "--self-test" in sys.argv:
            path = sys.argv[sys.argv.index("--game-dir") + 1] if "--game-dir" in sys.argv else None
            initialize(lambda *_: None, threading.Event(), path)
        else:
            from first_run_ui import setup

            if not setup(root):
                root.destroy()
                return
    window = Window(root)
    if "--self-test" in sys.argv:
        root.update()
        window.filter.set("全部槽位")
        window.refresh()
        root.update()
        report = dict(
            packs=len(window.library.get_children()),
            slots=len(window.slots.get_children()),
            bindings=len(window.studio.bindings),
            scenes=len(window.scene.get_children()),
        )
        if "--test-checks" in sys.argv:
            import time

            window.add_button.invoke()
            root.update()
            report["empty_slots"] = len(window.slots.get_children())
            assert not set(window.slots.get_children()).intersection(window.studio.bindings)
            window.checks_button.invoke()
            checks = window.checks
            for index in (0, 3):
                if index:
                    checks.picker.current(index)
                    checks.scan()
                until = time.monotonic() + 45
                while checks.busy and time.monotonic() < until:
                    root.update()
                    time.sleep(0.025)
                assert not checks.busy and checks.rows and all(r[1] != "检查" for r in checks.rows)
                report["health" if index else "diagnostics"] = len(checks.rows)
            checks.close()
            window.filter.set("全部槽位")
            window.refresh()
        if "--test-media" in sys.argv:
            import time

            window.switch(1)
            deadline = time.monotonic() + 18
            while len(window.stage.frames) < 2 and time.monotonic() < deadline:
                root.update()
                time.sleep(0.02)
            if len(window.stage.frames) < 2:
                raise RuntimeError(window.stage.message.cget("text"))
            report["motion_frames"] = len(window.stage.frames)
            report["voice_rows"] = len(window.voice.table.get_children())
            window.voice.volume.set(0)
            window.voice.begin()
            if not window.voice.player.active:
                raise RuntimeError(window.status.get())
            window.switch(0)
            if window.voice.player.active:
                raise RuntimeError("Voice did not stop")
        if "--test-editors" in sys.argv:
            import time
            import wave
            from tempfile import TemporaryDirectory

            from voice_editor import VoiceEditor, convert_voice

            with TemporaryDirectory() as tmp:
                src = Path(tmp) / "stereo.wav"
                with wave.open(str(src), "wb") as dest:
                    dest.setparams((2, 2, 44100, 0, "NONE", "not compressed"))
                    dest.writeframes(bytes(4410 * 4))
                convert_voice(src, Path(tmp) / "mono.wav")
            window.switch(1)
            root.update()
            editor = VoiceEditor(window.voice)
            report["events"] = len(editor.draft.events)
            editor.finish()
            window.switch(0)
            fit = SceneEditor(window, describe)
            fit.choose_scene(1)
            fit.values["x"].set(0.33)
            deadline = time.monotonic() + 18
            while len(fit.stage.frames) < 2 and time.monotonic() < deadline:
                root.update()
                time.sleep(0.02)
            if len(fit.stage.frames) < 2:
                raise RuntimeError(fit.stage.message.cget("text"))
            report["fit_frames"] = len(fit.stage.frames)
            report["action_fields"] = len(fit.boxes)
            fit.finish()
        if "--test-creator" in sys.argv:
            before = dict(window.studio.bindings)
            creator = window.create_skin()
            root.update()
            creator.use_image(Image.new("RGBA", (360, 480), "#176663"))
            creator.fill()
            creator.size = 256, 256
            assert creator.preview("portrait_gameplay").getbbox()
            report["creation_images"] = len(creator.project.crops)
            creator.finish()
            assert before == window.studio.bindings
        if "--test-skel" in sys.argv:
            i = sys.argv.index("--test-skel")
            creator = window.create_skin()
            try:
                work, names = creator.project.prepare_model(Path(sys.argv[i + 1]))
                report["skel"] = creator.project.accept_model(work, sys.argv[i + 2])
                report["skel_actions"] = len(names)
                if "--test-portrait" in sys.argv:
                    import time

                    from portrait_ui import PortraitEditor
                    from preview_media import MotionSource

                    creator.refresh()
                    editor = PortraitEditor(creator, None)
                    until = time.monotonic() + 20
                    while not editor.stage.frames and time.monotonic() < until:
                        root.update()
                        time.sleep(0.02)
                    if not editor.stage.frames:
                        raise RuntimeError(editor.stage.message.cget("text"))
                    settings = dict(editor.camera, action=editor.stage.choices.get(), fps=30)
                    editor.close()
                    creator.project.configure_portrait(settings)
                    (poster,) = MotionSource().frames(
                        creator.project.pack,
                        settings["action"],
                        threading.Event(),
                        portrait=settings,
                    )
                    report["live_portrait"] = dict(
                        action=settings["action"], bounds=poster.getbbox()
                    )
                    assert poster.getbbox() and poster.getpixel((0, 0))[3] == 0
            finally:
                creator.finish()
        if "--test-deploy" in sys.argv:
            r = window.studio.deploy()
            report.update(spine=len(r["spine_replacements"]), warnings=r.get("deployment_warnings"))
        save_json(DATA / "self-test.json", report)
        root.destroy()
        return
    root.deiconify()
    root.update_idletasks()
    from update_install import acknowledge

    acknowledge()
    root.after(150, window.updates.startup)
    root.mainloop()


if __name__ == "__main__":
    try:
        if sys.argv[1:2] == ["--apply-update"]:
            from update_install import run_helper

            run_helper(MANAGER_VERSION)
        else:
            main()
    except Exception:
        if DATA.is_dir() and DATA.resolve() == DATA:
            try:
                (DATA / "startup-error.log").write_text(traceback.format_exc(), encoding="utf8")
            except OSError:
                pass
        if "--self-test" not in sys.argv and "--update-ready" not in sys.argv:
            messagebox.showerror("启动失败", traceback.format_exc()[-600:])
        if "--update-ready" in sys.argv:
            sys.exit(1)
        raise
