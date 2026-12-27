"""Publish a verified sandbox build to Steam without sharing mod or backup state."""

from __future__ import annotations

import configparser
import json
import os
import re
import shutil
import subprocess
import uuid
from pathlib import Path

import bazaar_skin_manager as manager
import bepinex_live
from bazaar_skin_manager import atomic_copy_file, atomic_write_text, sha256_file
from incremental_deploy import operation_lock
from v2_paths import DATA, GAME, MARKER, require_sandbox

LIVE = DATA / "live"
STATE = LIVE / "installation.json"
PLUGIN = Path("BepInEx/plugins/BazaarSkinManagerRuntime/BazaarSkinManager.Runtime.dll")
CONFIG = Path("BepInEx/config") / manager.RUNTIME_CONFIG_FILENAME
AA = Path("TheBazaar_Data/StreamingAssets/aa")
CATALOG = AA / "catalog.bin"


def read(path):
    return json.loads(path.read_text("utf-8-sig"))


def digest(path):
    return sha256_file(path) if path.is_file() else None


def write_json(path, value):
    atomic_write_text(path, manager.serialized_json(value))


def state():
    if LIVE.resolve() != LIVE:
        raise RuntimeError("部署记录目录不能是重定向路径。")
    return read(STATE) if STATE.exists() else {}


def find_game():
    saved = state()
    wanted = saved.get("game")
    if MARKER.is_file():
        selected = read(MARKER).get("selected_game")
        if selected and (not wanted or Path(selected) == Path(wanted)):
            from first_run import steam_install

            return steam_install(selected)
    candidates = [
        g
        for g in manager.detect_installs()
        if g.complete and not g.game_dir.resolve().is_relative_to(DATA)
    ]
    if wanted:
        candidates = [g for g in candidates if g.game_dir.resolve() == Path(wanted)]
    if len(candidates) != 1:
        raise RuntimeError("无法唯一确定 Steam 游戏目录，请检查安装和磁盘连接。")
    return candidates[0]


def ensure_closed():
    proc = subprocess.run(
        [
            str(Path(os.environ["SystemRoot"]) / "System32/tasklist.exe"),
            "/FI",
            "IMAGENAME eq TheBazaar.exe",
            "/NH",
            "/FO",
            "CSV",
        ],
        capture_output=True,
        creationflags=subprocess.CREATE_NO_WINDOW,
        timeout=12,
        check=True,
    )
    if b'"thebazaar.exe"' in proc.stdout.lower():
        raise RuntimeError("游戏正在运行。请先退出《大巴扎》，再部署或还原。")


def target(root, rel):
    rel = Path(rel)
    if rel not in (PLUGIN, CONFIG, CATALOG) and not (
        rel.parent == AA / "StandaloneWindows64"
        and rel.suffix.lower() == ".bundle"
        and ":" not in rel.name
    ):
        raise ValueError(f"不支持的游戏文件路径 {rel}")
    path = root / rel
    if path.resolve() != path or not path.is_relative_to(root):
        raise ValueError(f"路径超出游戏目录 {path}")
    return path


def stored(key):
    if key is None:
        return None
    if not re.fullmatch("[0-9a-f]{64}", key):
        raise ValueError("备份记录损坏")
    return LIVE / "backups" / key


def snapshot(path, key):
    if key is None:
        return
    dest = stored(key)
    if not dest.exists():
        atomic_copy_file(path, dest)
    if digest(dest) != key:
        raise RuntimeError(f"备份校验未通过 {path.name}")


def same_config(path, expected):
    # BepInEx may rewrite comments, the plugin version header and whitespace at launch.
    if not path.is_file() or not expected:
        return False

    def values(f):
        ini = configparser.ConfigParser(interpolation=None)
        ini.read_string(f.read_text("utf-8-sig"))
        return {section: dict(ini[section]) for section in ini.sections()}

    try:
        return values(path) == values(stored(expected))
    except (OSError, UnicodeError, configparser.Error):
        return False


def check_previous(root, current):
    for name, item in current.items():
        path = target(root, name)
        if digest(path) != item["patched"] and not (
            Path(name) == CONFIG and same_config(path, item["patched"])
        ):
            raise RuntimeError(f"游戏文件已被其他程序更改，已停止写入。请检查 {path.name}")
        if item["original"] and digest(stored(item["original"])) != item["original"]:
            raise RuntimeError(f"原始备份缺失或损坏 {path.name}")


