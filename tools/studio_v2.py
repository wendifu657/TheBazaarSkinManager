"""Shared application layer for the portable preview, CLI checks and sandbox writes."""

import json
import os
from copy import deepcopy
from pathlib import Path
from shutil import copytree
from tempfile import TemporaryDirectory
from uuid import uuid4

from adapter_registry import AdapterRegistry
from mod_studio_core import (
    StudioWorkspace,
    _safe_extract,
    _single_pack_root,
    spine_targets,
    validate_imported_pack,
)
from spine_scene_scale import SpineBindingScale
from v2_paths import DATA, GAME, LIBRARY, require_sandbox


def key(target):
    return target["hero"] + "|" + target["skin"]


def save_json(path, value):
    staged = path.with_suffix(".pending")
    staged.write_text(json.dumps(value, ensure_ascii=False, indent=2), encoding="utf8")
    os.replace(staged, path)


class Studio:
    def __init__(self):
        require_sandbox(GAME)
        self.scale = SpineBindingScale(GAME, spine_targets())
        self.targets = {}
        for adapter in AdapterRegistry.load().records:
            target = adapter.payload["target"]
            if self.scale.key(target) in self.scale.targets:
                self.targets[key(target)] = target
        self.packs = {
            folder.name: StudioWorkspace.load(folder)
            for folder in sorted(LIBRARY.iterdir())
            if folder.is_dir()
        }
        self.bindings = json.loads((DATA / "bindings.json").read_text("utf8"))

    def migrate(self):
        for pack in self.packs.values():
            animation = pack.state["animation"]
            if animation["mode"] == "spine" and "profile_v2" not in animation:
                animation["profile_v2"] = self.scale.profile(animation, pack.state["target"])
                save_json(pack.state_path, pack.state)

    def calibrate(self, name, reference, percent):
        pack = self.packs[name]
        state = deepcopy(pack.state)
        animation = state["animation"]
        if animation.get("mode") != "spine":
            raise ValueError("静态皮肤不需要骨骼校准。")
        if reference:
            animation["position_reference_v2"] = self.targets[reference]
        else:
            animation.pop("position_reference_v2", None)
        animation["size_percent_v2"] = int(percent)
        for slot, bound in self.bindings.items():
            if bound == name:
                self.scale.plan(animation, state["target"], self.targets[slot])
        if not 50 <= int(percent) <= 150:
            raise ValueError("请设置 50 至 150 之间的整数。")
        save_json(pack.state_path, state)
        pack.state = state

    def _current_pack(self, name):
        pack = self.packs[name]
        folder = LIBRARY / name
        if (
            folder.parent != LIBRARY
            or not folder.is_dir()
            or folder.resolve() != folder
            or pack.directory != folder
            or pack.state_path.resolve() != pack.state_path
        ):
            raise ValueError("皮肤目录发生变化，请重新打开管理器。")
        on_disk = StudioWorkspace.load(folder)
        if on_disk.state != pack.state:
            raise ValueError("这套皮肤已在其他窗口修改，请重新打开管理器。")
        return pack

    def rename_pack(self, name, title):
        from bazaar_skin_manager import atomic_write_text
        from incremental_deploy import operation_lock

        title = title.strip()
        if not title or len(title) > 80 or any(ord(char) < 32 for char in title):
            raise ValueError("请输入 1 到 80 个字符的单行名称。")
        with operation_lock():
            pack = self._current_pack(name)
            if title == pack.state["pack"]["name"]:
                return
            state = deepcopy(pack.state)
            state["pack"]["name"] = title
            # studio.json drives the editor. Keep an existing portable manifest
            # consistent as well. Neither the workspace key nor pack ID changes.
            manifest = pack.directory / "mod.json"
            previous = None
            if manifest.is_file():
                if manifest.resolve() != manifest:
                    raise ValueError("皮肤清单路径异常。")
                previous = manifest.read_text("utf8")
                data = json.loads(previous.lstrip("\ufeff"))
                data["name"] = title
                atomic_write_text(manifest, json.dumps(data, ensure_ascii=False, indent=2))
            try:
                atomic_write_text(pack.state_path, json.dumps(state, ensure_ascii=False, indent=2))
            except OSError:
                if previous is not None:
                    atomic_write_text(manifest, previous)
                raise
            pack.state = state

    def delete_pack(self, name):
        """Unbind before the move, so even a stopped process leaves valid references."""
        from datetime import datetime

        from incremental_deploy import operation_lock

        with operation_lock():
            pack = self._current_pack(name)
            bindings = DATA / "bindings.json"
            if json.loads(bindings.read_text("utf-8-sig")) != self.bindings:
                raise ValueError("绑定已在其他窗口修改，请重新打开管理器。")
            updated = {slot: uid for slot, uid in self.bindings.items() if uid != name}
            recycle = LIBRARY.parent / "recycle"
            if recycle.resolve() != recycle:
                raise ValueError("回收站路径异常。")
            token = datetime.now().strftime("%Y%m%d%H%M%S") + "-" + uuid4().hex[:10]
            entry = recycle / token
            entry.mkdir(parents=True)
            try:
                if updated != self.bindings:
                    save_json(bindings, updated)
                try:
                    pack.directory.rename(entry / name)
                except OSError:
                    if updated != self.bindings:
                        save_json(bindings, self.bindings)
                    raise
            except OSError:
                if not any(entry.iterdir()):
                    entry.rmdir()
                raise
            self.bindings = updated
            del self.packs[name]
            return token

    def recycled(self):
        from datetime import datetime

        root = LIBRARY.parent / "recycle"
        if not root.is_dir() or root.resolve() != root:
            return {}
        result = {}
        for entry in sorted(root.iterdir(), reverse=True):
            try:
                if entry.resolve() != entry or not entry.is_dir():
                    continue
                when = datetime.strptime(entry.name.split("-")[0], "%Y%m%d%H%M%S")
                (folder,) = entry.iterdir()
                project = folder / "studio.json"
                if not project.is_file() or project.resolve() != project:
                    continue
                result[entry.name] = (
                    folder,
                    StudioWorkspace.load(folder).state["pack"]["name"],
                    when,
                )
            except (OSError, ValueError, KeyError, TypeError):
                continue
        return result

    def restore_pack(self, token):
        from incremental_deploy import operation_lock

        with operation_lock():
            record = self.recycled().get(token)
            if not record:
                raise ValueError("该皮肤已移出回收站。")
            folder = record[0]
            dest = LIBRARY / folder.name
            if dest.exists() or dest.name in self.packs:
                raise ValueError("原目录已被占用，未覆盖现有皮肤。")
            restored = StudioWorkspace.load(folder)
            folder.rename(dest)
            restored.directory = dest
            self.packs[dest.name] = restored
            try:
                folder.parent.rmdir()
            except OSError:
                pass
            return dest.name

    def import_pack(self, archive):
        folder = LIBRARY / ("import-" + uuid4().hex[:12])
        with TemporaryDirectory(dir=DATA) as tmp:
            _safe_extract(archive, Path(tmp))
            root = _single_pack_root(Path(tmp))
            if not root:
                raise ValueError("请选择包含 mod.json 的完整皮肤包。")
            errors = validate_imported_pack(root)
            if errors:
                raise ValueError(" / ".join(errors))
            pack = StudioWorkspace(root, StudioWorkspace._state_from_pack(root))
            animation = pack.state["animation"]
            if animation.get("mode") == "spine":
                animation["profile_v2"] = self.scale.profile(animation, pack.state["target"])
                self.scale.plan(animation, pack.state["target"], pack.state["target"])
            pack.build_pack()
            copytree(root, folder)
        self.packs[folder.name] = StudioWorkspace.load(folder)
        return folder.name

    def export_pack(self, name):
        with TemporaryDirectory(dir=DATA) as tmp:
            folder = copytree(self.packs[name].directory, Path(tmp) / "skin")
            target = DATA / "exports" / (name + "-" + uuid4().hex[:6] + ".zip")
            return StudioWorkspace.load(folder).export_zip(target)

    def preview(self, name, slot):
        state = self.packs[name].state
        animation = state["animation"]
        if animation["mode"] != "spine":
            return {}
        return self.scale.plan(animation, state["target"], self.targets[slot])

    def bind(self, name, slots):
        updated = dict(self.bindings)
        for slot in slots:
            if name is None:
                updated.pop(slot, None)
            else:
                self.preview(name, slot)
                updated[slot] = name
        save_json(DATA / "bindings.json", updated)
        self.bindings = updated

    def deployment_key(self):
        from bazaar_skin_manager import MANAGER_VERSION
        from compiled_packs import signature, tree_id

        packages = {
            name: [tree_id(self.packs[name].directory), self.packs[name].state]
            for name in set(self.bindings.values())
        }
        targets = {slot: self.targets[slot] for slot in self.bindings}
        return signature([MANAGER_VERSION, self.bindings, targets, packages])

    def deploy(self, bindings=None):
        require_sandbox(GAME)
        chosen = self.bindings if bindings is None else bindings
        assignments = [(self.packs[name], self.targets[slot]) for slot, name in chosen.items()]
        result = StudioWorkspace.deploy_assignments(assignments, GAME)
        expected = sum(pack.state["animation"]["mode"] == "spine" for pack, _ in assignments)
        if len(result.get("spine_replacements", [])) != expected:
            raise RuntimeError("测试副本中的 Spine 数量不符，请查看部署记录。")
        self.scale = SpineBindingScale(GAME, spine_targets())
        return result
