"""Library gallery and recovery. Selection is shared with binding and media pages."""

import os
import tkinter as tk
from collections import Counter
from tkinter import font, messagebox, ttk

from PIL import Image, ImageDraw, ImageOps, ImageTk
from update_ui import Updates
from v2_paths import DATA, LIBRARY

INK = "#142c3a"
TEAL = "#0d716c"
MUTED = "#607683"
BG = "#eef3f5"
RED = "#a83333"
FACE = "Microsoft YaHei UI"


def caption(parent, text, size=10, bold=False, color=INK, **kwargs):
    return tk.Label(
        parent,
        text=text,
        font=(FACE, size, "bold" if bold else "normal"),
        fg=color,
        bg=parent["bg"],
        anchor="w",
        **kwargs,
    )


def rounded(cv, x, y, w, h, r, fill):
    points = [
        x + r,
        y,
        x + w - r,
        y,
        x + w,
        y,
        x + w,
        y + r,
        x + w,
        y + h - r,
        x + w,
        y + h,
        x + w - r,
        y + h,
        x + r,
        y + h,
        x,
        y + h,
        x,
        y + h - r,
        x,
        y + r,
        x,
        y,
    ]
    cv.create_polygon(points, fill=fill, smooth=True, splinesteps=16)


def lines(value, face, width, count):
    pieces = []
    current = ""
    for ch in value:
        if face.measure(current + ch) > width and current:
            if len(pieces) == count - 1:
                while current and face.measure(current + "…") > width:
                    current = current[:-1]
                return "\n".join(pieces + [current.rstrip() + "…"])
            pieces.append(current.strip())
            current = ""
        current += ch
    return "\n".join(pieces + [current.strip()])


def artwork(pack, detail=False):
    def get(slot):
        path = pack.visual_path(slot)
        if not path or not path.resolve().is_relative_to(pack.directory):
            return None
        try:
            with Image.open(path) as im:
                im.thumbnail((580, 580), Image.Resampling.LANCZOS)
                return im.convert("RGBA")
        except (OSError, ValueError, Image.DecompressionBombError):
            return None

    if not detail:
        face = get("portrait_small")
        if face:
            return face
    image = (
        get("portrait_gameplay")
        or get("standing_overlay")
        or get("portrait_small")
        or get("hero_select")
    )
    if image:
        back = get("portrait_background") if detail else None
        if back:
            bg = ImageOps.fit(back, image.size)
            bg.alpha_composite(image)
            return bg
        if not detail and image.getbbox():
            image = image.crop(image.getbbox())
    return image