def check_game(game, previous):
    require_sandbox(GAME)
    if manager.explicit_install(game.game_dir).build_id != game.build_id:
        raise RuntimeError("Steam 构建号已变化，请重新检查游戏版本。")
    root = game.game_dir.resolve()
    if root.is_relative_to(DATA) or not game.complete or not game.manifest:
        raise RuntimeError("未找到完整的 Steam 游戏。")
    if previous and Path(previous["game"]) != root:
        raise RuntimeError("游戏路径与当前部署记录不符。")
    reference = manager.explicit_install(GAME)
    if (
        game.build_id != read(MARKER)["build"]
        or manager.fingerprint(game)["files"] != manager.fingerprint(reference)["files"]
    ):
        raise RuntimeError(f"游戏版本 {game.build_id} 与当前适配资源不符，未写入游戏。")
    loader = bepinex_live.inspect(root)
    if not previous and target(root, PLUGIN).exists():
        raise RuntimeError("已有其他安装的皮肤运行时，已保留。请先用对应的管理器取消部署。")
    check_previous(root, previous.get("files", {}))
    return loader


def config_for(path, mods):
    text = path.read_text("utf-8-sig") if path.is_file() else "[General]\nUiRescanSeconds = 2\n"
    replacements = {"ModsRoot": str(mods), "Enabled": "true"}
    for key, value in replacements.items():
        pat = re.compile(r"(?im)^" + key + r"[ \t]*=.*$")
        line = key + " = " + value
        if pat.search(text):
            text = pat.sub(lambda m, line=line: line, text)
        elif re.search(r"(?im)^\[General\]$", text):
            text = re.sub(
                r"(?im)^\[General\]$", lambda m, line=line: "[General]\n" + line, text, count=1
            )
        else:
            text += "\n[General]\n" + line + "\n"
    return text


def verified_native(record, root, previous):
    rows = list(record["native_patches"])
    if record.get("native_catalog_patch"):
        rows.append(record["native_catalog_patch"])
    expected = {}
    for row in rows:
        sub = Path(row["target"]).resolve().relative_to(GAME)
        path = target(root, sub)
        source = target(GAME, sub)
        key = sub.as_posix().lower()
        if digest(source) != row["patched_sha256"] or key in expected:
            raise RuntimeError(f"测试资源校验失败 {sub.name}")
        old = previous.get(key)
        initial = old["original"] if old else digest(path)
        if initial != row["original_sha256"]:
            raise RuntimeError(f"正式游戏的资源与测试副本原件不同 {path.name}")
        expected[key] = (source, row["patched_sha256"])
    catalog = CATALOG.as_posix().lower()
    if catalog not in expected:
        original = previous[catalog]["original"] if catalog in previous else digest(root / CATALOG)
        if original != digest(GAME / CATALOG):
            raise RuntimeError("游戏资源目录与测试副本不符。")
    return expected


def link_or_copy(src, dest):
    # Only link between immutable releases. Never link editor/sandbox files to a live game.
    try:
        os.link(src, dest)
    except OSError:
        shutil.copy2(src, dest)
    return dest


def plan_release(game, record, previous, desired):
    from compiled_packs import tree_id

    if record.get("deployment_warnings"):
        raise RuntimeError("\n".join(record["deployment_warnings"]))
    old = previous.get("release", "")
    reusable = {}
    removed = set()
    if not re.fullmatch("[0-9a-f]{32}", old):
        return reusable, removed, False
    folder = LIVE / "releases" / old
    mods = folder / "mods"
    if not mods.is_dir() or mods.resolve() != mods:
        return reusable, removed, False
    ids = {item["id"] for item in record["packs"]}
    entries = {p.name for p in mods.iterdir()}
    removed = entries - ids
    for item in record["packs"]:
        src = Path(item["path"]).resolve()
        if src.parent != DATA / "mods" or src.name != item["id"]:
            raise ValueError("皮肤包目录不正确")
        dest = mods / src.name
        if (
            dest.is_dir()
            and dest.resolve() == dest
            and digest(dest / "mod.json") == item["manifest_sha256"]
            and tree_id(src) == tree_id(dest)
        ):
            reusable[src.name] = dest
    compatibility = folder / "manager/runtime-compatibility.json"
    old_files = previous.get("files", {})
    cfg = CONFIG.as_posix().lower()
    plugin = PLUGIN.as_posix().lower()
    unchanged = (
        ids == set(reusable) == entries
        and set(old_files) == set(desired) | {cfg, plugin}
        and all(old_files[name]["patched"] == entry[1] for name, entry in desired.items())
        and old_files[plugin]["patched"]
        == record["plugin"]["sha256"]
        == digest(manager.DEFAULT_RUNTIME)
        and compatibility.is_file()
        and read(compatibility) == manager.runtime_compatibility_payload(game)
    )
    return reusable, removed, unchanged


