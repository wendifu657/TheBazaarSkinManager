"""Standalone diagnostic view with on-demand background reads."""

import queue
import threading
import tkinter as tk
from datetime import datetime
from tkinter import ttk

from pack_checks import inspect_packs
from runtime_checks import runtime_report
from v2_paths import DATA


class Checks:
    def __init__(self, app, describe):
        self.app = app
        self.describe = describe
        self.rows = []
        self.busy = False
        win = self.window = tk.Toplevel(app.root, bg="#f0f4f5")
        win.title("诊断与体检   ·   " + app.product)
        win.geometry("920x620")
        win.minsize(765, 495)
        win.transient(app.root)
        win.grab_set()
        win.protocol("WM_DELETE_WINDOW", self.close)
        head = tk.Frame(win, bg="#142c3a", padx=16, pady=13)
        head.pack(fill="x")
        tk.Label(
            head,
            text="诊断与体检",
            font=("Microsoft YaHei UI", 14, "bold"),
            fg="white",
            bg="#142c3a",
        ).pack(side="left", padx=(0, 20))
        self.mode = tk.StringVar(value="运行时诊断")
        self.picker = ttk.Combobox(
            head,
            textvariable=self.mode,
            state="readonly",
            width=18,
            values=("运行时诊断", "当前皮肤体检", "绑定方案体检", "全部皮肤体检"),
        )
        self.picker.pack(side="left")
        self.picker.bind("<<ComboboxSelected>>", lambda e: self.scan())
        self.export_button = ttk.Button(head, text="保存报告", command=self.export)
        self.export_button.pack(side="right")
        self.refresh = ttk.Button(head, text="刷新", command=self.scan, style="Go.TButton")
        self.refresh.pack(side="left", padx=8)
        body = tk.Frame(win, bg="white", padx=14, pady=12)
        body.pack(fill="both", expand=True, padx=15, pady=15)
        bar = tk.Frame(body, bg="white")
        bar.pack(fill="x", pady=(0, 9))
        self.only = tk.BooleanVar(value=False)
        tk.Checkbutton(
            bar, variable=self.only, text="只看问题", bg="white", command=self.render
        ).pack(side="right")
        self.summary = app.label(bar, "", 11, True)
        self.summary.pack(side="left")
        self.detail = tk.Text(
            body,
            height=5,
            wrap="word",
            bg="#edf5f6",
            fg="#213b48",
            relief="flat",
            padx=12,
            pady=8,
            font=("Microsoft YaHei UI", 10),
        )
        self.detail.pack(side="bottom", fill="x", pady=(10, 0))
        self.table = app.table(body, [("状态", 74), ("检查项", 105), ("结果", 530)], "browse")
        for c in ("状态", "检查项"):
            self.table.column(c, stretch=False)
        for k, color in (
            ("正常", "#07675f"),
            ("错误", "#b13236"),
            ("注意", "#935304"),
            ("信息", "#426477"),
        ):
            self.table.tag_configure(k, foreground=color)
        self.table.bind("<<TreeviewSelect>>", self.show)
        self.scan()

    def close(self):
        if not self.busy:
            self.window.destroy()
        else:
            self.summary.configure(text="正在检查，请稍候…")

    def note(self, text):
        self.detail.configure(state="normal")
        self.detail.delete("1.0", "end")
        self.detail.insert("end", text)
        self.detail.configure(state="disabled")

    def show(self, event=None):
        selected = self.table.selection()
        if selected:
            row = self.rows[int(selected[0])]
            self.note(row[2] + "\n" + row[3])

    def render(self):
        self.table.delete(*self.table.get_children())
        for idx, (status, area, summary, _) in enumerate(self.rows):
            if self.only.get() and status not in ("错误", "注意"):
                continue
            self.table.insert("", "end", str(idx), values=(status, area, summary), tags=(status,))
        children = self.table.get_children()
        if children:
            self.table.selection_set(children[0])
            self.show()
        elif not self.busy:
            self.note("当前筛选下没有记录。")

    def scan(self):
        if self.busy:
            return
        self.busy = True
        self.rows = []
        self.render()
        self.summary.configure(
            text="正在读取本地记录…"
            if self.mode.get() == "运行时诊断"
            else "正在核对皮肤资源和适配…"
        )
        self.note("此检查不会部署或修改皮肤。")
        self.refresh.configure(state="disabled")
        self.picker.configure(state="disabled")
        self.export_button.configure(state="disabled")
        mode = self.mode.get()
        studio = self.app.studio
        names = (
            ([self.app.name] if self.app.name else [])
            if mode == "当前皮肤体检"
            else list(dict.fromkeys(studio.bindings.values()))
            if mode == "绑定方案体检"
            else list(studio.packs)
        )
        result = queue.Queue()

        def work():
            try:
                result.put(
                    runtime_report(studio)
                    if mode == "运行时诊断"
                    else inspect_packs(studio, names, self.describe)
                )
            except Exception as exc:
                result.put([("错误", "检查", "读取失败", str(exc) or type(exc).__name__)])

        def finish():
            try:
                rows = result.get_nowait()
            except queue.Empty:
                self.window.after(100, finish)
                return
            self.busy = False
            self.refresh.configure(state="normal")
            self.picker.configure(state="readonly")
            self.export_button.configure(state="normal")
            self.rows = sorted(rows, key=lambda row: ("错误", "注意", "正常", "信息").index(row[0]))
            self.stamp = datetime.now()
            counts = [sum(r[0] == k for r in rows) for k in ("错误", "注意", "正常", "信息")]
            self.summary.configure(
                text=f"{counts[0]} 错误   /   {counts[1]} 注意   /   {counts[2]} 正常   /   {counts[3]} 信息    ·    {self.stamp:%H:%M:%S}"
            )
            self.render()

        threading.Thread(target=work, daemon=True).start()
        self.window.after(100, finish)

    def export(self):
        root = DATA / "reports"
        root.mkdir(exist_ok=True)
        name = f"{self.stamp:%Y%m%d-%H%M%S}-{self.mode.get()}.txt"
        path = root / name
        lines = [f"{self.mode.get()}    {self.stamp:%Y-%m-%d %H:%M:%S}"]
        lines.extend(
            f"[{s}] {area}   {summary}\n{detail}" for s, area, summary, detail in self.rows
        )
        path.write_text("\n\n".join(lines), "utf-8-sig")
        self.note(f"已保存全部 {len(self.rows)} 条记录\n{path}")
