"""A local copy of the running manager doubles as an independent Windows updater."""

import os
import secrets
import subprocess
import sys
import time
from pathlib import Path

from online_update import TARGETS, WORK, digest, verified, version, workspace, write
from update_key import PUBLIC_KEY

BACKUP = "previous.exe"
CANDIDATE = "candidate.exe"
INDEX = "pending.json"


def start(exe, *args):
    # PyInstaller onefile children must survive cleanup of the parent's _MEIPASS.
    env = dict(os.environ, PYINSTALLER_RESET_ENVIRONMENT="1")
    return subprocess.Popen([str(exe), *args], cwd=str(exe.parent), env=env)


def prepare(job, exe, result, launch=start):
    from incremental_deploy import operation_lock

    if exe.name not in TARGETS or exe.resolve() != exe:
        raise ValueError("请保留管理器原文件名，且不要从链接运行。")
    if digest(result) != job.item["sha256"]:
        raise ValueError("程序校验失败。")
    with operation_lock():
        folder = workspace(exe.parent)
        old = exe.read_bytes()
        if digest(old) != job.original:
            raise ValueError("程序已经更新，请重新打开管理器。")
        helper = folder / BACKUP
        write(helper, old)
        write(folder / CANDIDATE, result)
        write(folder / INDEX, job.raw)
        launch(helper, "--apply-update", exe.name, job.original)


def replace_when_free(source, target, timeout=30):
    deadline = time.monotonic() + timeout
    while True:
        try:
            os.replace(source, target)
            return
        except PermissionError:
            if time.monotonic() >= deadline:
                raise
            time.sleep(0.25)


def watch(exe, folder, launch, timeout):
    nonce = secrets.token_hex(16)
    receipt = folder / (nonce + ".ready")
    proc = launch(exe, "--update-ready", nonce)
    end = time.monotonic() + timeout
    try:
        while time.monotonic() < end:
            if receipt.is_file() and receipt.read_bytes() == b"ready":
                return True
            if proc.poll() is not None:
                return False
            time.sleep(0.15)
        return False
    finally:
        receipt.unlink(missing_ok=True)


def apply(helper, name, original, current, public=PUBLIC_KEY, launch=start, timeout=60):
    folder = helper.parent
    if (
        helper.name != BACKUP
        or folder.name != WORK
        or name not in TARGETS
        or folder.resolve() != folder
        or helper.resolve() != helper
    ):
        raise ValueError("更新目录不合法。")
    exe = folder.parent / name
    candidate = folder / CANDIDATE
    if exe.resolve() != exe or candidate.resolve() != candidate:
        raise ValueError("更新文件不能使用链接。")
    item = verified((folder / INDEX).read_bytes(), public)
    if version(item["version"]) <= version(current):
        raise ValueError("更新版本必须高于当前版本。")
    previous = helper.read_bytes()
    if digest(previous) != original or digest(exe.read_bytes()) != original:
        raise ValueError("旧版文件已改变，未进行替换。")
    if digest(candidate.read_bytes()) != item["sha256"]:
        raise ValueError("候选程序校验失败。")
    replace_when_free(candidate, exe)
    try:
        if digest(exe.read_bytes()) != item["sha256"]:
            raise ValueError("写入校验失败。")
        if not watch(exe, folder, launch, timeout):
            raise RuntimeError("新版没有正常启动。")
    except (OSError, ValueError, RuntimeError, subprocess.SubprocessError):
        rollback = folder / "restore.tmp"
        write(rollback, previous)
        replace_when_free(rollback, exe)
        launch(exe, "--update-rollback")
        return False
    finally:
        (folder / INDEX).unlink(missing_ok=True)
    return True


def acknowledge():
    if len(sys.argv) == 3 and sys.argv[1] == "--update-ready":
        nonce = sys.argv[2]
        if len(nonce) != 32 or any(ch not in "0123456789abcdef" for ch in nonce):
            raise ValueError("更新确认参数异常。")
        write(workspace(Path(sys.executable).resolve().parent) / (nonce + ".ready"), b"ready")


def run_helper(current):
    from tkinter import messagebox

    try:
        if not getattr(sys, "frozen", False) or len(sys.argv) != 4:
            raise ValueError("请从管理器启动在线更新。")
        apply(Path(sys.executable).resolve(), sys.argv[2], sys.argv[3], current)
    except (OSError, ValueError, RuntimeError, subprocess.SubprocessError) as error:
        messagebox.showerror(
            "更新未完成",
            f"{error}\n请关闭其他管理器。可将 .bazaar-update 里的 previous.exe 复制回原目录并改回原文件名。",
        )
