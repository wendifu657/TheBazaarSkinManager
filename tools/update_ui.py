"""Non-blocking update checks and an opt-in, modal installer."""

import queue
import sys
import threading
import tkinter as tk
from pathlib import Path
from tkinter import messagebox, ttk
from urllib.error import URLError

from online_update import (
    TARGETS,
    WORK,
    Cancelled,
    RangeUnavailable,
    assemble,
    latest,
    plan,
    workspace,
    write,
)
from update_install import prepare
from v2_paths import HOME


def mb(size):
    return f"{size / 1048576:.2f} MB"


def reason(error):
    if isinstance(error, URLError):
        return "连接 GitHub 失败，请稍后重试。"
    return str(error)[:180]


class Updates:
    def __init__(self, app, parent, caption):
        self.app = app
        self.root = app.root
        self.exe = Path(sys.executable).resolve()
        self.active = False
        self.disabled = HOME / WORK / "manual-only"
        self.auto = tk.BooleanVar(value=not self.disabled.exists())
        caption(parent, "在线更新", 13, True).pack(anchor="w", pady=(16, 4))
        row = tk.Frame(parent, bg="white")
        row.pack(fill="x")
        self.button = ttk.Button(row, text="检查更新", command=self.check)
        self.button.pack(side="left")
        tk.Checkbutton(
            row,
            text="启动时检查",
            bg="white",
            activebackground="white",
            variable=self.auto,
            command=self.toggle,
        ).pack(side="left", padx=12)
        self.info = caption(
            parent, "GitHub Releases  ·  稳定版", 9, color="#607683", wraplength=310, justify="left"
        )
        self.info.pack(fill="x", pady=(4, 0))

    def toggle(self):
        if self.auto.get():
            self.disabled.unlink(missing_ok=True)
        else:
            workspace(HOME)
            write(self.disabled, b"manual")

    def startup(self):
        if "--update-rollback" in sys.argv:
            messagebox.showwarning("已回退", "新版未正常启动，已恢复原程序。", parent=self.root)
        elif "--update-ready" in sys.argv:
            self.app.status.set("管理器已更新至 " + self.app.version + "，游戏部署未改变。")
        elif self.auto.get() and getattr(sys, "frozen", False):
            self.root.after(2000, lambda: self.check(True))

    def check(self, quiet=False):
        if self.active or self.app.busy:
            return
        self.active = True
        self.button.configure(state="disabled")
        self.info.configure(text="正在检查 GitHub 稳定版…")
        q = queue.Queue()

        def work():
            try:
                raw = latest()
                if raw is None:
                    q.put(("暂未找到正式版更新清单。", None))
                else:
                    job = plan(raw, self.app.version, self.exe)
                    q.put((f"可更新到 {job.item['version']}" if job else "已是最新稳定版。", job))
            except Exception as e:  # noqa: BLE001 - relay worker errors to Tk
                q.put((reason(e), None))

        def poll():
            try:
                text, job = q.get_nowait()
            except queue.Empty:
                self.root.after(150, poll)
                return
            self.active = False
            self.info.configure(text=text)
            self.button.configure(state="normal")
            if job:
                if (
                    self.app.busy
                    or self.app.creator
                    or self.root.grab_current()
                    or (quiet and self.app.page != 2)
                ):
                    self.app.status.set(text + "，请在「设置与诊断」检查更新。")
                    return
                self.offer(job)

        threading.Thread(target=work, daemon=True).start()
        self.root.after(100, poll)

    def offer(self, job):
        item = job.item
        if not getattr(sys, "frozen", False) or self.exe.name not in TARGETS:
            messagebox.showinfo(
                "在线更新",
                "请用「大巴扎皮肤管理器.exe」或「BazaarSkinManager.exe」启动正式版。",
                parent=self.root,
            )
            return
        top = tk.Toplevel(self.root, bg="white", padx=24, pady=22)
        top.title("大巴扎皮肤管理器 · 在线更新")
        top.transient(self.root)
        top.resizable(False, False)
        top.geometry(f"+{self.root.winfo_rootx() + 230}+{self.root.winfo_rooty() + 110}")
        top.grab_set()

        def label(text, size=10, bold=False):
            widget = tk.Label(
                top,
                text=text,
                anchor="w",
                bg="white",
                fg="#142c3a",
                font=("Microsoft YaHei UI", size, "bold" if bold else "normal"),
            )
            widget.pack(fill="x", pady=4)
            return widget

        label(f"发现新版本   {self.app.version}   →   {item['version']}", 15, True)
        label(
            f"下载 {mb(job.transfer)}     复用 {mb(item['size'] - job.transfer)}     完整程序 {mb(item['size'])}"
        )
        box = tk.Text(
            top,
            width=57,
            height=8,
            wrap="word",
            relief="flat",
            padx=10,
            pady=10,
            bg="#eef3f5",
            fg="#142c3a",
        )
        box.insert("1.0", item["notes"] or "此版本没有更新说明。")
        box.configure(state="disabled")
        box.pack(fill="x", pady=8)
        info = label("更新后自动重启管理器，保留皮肤、绑定和游戏部署。", 9)
        bar = ttk.Progressbar(top, mode="determinate")
        bar.pack(fill="x", pady=8)
        row = tk.Frame(top, bg="white")
        row.pack(fill="x")
        cancel = threading.Event()

        def close():
            if self.active:
                cancel.set()
                info.configure(text="正在取消…")
            else:
                top.destroy()

        top.protocol("WM_DELETE_WINDOW", close)
        go = ttk.Button(row, text="立即更新", style="Go.TButton", command=lambda: install(False))
        go.pack(side="right")
        back = ttk.Button(row, text="稍后再说", command=close)
        back.pack(side="right", padx=8)

        def install(full):
            self.active = self.app.busy = True
            cancel.clear()
            back.configure(text="取消下载")
            go.configure(state="disabled")
            total = item["size"] if full else job.transfer
            bar.configure(maximum=max(1, total), value=0)
            info.configure(text="正在下载并校验…")
            q = queue.Queue()

            def work():
                try:
                    data = assemble(job, self.exe, lambda n: q.put(("progress", n)), cancel, full)
                    q.put(("result", data))
                except Exception as e:  # noqa: BLE001 - relay worker errors to Tk
                    q.put(("error", e))

            def poll():
                while True:
                    try:
                        kind, value = q.get_nowait()
                    except queue.Empty:
                        top.after(100, poll)
                        return
                    if kind != "progress":
                        break
                    bar.configure(value=value)
                    info.configure(text=f"正在下载    {mb(value)} / {mb(total)}")
                self.app.busy = self.active = False
                back.configure(text="稍后再说")
                go.configure(state="normal")
                if cancel.is_set() or isinstance(value, Cancelled):
                    info.configure(text="已取消，原程序未改变。")
                    return
                if isinstance(value, RangeUnavailable) and not full:
                    info.configure(text="当前网络不支持分段下载。")
                    if messagebox.askyesno(
                        "整包下载",
                        f"改为下载完整程序（{mb(item['size'])}）？",
                        parent=top,
                        default="no",
                    ):
                        install(True)
                    return
                if kind == "result":
                    try:
                        prepare(job, self.exe, value)
                    except Exception as e:  # noqa: BLE001 - relay worker errors to Tk
                        value = e
                    else:
                        top.destroy()
                        self.app.close()
                        return
                messagebox.showerror("更新未完成", reason(value), parent=top)
                info.configure(text="原程序未改变，可以重试。")

            threading.Thread(target=work, daemon=True).start()
            top.after(100, poll)