class Gallery:
    def __init__(self, app, parent, describe):
        self.app = app
        self.describe = describe
        self.frame = body = tk.Frame(parent, bg=BG)
        self.cache = {}
        self.icons = {}
        self.large = {}
        self.items = []
        self.cards = {}
        self.redraw_id = None
        self.query = tk.StringVar()
        self.mode = tk.StringVar(value="全部皮肤")
        self.titlefont = font.Font(family=FACE, size=10, weight="bold")
        self.bigfont = font.Font(family=FACE, size=14, weight="bold")
        self.smallfont = font.Font(family=FACE, size=9)
        header = tk.Frame(body, bg=BG)
        header.pack(fill="x", pady=(0, 14))
        caption(header, "皮肤库", 17, True).pack(side="left")
        self.total = caption(header, "", 10, color=MUTED)
        self.total.pack(side="left", padx=12)
        ttk.Button(header, text="＋  新建皮肤", command=app.create_skin, style="Go.TButton").pack(
            side="right"
        )
        ttk.Button(header, text="导入 ZIP", command=app.load).pack(side="right", padx=8)
        self.sort = ttk.Combobox(
            header,
            textvariable=self.mode,
            width=10,
            state="readonly",
            values=("全部皮肤", "已绑定", "未绑定", "Spine 模型", "静态皮肤", "动态头像"),
        )
        self.sort.pack(side="right", padx=(10, 16))
        search = tk.Frame(header, bg="white", highlightthickness=1, highlightbackground="#d6e0e6")
        search.pack(side="right")
        caption(search, "搜索", 9, color=MUTED).pack(side="left", padx=(9, 5))
        self.entry = tk.Entry(search, textvariable=self.query, relief="flat", width=21, fg=INK)
        self.entry.pack(side="left", ipady=6)
        tk.Button(
            search,
            text="×",
            command=lambda: self.query.set(""),
            bg="white",
            fg=MUTED,
            relief="flat",
            bd=0,
            padx=8,
            cursor="hand2",
        ).pack(side="right")

        info = self.inspector = tk.Frame(body, bg="white", padx=18, pady=16, width=304)
        info.pack(side="right", fill="y", padx=(14, 0))
        info.pack_propagate(False)
        self.cover = tk.Canvas(info, highlightthickness=0, bg=INK, height=168)
        self.cover.pack(fill="x")
        self.name = caption(info, "", 14, True, justify="left", wraplength=266)
        self.name.pack(fill="x", pady=(11, 3))
        self.kind = caption(info, "", 9, color=TEAL)
        self.kind.pack(fill="x")
        self.controls = []
        foot = tk.Frame(info, bg="white")
        foot.pack(side="bottom", fill="x")

        def pair(text, fn, other, fn2, style="TButton", secondary="TButton"):
            row = tk.Frame(foot, bg="white")
            row.pack(fill="x", pady=(7, 0))
            for idx, (title, func, look) in enumerate(((text, fn, style), (other, fn2, secondary))):
                btn = ttk.Button(row, text=title, width=8, style=look, command=func)
                btn.pack(side="left", fill="x", expand=True, padx=(7 if idx else 0, 0))
                self.controls.append(btn)

        pair("预览与试听", lambda: app.switch(1), "角色绑定", lambda: app.switch(0), "Go.TButton")
        pair("编辑皮肤", lambda: app.create_skin(True), "导出 ZIP", app.export)
        pair("重命名", self.rename, "删除", self.remove, secondary="Danger.TButton")
        ttk.Separator(info).pack(fill="x", pady=(14, 9))
        self.target = caption(info, "", 10, True)
        self.target.pack(fill="x")
        self.bound = caption(info, "", 9, color=MUTED, wraplength=265, justify="left")
        self.bound.pack(fill="x", pady=(4, 0))
        self.identifier = caption(info, "", 9, color=MUTED, wraplength=264, justify="left")
        self.identifier.pack(fill="x", pady=(12, 0))
        grid = tk.Frame(body, bg=BG)
        grid.pack(fill="both", expand=True)
        self.canvas = cv = tk.Canvas(
            grid, bg=BG, highlightthickness=0, width=10, height=10, takefocus=True
        )
        scrollbar = ttk.Scrollbar(grid, command=cv.yview)
        cv.configure(yscrollcommand=scrollbar.set, yscrollincrement=14)
        scrollbar.pack(side="right", fill="y")
        cv.pack(fill="both", expand=True, padx=(0, 7))
        cv.bind("<Configure>", lambda e: self.schedule())
        cv.bind("<MouseWheel>", lambda e: cv.yview_scroll(-4 if e.delta > 0 else 4, "units"))
        cv.bind("<Button-1>", self.click)
        cv.bind("<Double-Button-1>", self.double)
        cv.bind("<Return>", lambda e: app.switch(1) if self.current() else None)
        cv.bind("<F2>", lambda e: self.rename())
        cv.bind("<Delete>", lambda e: self.remove())
        for key in ("Left", "Right", "Up", "Down"):
            cv.bind("<" + key + ">", self.arrow)
        self.entry.bind("<Return>", lambda e: self.canvas.focus_set())
        self.entry.bind("<Escape>", lambda e: self.query.set(""))
        self.query.trace_add("write", self.filter)
        self.mode.trace_add("write", self.filter)
        self.cover.bind("<Configure>", lambda e: self.show_info())

    def current(self):
        return self.app.name if self.app.name in self.items else None

    def match(self, uid, pack):
        anim = pack.state["animation"]
        count = self.counts.get(uid, 0)
        mode = self.mode.get()
        if mode == "已绑定" and not count or mode == "未绑定" and count:
            return False
        if mode == "Spine 模型" and anim["mode"] != "spine":
            return False
        if mode == "静态皮肤" and anim["mode"] == "spine":
            return False
        if mode == "动态头像" and not (anim.get("portrait_idle") or anim.get("portrait_spine")):
            return False
        query = self.query.get().strip().casefold()
        text = (
            pack.state["pack"]["name"]
            + " "
            + uid
            + " "
            + " ".join(f"{self.describe(k)} {k}" for k, v in self.app.studio.bindings.items() if v == uid)
        )
        return query in text.casefold()

    def filter(self, *_, reset=True):
        self.counts = Counter(self.app.studio.bindings.values())
        self.items = [uid for uid, p in self.app.studio.packs.items() if self.match(uid, p)]
        if self.items and self.app.name not in self.items and self.app.page == 2:
            self.select(self.items[0])
        if reset:
            self.canvas.yview_moveto(0)
        self.total.config(
            text=f"{len(self.items)} / {len(self.app.studio.packs)} 套"
            if self.mode.get() != "全部皮肤" or self.query.get()
            else f"{len(self.items)} 套"
        )
        self.show_info()
        self.schedule()

    def reveal(self):
        selected = self.app.name
        self.counts = Counter(self.app.studio.bindings.values())
        if selected and not self.match(selected, self.app.studio.packs[selected]):
            self.query.set("")
            self.mode.set("全部皮肤")
            self.app.library.selection_set(selected)
        self.filter(reset=False)
        self.canvas.after_idle(self.scroll_to_selection)

    def scroll_to_selection(self):
        if not self.current() or not self.frame.winfo_ismapped():
            return
        if self.redraw_id is not None:
            self.canvas.after_cancel(self.redraw_id)
            self.draw()
        if not self.cards or self.current() not in self.cards:
            return
        cv = self.canvas
        _, y, _, h = self.cards[self.current()]
        top = cv.canvasy(0)
        bottom = top + cv.winfo_height()
        if y < top or y + h > bottom:
            cv.yview_moveto(
                max(0, (y if y < top else y + h - cv.winfo_height() + 12) / self.height)
            )

    def forget(self, uid):
        for cache in (self.icons, self.large, self.cache):
            cache.pop(uid, None)

    def icon(self, uid):
        if uid not in self.icons:
            photo = artwork(self.app.studio.packs[uid])
            self.icons[uid] = photo if photo else Image.new("RGBA", (150, 150), "#314859")
        return self.icons[uid]

    def tile(self, uid, size):
        if uid not in self.cache or self.cache[uid][0] != size:
            art = ImageOps.fit(
                self.icon(uid), size, method=Image.Resampling.LANCZOS, centering=(0.5, 0.38)
            )
            base = Image.new("RGBA", size, "#273f50")
            base.alpha_composite(art)
            mask = Image.new("L", size)
            ImageDraw.Draw(mask).rounded_rectangle(
                (0, 0, size[0] - 1, size[1] + 10), radius=9, fill=255
            )
            base.putalpha(mask)
            self.cache[uid] = (size, ImageTk.PhotoImage(base))
        return self.cache[uid][1]

    def schedule(self):
        if self.redraw_id is None:
            self.redraw_id = self.canvas.after(20, self.draw)

    def draw(self):
        self.redraw_id = None
        cv = self.canvas
        width = cv.winfo_width()
        if width < 20 or self.app.page != 2:
            return
        cv.delete("all")
        self.cards = {}
        gap = 14
        self.cols = cols = max(2, (width + gap) // 192)
        card_w = (width - gap * (cols - 1)) // cols
        image_h = int(card_w * 0.85)
        card_h = image_h + max(74, 3 * self.titlefont.metrics("linespace") + 21)
        for i, uid in enumerate(self.items):
            x = (i % cols) * (card_w + gap)
            y = (i // cols) * (card_h + gap)
            self.cards[uid] = (x, y, card_w, card_h)
            selected = uid == self.current()
            rounded(cv, x, y, card_w, card_h, 12, TEAL if selected else "#dce6ea")
            rounded(
                cv, x + 2, y + 2, card_w - 4, card_h - 4, 10, "#e5f6f2" if selected else "white"
            )
            photo = self.tile(uid, (card_w - 6, image_h))
            cv.create_image(x + 3, y + 3, image=photo, anchor="nw")
            count = self.counts.get(uid, 0)
            if count:
                badge = f"已绑定 {count}"
                bw = self.smallfont.measure(badge) + 18
                rounded(cv, x + 10, y + 10, bw, 24, 9, TEAL)
                cv.create_text(
                    x + 10 + bw / 2, y + 22, text=badge, fill="white", font=self.smallfont
                )
            pack = self.app.studio.packs[uid]
            name = pack.state["pack"]["name"]
            cv.create_text(
                x + 12,
                y + image_h + 10,
                text=lines(name, self.titlefont, card_w - 24, 2),
                anchor="nw",
                font=self.titlefont,
                fill=INK,
            )
            a = pack.state["animation"]
            mode = "Spine" if a["mode"] == "spine" else "静态"
            if a.get("portrait_spine"):
                mode += "   ·   实时头像"
            elif a.get("portrait_idle"):
                mode += "   ·   序列帧头像"
            cv.create_text(
                x + 12, y + card_h - 10, text=mode, anchor="sw", font=self.smallfont, fill=MUTED
            )
        if not self.items:
            text = (
                "没有符合条件的皮肤"
                if self.app.studio.packs
                else "皮肤库为空，点击右上角导入或新建皮肤"
            )
            cv.create_text(width / 2, 120, text=text, fill=MUTED, font=self.bigfont)
        self.height = max(1, ((len(self.items) + cols - 1) // cols) * (card_h + gap))
        cv.configure(scrollregion=(0, 0, width, self.height))

    def hit(self, e):
        y = self.canvas.canvasy(e.y)
        for uid, (x, top, w, h) in self.cards.items():
            if x <= e.x < x + w and top <= y < top + h and uid in self.items:
                return uid
        return None

    def click(self, e):
        self.canvas.focus_set()
        uid = self.hit(e)
        if uid:
            self.select(uid)

    def double(self, e):
        uid = self.hit(e)
        if uid:
            self.select(uid)
            self.app.switch(1)

    def arrow(self, e):
        if not self.items:
            return
        index = self.items.index(self.current()) if self.current() else 0
        delta = {"Left": -1, "Right": 1, "Up": -self.cols, "Down": self.cols}[e.keysym]
        self.select(self.items[min(len(self.items) - 1, max(0, index + delta))])
        self.scroll_to_selection()
        return "break"

    def select(self, uid):
        self.app.library.selection_set(uid)
        self.app.library.see(uid)
        self.show_info()
        self.schedule()

    def show_info(self):
        uid = self.current()
        for btn in self.controls:
            btn.configure(state="normal" if uid else "disabled")
        cv = self.cover
        cv.delete("all")
        if not uid:
            self.name.configure(text="未选择皮肤")
            for label in [self.kind, self.identifier, self.bound, self.target]:
                label.configure(text="")
            return
        pack = self.app.studio.packs[uid]
        w = max(10, cv.winfo_width())
        h = max(10, cv.winfo_height())
        if uid not in self.large:
            self.large[uid] = artwork(pack, True)
        source = self.large[uid]
        if source:
            bg = ImageOps.fit(source, (w, h), centering=(0.5, 0.40))
            self.photo = ImageTk.PhotoImage(bg)
            cv.create_image(w // 2, h // 2, image=self.photo)
        else:
            cv.create_text(w // 2, h // 2, text="无封面", fill="white")
        name = pack.state["pack"]["name"]
        self.name.configure(text=lines(name, self.bigfont, 266, 2))
        a = pack.state["animation"]
        model = "Spine 模型" if a["mode"] == "spine" else "静态皮肤"
        self.kind.configure(
            text=model
            + "    /    "
            + str(len(pack.state["visual_slots"]))
            + " 项图片    /    v"
            + str(pack.state["pack"].get("version", "1.0"))
        )
        bound = [self.describe(k) for k, v in self.app.studio.bindings.items() if v == uid]
        self.target.configure(text=f"已绑定 {len(bound)} 个槽位" if bound else "尚未绑定")
        self.bound.configure(
            text="   ·   ".join(bound[:3]) + ("   …" if len(bound) > 3 else "")
            if bound
            else "可在「角色绑定」中选择槽位。"
        )
        self.identifier.configure(text=lines(uid, self.smallfont, 260, 2))

    def rename(self):
        uid = self.current()
        if not uid or self.app.busy:
            return
        app = self.app
        dialog = tk.Toplevel(app.root, bg="white", padx=22, pady=20)
        dialog.title("重命名皮肤")
        dialog.transient(app.root)
        dialog.resizable(False, False)
        dialog.grab_set()
        caption(dialog, "重命名皮肤", 14, True).pack(anchor="w")
        entry = ttk.Entry(dialog, width=42)
        entry.insert(0, app.studio.packs[uid].state["pack"]["name"])
        entry.selection_range(0, "end")
        entry.pack(fill="x", pady=(14, 6))
        entry.focus_set()
        hint = caption(dialog, "保留原有素材、皮肤 ID 和所有绑定。", 9, color=MUTED)
        hint.pack(anchor="w")

        def save(event=None):
            try:
                app.studio.rename_pack(uid, entry.get())
            except (ValueError, OSError, RuntimeError) as exc:
                hint.config(text=str(exc)[:60], fg=RED)
                return
            dialog.destroy()
            app.library_changed(uid, "已重命名，槽位绑定保持不变。")

        row = tk.Frame(dialog, bg="white")
        row.pack(fill="x", pady=(20, 0))
        ttk.Button(row, text="保存", style="Go.TButton", command=save).pack(side="right")
        ttk.Button(row, text="取消", command=dialog.destroy).pack(side="right", padx=8)
        dialog.bind("<Return>", save)
        dialog.bind("<Escape>", lambda e: dialog.destroy())
        dialog.update_idletasks()
        dialog.geometry(
            f"+{app.root.winfo_rootx() + (app.root.winfo_width() - dialog.winfo_width()) // 2}+{app.root.winfo_rooty() + 130}"
        )
        return dialog

    def remove(self):
        uid = self.current()
        if not uid or self.app.busy:
            return
        name = self.app.studio.packs[uid].state["pack"]["name"]
        slots = [self.describe(k) for k, v in self.app.studio.bindings.items() if v == uid]
        notice = f"将「{name}」移到回收站？\n\n"
        if slots:
            notice += (
                f"同时解除 {len(slots)} 个槽位的绑定\n"
                + "、".join(slots[:12])
                + (" 等" if len(slots) > 12 else "")
                + "\n\n"
            )
        notice += "不会修改游戏当前部署。可在「设置与诊断」恢复皮肤，恢复后需要重新绑定。"
        if not messagebox.askyesno(
            "删除皮肤", notice, icon="warning", default="no", parent=self.app.root
        ):
            return
        i = self.items.index(uid)
        rest = [n for n in self.items if n != uid]
        self.app.studio.delete_pack(uid)
        self.forget(uid)
        self.app.library_changed(
            rest[min(i, len(rest) - 1)] if rest else None,
            "已移入回收站。游戏内容将在下一次部署或取消部署时更新。",
        )


class Settings:
    def __init__(self, app, parent):
        self.app = app
        self.frame = body = tk.Frame(parent, bg=BG)
        caption(body, "设置与诊断", 17, True).pack(anchor="w", pady=(0, 14))
        about = tk.Frame(body, bg="white", padx=20, pady=16, width=362)
        about.pack(side="left", fill="y", padx=(0, 14))
        about.pack_propagate(False)
        caption(about, "本地文件", 13, True).pack(anchor="w")
        caption(about, str(DATA), 9, color=MUTED, wraplength=320, justify="left").pack(
            fill="x", pady=(6, 10)
        )
        for title, path in (
            ("打开皮肤目录", LIBRARY),
            ("打开导出目录", DATA / "exports"),
            ("打开数据目录", DATA),
        ):
            ttk.Button(about, text=title, command=lambda p=path: self.open(p)).pack(
                fill="x", pady=3
            )
        ttk.Separator(about).pack(fill="x", pady=18)
        caption(about, "诊断与体检", 13, True).pack(anchor="w")
        self.loader_label = caption(
            about,
            "正在检测 BepInEx…",
            9,
            color=MUTED,
            wraplength=312,
            justify="left",
        )
        self.loader_label.pack(fill="x", pady=(6, 10))
        app.checks_button = ttk.Button(
            about, text="打开诊断与体检", style="Go.TButton", command=app.open_checks
        )
        app.checks_button.pack(fill="x")
        app.updates = Updates(app, about, caption)
        caption(about, f"{app.product}    /    {app.version}", 9, color=MUTED).pack(
            side="bottom", anchor="w"
        )
        bin_panel = tk.Frame(body, bg="white", padx=20, pady=16)
        bin_panel.pack(fill="both", expand=True)
        head = tk.Frame(bin_panel, bg="white")
        head.pack(fill="x")
        self.head = caption(head, "回收站", 13, True)
        self.head.pack(side="left")
        self.button = ttk.Button(head, text="恢复所选", command=self.restore, style="Go.TButton")
        self.button.pack(side="right")
        caption(bin_panel, "恢复后回到皮肤库，不会自动绑定或部署。", 9, color=MUTED).pack(
            anchor="w", pady=(6, 16)
        )
        self.list = app.table(bin_panel, [("皮肤名称", 205), ("移入时间", 134)], "browse")
        self.list.bind(
            "<<TreeviewSelect>>",
            lambda e: self.button.configure(
                state="normal" if self.list.selection() else "disabled"
            ),
        )
        self.list.bind("<Return>", lambda e: self.restore())

    def open(self, path):
        path.mkdir(exist_ok=True, parents=True)
        os.startfile(path)

    def refresh_loader(self):
        import bepinex_live
        import live_deploy

        try:
            plan = bepinex_live.inspect(live_deploy.find_game().game_dir)
            self.loader_label.configure(text=plan.label, fg=MUTED if plan.files else TEAL)
        except (OSError, ValueError, RuntimeError):
            self.loader_label.configure(text="BepInEx 检测异常，请打开诊断查看详情", fg=RED)

    def refresh(self):
        self.refresh_loader()
        self.list.delete(*self.list.get_children())
        for token, (_, title, when) in self.app.studio.recycled().items():
            self.list.insert("", "end", token, values=(title, when.strftime("%Y-%m-%d %H:%M")))
        self.head.configure(text=f"回收站   {len(self.list.get_children())}")
        self.button.configure(state="disabled")

    def restore(self):
        if self.app.busy or not self.list.selection():
            return
        uid = self.app.studio.restore_pack(self.list.selection()[0])
        self.app.library_changed(uid, "已恢复到皮肤库，尚未绑定。")