def prepare_release(game, record, folder, reusable=None):
    reusable = reusable or {}
    if record["deployment_warnings"]:
        raise RuntimeError("\n".join(record["deployment_warnings"]))
    if (
        Path(record["game"]["game_dir"]).resolve() != GAME
        or record["game"]["build_id"] != game.build_id
    ):
        raise RuntimeError("生成的测试资源与目标版本不一致。")
    if not record["packs"]:
        raise ValueError("请先绑定皮肤。")
    # A running game must never load a later sandbox-only test build.
    mods = folder / "mods"
    for item in record["packs"]:
        src = Path(item["path"]).resolve()
        if src.parent != DATA / "mods" or src.name != item["id"]:
            raise ValueError("皮肤包目录不正确")
        dest = mods / src.name
        if src.name in reusable:
            shutil.copytree(reusable[src.name], dest, copy_function=link_or_copy)
        else:
            shutil.copytree(src, dest)
        if digest(dest / "mod.json") != item["manifest_sha256"]:
            raise RuntimeError(f"皮肤清单校验失败 {item['id']}")
        animation = read(dest / "mod.json").get("animation") or {}
        if animation.get("mode") == "spine" and not animation.get("runtime_ready"):
            raise RuntimeError(f"Spine 尚未准备好 {item['id']}")
        errors = manager.validate_pack(dest)
        if errors:
            raise RuntimeError("\n".join(errors))
    write_json(
        folder / "manager/runtime-compatibility.json", manager.runtime_compatibility_payload(game)
    )
    config = folder / "runtime.cfg"
    atomic_write_text(config, config_for(target(game.game_dir.resolve(), CONFIG), mods))
    plugin = target(GAME, PLUGIN)
    if digest(plugin) != record["plugin"]["sha256"] or digest(plugin) != digest(
        manager.DEFAULT_RUNTIME
    ):
        raise RuntimeError("运行时 DLL 与本次构建不符。")
    snapshot(config, digest(config))
    return {
        CONFIG.as_posix().lower(): (config, digest(config)),
        PLUGIN.as_posix().lower(): (plugin, digest(plugin)),
    }


def put(path, source, key):
    if key is None:
        path.unlink(missing_ok=True)
    else:
        if digest(source) != key:
            raise RuntimeError(f"写入来源已改变 {path.name}")
        atomic_copy_file(source, path)
    if digest(path) != key:
        raise RuntimeError(f"游戏文件回读失败 {path.name}")


def recover(game, record, created=None):
    root = game.game_dir.resolve()
    if root != Path(record["game"]):
        raise RuntimeError("恢复记录的游戏目录不符。")
    for name, item in reversed(list(record["pending"].items())):
        path = target(root, name)
        now = digest(path)
        if now == item["before"]:
            continue
        if now != item["after"]:
            raise RuntimeError(f"文件已在部署外发生变化，已保留 {path.name}")
        put(path, stored(item["before"]), item["before"])
    bepinex_live.rollback(root, record.get("bootstrap"), created)
    write_json(STATE, record["previous"])
    remove_release(record.get("staging"))
    prune()


def commit(game, previous, desired, release=None, count=0, baseline=None, cache=None, loader=None):
    root = game.game_dir.resolve()
    old = previous.get("files", {})
    check_previous(root, old)
    changes = {}
    new = {}
    for name in sorted(set(old) | set(desired)):
        path = target(root, name)
        before = digest(path)
        if baseline is not None and before != baseline[name]:
            raise RuntimeError(f"准备过程中游戏文件已更改 {path.name}")
        original = old[name]["original"] if name in old else before
        if name in desired:
            src, after = desired[name]
            new[name] = {"original": original, "patched": after}
        else:
            after = original
            src = stored(original)
        if before != after or name not in old:
            snapshot(path, before)
        if before == after:
            continue
        changes[name] = (before, after, src)
    active = (
        {
            "game": str(root),
            "build": game.build_id,
            "files": new,
            "release": release,
            "cache": cache,
            "count": count,
        }
        if release
        else {}
    )
    return apply_changes(game, previous, active, changes, release, loader)


def apply_changes(game, previous, active, changes, release, loader):
    # Shared loader files participate in rollback but are never skin-owned files.
    root = game.game_dir.resolve()
    journal = {
        "game": str(root),
        "previous": previous,
        "staging": release,
        "pending": {name: {"before": a, "after": b} for name, (a, b, _) in changes.items()},
    }
    created = set()
    if loader is not None:
        if bepinex_live.inspect(root) != loader:
            raise RuntimeError("部署期间 BepInEx 文件发生变化，请重试。")
        journal["bootstrap"] = loader.hashes
        active = dict(active, bepinex={"version": loader.version, "added": sorted(loader.files)})
    ensure_closed()
    write_json(STATE, journal)
    try:
        if loader is not None and loader.files:
            bepinex_live.install(root, loader, created)
        for name, (before, after, src) in changes.items():
            path = target(root, name)
            if digest(path) != before:
                raise RuntimeError(f"写入前文件已改变 {path.name}")
            put(path, src, after)
        write_json(STATE, active)
    except Exception:
        recover(game, journal, created)
        raise
    return len(changes) + len(created)


