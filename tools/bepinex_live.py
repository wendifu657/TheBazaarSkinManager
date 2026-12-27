"""Read-only loader inspection and additive installation inside the Steam journal."""

from __future__ import annotations

import configparser
import hashlib
import io
import os
import tempfile
import zipfile
from dataclasses import dataclass
from pathlib import Path

import bazaar_skin_manager as manager

CONFIG = "doorstop_config.ini"
CORE = "BepInEx/core/BepInEx.dll"
PRELOADER = "BepInEx/core/BepInEx.Preloader.dll"
PROXY = "winhttp.dll"


def payload():
    """Only runtime files from the hash-pinned archive, never its changelog or plugins."""
    if not manager.DEFAULT_BEPINEX_ARCHIVE.is_file():
        raise RuntimeError("管理器缺少内置 BepInEx 安装包，请重新下载管理器。")
    raw = manager.DEFAULT_BEPINEX_ARCHIVE.read_bytes()
    if hashlib.sha256(raw).hexdigest() != manager.BEPINEX_ARCHIVE_SHA256:
        raise RuntimeError("管理器内置的 BepInEx 安装包校验失败，请重新下载管理器。")
    files = {}
    with zipfile.ZipFile(io.BytesIO(raw)) as archive:
        for entry in manager._safe_bepinex_archive_entries(archive):
            rel = Path(entry.filename)
            if rel.parent == Path("BepInEx/core") and rel.suffix == ".dll":
                files[rel.as_posix()] = archive.read(entry)
        files[CONFIG] = archive.read(CONFIG)
        files[PROXY] = archive.read(PROXY)
    return files


def checked(root, name):
    path = root / name
    if path.resolve() != path or not path.is_relative_to(root) or path.is_symlink():
        raise RuntimeError(f"BepInEx 路径包含链接或超出游戏目录，已停止写入。\n{name}")
    if path.exists() and not path.is_file():
        raise RuntimeError(f"BepInEx 文件位置已被目录占用。\n{name}")
    return path


def enabled(path):
    cfg = configparser.ConfigParser(interpolation=None, inline_comment_prefixes=("#", ";"))
    try:
        cfg.read_string(path.read_text("utf-8-sig"))
        for section in cfg.sections():
            if section.lower() not in ("general", "unitydoorstop"):
                continue
            options = cfg[section]
            target = options.get("target_assembly", options.get("targetassembly", ""))
            return (
                options.getboolean("enabled", False)
                and target.replace("\\", "/").casefold() == PRELOADER.casefold()
            )
    except (UnicodeError, configparser.Error, ValueError):
        return False
    return False


def existing_version(path):
    """Read PE version resources without loading third-party assemblies."""
    import pefile

    try:
        with pefile.PE(str(path), fast_load=True) as pe:
            pe.parse_data_directories(
                directories=[pefile.DIRECTORY_ENTRY["IMAGE_DIRECTORY_ENTRY_RESOURCE"]]
            )
            info = next(
                (
                    table.entries
                    for group in pe.FileInfo
                    for entry in group
                    for table in getattr(entry, "StringTable", [])
                ),
                {},
            )
            if info[b"OriginalFilename"].lower() != path.name.lower().encode():
                return None
            ver = info[b"FileVersion"].decode("ascii").strip()
            return ver if ver.startswith("5.") else None
    except (pefile.PEFormatError, AttributeError, IndexError, KeyError, UnicodeError, ValueError):
        return None


@dataclass
class Plan:
    version: str
    files: dict[str, bytes]
    repair: bool

    @property
    def hashes(self):
        return {name: hashlib.sha256(data).hexdigest() for name, data in self.files.items()}

    @property
    def label(self):
        if not self.files:
            return f"BepInEx {self.version} 已就绪"
        return (
            "BepInEx 文件不完整，部署时自动补齐"
            if self.repair
            else f"部署时自动安装 BepInEx {self.version}"
        )


def inspect(root):
    root = Path(root).resolve()
    files = payload()
    missing = {}
    differences = []
    for name, data in files.items():
        path = checked(root, name)
        if not path.exists():
            missing[name] = data
        elif name == CONFIG:
            if not enabled(path):
                raise RuntimeError(
                    "doorstop_config.ini 已禁用 BepInEx 或指向其他加载器，已保留原配置。请先核对该文件。"
                )
        elif manager.sha256_file(path) != hashlib.sha256(data).hexdigest():
            differences.append(name)
    if (root / "BepInEx/core/BepInEx.Core.dll").exists():
        raise RuntimeError(
            "发现其他版本的 BepInEx.Core.dll，请检查加载器版本。管理器需要 BepInEx 5。"
        )
    ver = manager.BEPINEX_VERSION
    if differences:
        # A complete, different 5.x install can be reused. Never mix its components
        # with files from our own archive, or replace a foreign proxy DLL.
        other = existing_version(root / CORE) if not missing and CORE in differences else None
        if (
            not other
            or other == ver
            or existing_version(root / PRELOADER) != other
            or not compatible_files(root, differences)
        ):
            raise RuntimeError(
                "发现冲突或损坏的加载器文件，未覆盖现有安装。请检查 BepInEx 5 和其他模组管理器。\n"
                + "\n".join(differences)
            )
        ver = other
    return Plan(ver, missing, 0 < len(missing) < len(files))


def compatible_files(root, names):
    import pefile

    for name in names:
        try:
            with pefile.PE(str(root / name), fast_load=True) as pe:
                if name == PROXY:
                    if pe.FILE_HEADER.Machine != 0x8664:
                        return False
                elif not pe.OPTIONAL_HEADER.DATA_DIRECTORY[14].VirtualAddress:
                    return False
        except (pefile.PEFormatError, AttributeError, IndexError, ValueError):
            return False
    return True


def create_file(path, data):
    path.parent.mkdir(parents=True, exist_ok=True)
    with tempfile.NamedTemporaryFile(dir=path.parent, delete=False) as f:
        temp = Path(f.name)
    try:
        temp.write_bytes(data)
        if os.name == "nt":
            temp.rename(path)  # Windows fails if a competing installation created this file.
        else:
            os.link(temp, path)
    finally:
        temp.unlink(missing_ok=True)


def install(root, plan, created):
    for name, data in plan.files.items():
        path = checked(root, name)
        create_file(path, data)
        created.add(name)
    result = inspect(root)
    if result.files or result.version != plan.version:
        raise RuntimeError("BepInEx 安装后校验失败，请检查游戏文件。")


def rollback(root, pending, created=None):
    if not pending:
        return
    files = payload()
    for name, expected in reversed(list(pending.items())):
        if created is not None and name not in created:
            continue
        if name not in files or hashlib.sha256(files[name]).hexdigest() != expected:
            raise RuntimeError("BepInEx 恢复记录校验失败，文件已保留。")
        path = checked(root, name)
        if not path.exists():
            continue
        if manager.sha256_file(path) != expected:
            raise RuntimeError(f"BepInEx 文件在安装后发生变化，已保留。请检查 {name}")
        path.unlink()
