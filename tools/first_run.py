"""Build a clean local sandbox from the player's own Steam installation."""

from __future__ import annotations

import json
import re
import shutil
import tempfile
from pathlib import Path

import bazaar_skin_manager as manager
from incremental_deploy import operation_lock
from v2_paths import DATA

MANIFEST = f"appmanifest_{manager.APP_ID}.acf"
GAME_REL = Path("steamapps/common/The Bazaar")
INDEX = manager.PROJECT_ROOT / "manager/first-run.json"
MARGIN = 64 * 1024 * 1024


class SetupError(RuntimeError):
    pass


class Cancelled(Exception):
    pass


def read_recipe():
    recipe = json.loads(INDEX.read_text(encoding="utf8"))
    if recipe["app_id"] != manager.APP_ID or not recipe["files"]:
        raise SetupError("程序内的游戏资源清单不完整，请重新下载管理器。")
    return recipe


def local_path(parent, relative):
    path = parent / relative
    if not path.is_relative_to(parent) or path.resolve() != path:
        raise SetupError(f"路径不能指向其他目录，请检查链接或目录位置。\n{path}")
    return path


def ready():
    """Normal launches never rescan the game or reset an existing workspace."""
    if not DATA.exists():
        return False
    for name in (
        "",
        "manager/workspaces",
        "bindings.json",
        "sandbox/snapshot.json",
        "sandbox/steamapps/common/The Bazaar",
        "deployment.lock",
    ):
        local_path(DATA, name)
    return (
        (DATA / "sandbox/snapshot.json").is_file()
        and (DATA / "manager/workspaces").is_dir()
        and (DATA / "bindings.json").is_file()
    )


def steam_install(directory):
    root = Path(directory).resolve()
    game = manager.explicit_install(root)
    if not game.complete or root.is_relative_to(DATA) or DATA.is_relative_to(root):
        raise SetupError(
            "请选择 Steam 中包含 TheBazaar.exe 的游戏目录，并将管理器放在游戏目录之外。"
        )
    if not game.manifest or not game.build_id or root.parent.name.casefold() != "common":
        raise SetupError(f"找不到完整的 Steam 安装记录 {MANIFEST}，请先在 Steam 中完成安装。")
    text = game.manifest.read_text("utf-8-sig", errors="replace")
    installed, _ = manager.parse_manifest(text)
    if (
        not installed
        or installed.casefold() != root.name.casefold()
        or not re.search(r'"appid"\s*"' + manager.APP_ID + r'"', text, re.IGNORECASE)
    ):
        raise SetupError("Steam 安装记录与选中的游戏目录不一致。")
    return game


def discover(directory=None):
    if directory is not None:
        return steam_install(directory)
    games = [
        g
        for g in manager.detect_installs()
        if g.complete and g.manifest and not g.game_dir.resolve().is_relative_to(DATA)
    ]
    if len(games) != 1:
        message = "找到多份游戏" if games else "未找到 Steam 版《大巴扎》"
        raise SetupError(f"{message}，请选择包含 TheBazaar.exe 的目录。")
    return steam_install(games[0].game_dir)


def assess(game, recipe):
    if game.build_id != recipe["build"]:
        raise SetupError(
            f"游戏构建号为 {game.build_id}，当前管理器支持 {recipe['build']}。请核对游戏与管理器版本。"
        )
    files = []
    for rel, row in recipe["files"].items():
        source = local_path(game.game_dir, rel)
        if not source.is_file() or source.stat().st_size != row["size"]:
            raise SetupError(
                f"游戏文件缺失或已修改：{source.name}\n如有旧版部署，请先用原管理器取消部署，再用 Steam 验证游戏文件。"
            )
        files.append((source, Path(rel), row))
    return files