def repair_loader(game, previous, loader):
    if not loader.files:
        return 0
    return apply_changes(game, previous, previous, {}, None, loader)


def remove_release(release):
    if not release or not re.fullmatch("[0-9a-f]{32}", release):
        return
    folder = LIVE / "releases" / release
    if folder.resolve() == folder and folder.is_dir():
        shutil.rmtree(folder, ignore_errors=True)


def prune():
    current = state()
    if "pending" in current:
        return
    keep = {k for item in current.get("files", {}).values() for k in item.values()}
    for file in (LIVE / "backups").glob("*"):
        if file.name not in keep and re.fullmatch("[0-9a-f]{64}", file.name):
            try:
                file.unlink()
            except OSError:
                pass


def publish(studio, game, notify=lambda msg: None):
    with operation_lock():
        ensure_closed()
        previous = state()
        if "pending" in previous:
            raise RuntimeError("上次部署未完成，请先点击恢复。")
        loader = check_game(game, previous)
        if loader.files:
            notify(loader.label + "…")
        from compiled_packs import tree_id

        notify("正在校验方案与已部署的资源…")
        source_key = studio.deployment_key()
        previous_cache = previous.get("cache") or {}
        old = previous.get("release", "")
        if re.fullmatch("[0-9a-f]{32}", old) and previous_cache.get("source") == source_key:
            current = LIVE / "releases" / old
            if (
                current.is_dir()
                and current.resolve() == current
                and digest(manager.DEFAULT_RUNTIME)
                == previous["files"][PLUGIN.as_posix().lower()]["patched"]
                and previous_cache.get("release") == tree_id(current)
            ):
                studio.last_release = {"reused": len(studio.bindings), "updated": 0, "removed": 0}
                studio.last_release["loader"] = len(loader.files)
                return repair_loader(game, previous, loader)
        notify("正在生成并校验皮肤资源，完成前请勿启动游戏…")
        record = studio.deploy()
        root = game.game_dir.resolve()
        loader = check_game(game, previous)
        if len(record["packs"]) != len(studio.bindings):
            raise RuntimeError("生成的皮肤数量与绑定方案不符。")
        baseline = {name: digest(target(root, name)) for name in previous.get("files", {})}
        for rel in (PLUGIN, CONFIG):
            baseline[rel.as_posix().lower()] = digest(target(root, rel))
        if not previous and baseline[PLUGIN.as_posix().lower()] is not None:
            raise RuntimeError("运行时已被其他程序安装。")
        desired = verified_native(record, root, previous.get("files", {}))
        for row in record["native_patches"] + (
            [record["native_catalog_patch"]] if record.get("native_catalog_patch") else []
        ):
            name = Path(row["target"]).resolve().relative_to(GAME).as_posix().lower()
            baseline.setdefault(name, row["original_sha256"])
        notify("正在比较已部署的皮肤和游戏资源…")
        reuse, removed, unchanged = plan_release(game, record, previous, desired)
        studio.last_release = {
            "reused": len(reuse),
            "updated": len(record["packs"]) - len(reuse),
            "removed": len(removed),
        }
        studio.last_release["loader"] = len(loader.files)
        if unchanged:
            return repair_loader(game, previous, loader)
        release = uuid.uuid4().hex
        folder = LIVE / "releases" / release
        try:
            notify("正在准备正式皮肤包和原始备份…")
            desired.update(prepare_release(game, record, folder, reuse))
            notify("正在写入正式游戏并回读校验…")
            if source_key != studio.deployment_key():
                raise RuntimeError("部署期间皮肤发生变化，请重新部署。")
            cache = {"source": source_key, "release": tree_id(folder)}
            count = commit(
                game, previous, desired, release, len(record["packs"]), baseline, cache, loader
            )
        except Exception:
            if "pending" not in state():
                remove_release(release)
            raise
        remove_release(previous.get("release"))
        prune()
        return count


def restore(game):
    with operation_lock():
        ensure_closed()
        previous = state()
        if not previous or Path(previous["game"]) != game.game_dir.resolve():
            raise RuntimeError("没有对应的正式部署记录。")
        if "pending" in previous:
            recover(game, previous)
            return "已恢复到中断操作前的状态。"
        commit(game, previous, {})
        remove_release(previous.get("release"))
        prune()
        return "已取消正式部署，原始资源和配置已还原。"
