"""Small first-launch window; Steam I/O and verification run off the Tk thread."""

import queue
import threading
import tkinter as tk
from tkinter import filedialog, ttk

from first_run import Cancelled, SetupError, initialize
from v2_paths import DATA


def setup(root):
    top = tk.Toplevel(root, bg="white")
    top.title("大巴扎皮肤管理器")
    top.resizable(False, False)
    top.geometry(
        f"+{max(0, (top.winfo_screenwidth() - 560) // 2)}+{max(0, (top.winfo_screenheight() - 320) // 2)}"
    )
    tk.Label(
        top,
        text="首次启动  /  准备皮肤库",
        bg="#142c3a",
        fg="white",
        font=("Microsoft YaHei UI", 14, "bold"),
        anchor="w",
        padx=24,
        pady=16,
    ).pack(fill="x")
    body = tk.Frame(top, bg="white", padx=24, pady=16)
    body.pack(fill="both", expand=True)

    def text(value, size=10, color="#142c3a"):
        item = tk.Label(
            body,
            text=value,
            font=("Microsoft YaHei UI", size),
            bg="white",
            fg=color,
            anchor="w",
            justify="left",
            wraplength=490,
        )
        item.pack(fill="x", pady=4)
        return item

    text("从本机 Steam 游戏创建约 1 GB 的独立副本，原游戏文件保持不变。")
    text(str(DATA), 9, "#607683")
    status = text("正在检查安装目录…", 10, "#0d716c")
    bar = ttk.Progressbar(body, length=490)
    bar.pack(fill="x", pady=(6, 12))
    buttons = tk.Frame(body, bg="white")
    buttons.pack(fill="x")
    messages = queue.Queue()
    cancel = threading.Event()
    success = False
    running = False

    def close():
        if running:
            cancel.set()
            status.configure(text="正在取消并清理临时文件…")
        else:
            top.destroy()

    def choose():
        selected = filedialog.askdirectory(
            title="选择包含 TheBazaar.exe 的游戏目录", parent=top, mustexist=True
        )
        if selected:
            run(selected)

    quit_button = ttk.Button(buttons, text="取消", command=close)
    quit_button.pack(side="right")
    retry = ttk.Button(buttons, text="重新检测", command=lambda: run())
    select = ttk.Button(buttons, text="选择游戏目录", command=choose)
    top.protocol("WM_DELETE_WINDOW", close)

    def poll():
        nonlocal running, success
        while True:
            try:
                kind, value = messages.get_nowait()
            except queue.Empty:
                top.after(50, poll)
                return
            if kind == "progress":
                if not cancel.is_set():
                    done, total, label = value
                    status.configure(text=label)
                    bar.configure(maximum=total, value=done)
                continue
            running = False
            if kind == "error" and not cancel.is_set():
                status.configure(text=value, fg="#a23333")
                quit_button.configure(text="退出")
                retry.pack(side="right", padx=8)
                select.pack(side="right")
            else:
                success = kind == "ready" and not cancel.is_set()
                top.destroy()
            return

    def run(path=None):
        nonlocal running
        if running:
            return
        running = True
        retry.pack_forget()
        select.pack_forget()
        quit_button.configure(text="取消")
        status.configure(text="正在检查安装目录…", fg="#0d716c")
        bar.configure(value=0)

        def work():
            try:
                initialize(lambda *args: messages.put(("progress", args)), cancel, path)
            except Cancelled:
                messages.put(("cancel", None))
            except PermissionError as exc:
                messages.put(
                    (
                        "error",
                        f"无法访问文件，请检查读写权限或将管理器放在可写的独立目录。\n{exc.filename or DATA}",
                    )
                )
            except SetupError as exc:
                messages.put(("error", str(exc)))
            except Exception as exc:  # noqa: BLE001 - never strand a modal setup window
                messages.put(("error", f"初始化未完成，请检查文件和磁盘后重试。\n{str(exc)[:350]}"))
            else:
                messages.put(("ready", None))

        threading.Thread(target=work).start()
        top.after(50, poll)

    top.after(50, run)
    root.wait_window(top)
    return success