def new_sandbox(game, recipe, manual, progress, cancel):
    files = assess(game, recipe)
    total = sum(row["size"] for _, _, row in files)
    free = shutil.disk_usage(DATA).free
    if free < total + MARGIN:
        raise SetupError(
            f"管理器所在磁盘需要至少 {(total + MARGIN) / 1e9:.2f} GB 可用空间，当前剩余 {free / 1e9:.2f} GB。"
        )
    sandbox = DATA / "sandbox"
    with tempfile.TemporaryDirectory(prefix=".first-run-", dir=DATA) as tmp:
        stage = Path(tmp) / "sandbox"
        destination = stage / GAME_REL
        done = 0
        for index, (source, rel, row) in enumerate(files, 1):
            if cancel.is_set():
                raise Cancelled()
            path = destination / rel
            path.parent.mkdir(parents=True, exist_ok=True)
            shutil.copyfile(source, path)
            if manager.sha256_file(path) != row["sha256"]:
                raise SetupError(
                    f"游戏文件校验失败：{source.name}\n请先取消旧版部署，并在 Steam 中验证游戏文件。"
                )
            done += row["size"]
            progress(done, total, f"正在复制并校验文件    {index} / {len(files)}")
        if cancel.is_set():
            raise Cancelled()
        if steam_install(game.game_dir).build_id != game.build_id:
            raise SetupError("复制期间 Steam 更新了游戏，请重新检测。")
        # Never copy the player's account, owner or download history from Steam.
        (stage / "steamapps" / MANIFEST).write_text(
            f'"AppState"\n{{\n"appid" "{manager.APP_ID}"\n"installdir" "The Bazaar"\n"buildid" "{game.build_id}"\n}}\n',
            encoding="utf8",
        )
        marker = {"format": 2, "build": game.build_id, "resources": len(files)}
        if manual:
            marker["selected_game"] = str(game.game_dir)
        (stage / "snapshot.json").write_text(
            json.dumps(marker, ensure_ascii=False), encoding="utf8"
        )
        if sandbox.exists():
            sandbox.rmdir()  # Only accept an empty, pre-created directory.
        stage.rename(sandbox)


def initialize(progress, cancel, directory=None):
    if ready():
        return False
    local_path(DATA, "")
    if DATA.exists() and not DATA.is_dir():
        raise SetupError(f"data-v2 已被同名文件占用。\n{DATA}")
    has_snapshot = (DATA / "sandbox/snapshot.json").is_file()
    game = None
    if not has_snapshot:
        progress(0, 1, "正在查找 Steam 游戏…")
        game = discover(directory)
    with operation_lock():
        if ready():
            return False
        library = DATA / "manager/workspaces"
        bindings = DATA / "bindings.json"
        sandbox = DATA / "sandbox"
        if not bindings.exists() and library.is_dir() and any(library.iterdir()):
            raise SetupError("已有皮肤库的 bindings.json 缺失，请先从备份恢复绑定文件。")
        if (
            not library.exists()
            and bindings.is_file()
            and json.loads(bindings.read_text("utf-8-sig"))
        ):
            raise SetupError("已有绑定但找不到皮肤库，请先恢复 manager/workspaces。")
        if not (sandbox / "snapshot.json").is_file():
            if (
                (sandbox.exists() and any(sandbox.iterdir()))
                or (DATA / "manager/install-manifest.json").exists()
                or (DATA / "live/installation.json").exists()
            ):
                raise SetupError(
                    "已有测试副本或部署记录缺少 snapshot.json。原文件已保留，请先恢复原数据目录。"
                )
            if game is None:
                raise SetupError("初始化过程中数据目录已改变，请重新启动。")
            recipe = read_recipe()
            progress(0, 1, "正在核对游戏版本和剩余空间…")
            new_sandbox(game, recipe, directory is not None, progress, cancel)
        library.mkdir(parents=True, exist_ok=True)
        local_path(DATA, "exports").mkdir(exist_ok=True)
        if not bindings.exists():
            with bindings.open("x", encoding="utf8") as stream:
                stream.write("{}")
        return True
