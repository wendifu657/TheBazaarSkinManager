"""Reuse compiled, target-specific inputs across sandbox and live deployments."""

import hashlib
import json
import re
import shutil
import tempfile
from pathlib import Path

import bazaar_skin_manager as manager
from incremental_deploy import operation_active, operation_lock
from v2_paths import DATA, MARKER, require_sandbox

CACHE = DATA / "manager/compiled"


def signature(value):
    return hashlib.sha256(
        json.dumps(value, sort_keys=True, ensure_ascii=False).encode()
    ).hexdigest()


def tree_id(folder):
    files = {}
    for p in folder.rglob("*"):
        if p.is_symlink() or p.is_junction():
            raise ValueError(f"皮肤包内不支持重定向路径 {p.name}")
        if p.is_file():
            files[p.relative_to(folder).as_posix()] = manager.sha256_file(p)
    return signature(files)


def cached_request(folder):
    meta = json.loads((folder / "cache.json").read_text("utf8"))
    request = meta["request"]
    if signature([tree_id(folder / "pack"), request]) != meta["hash"]:
        raise ValueError("缓存文件已变更")
    if request:
        for kind in ("json", "atlas", "texture"):
            package = request["package"]
            file = Path(package[kind + "_path"]).resolve()
            if (
                not file.is_relative_to(DATA / "manager/spine-runtime")
                or manager.sha256_file(file) != package[kind + "_sha256"]
            ):
                raise ValueError("Spine 缓存不完整")
    return request


def compile_assignments(assignments, game_dir):
    from mod_studio_core import StudioWorkspace, spine_targets
    from spine_scene_scale import SpineBindingScale

    if not operation_active.get():
        with operation_lock():
            return compile_assignments(assignments, game_dir)
    game = manager.explicit_install(require_sandbox(game_dir))
    if CACHE.resolve() != CACHE:
        raise ValueError("缓存目录位置异常")
    CACHE.mkdir(exist_ok=True, parents=True)
    version = [manager.MANAGER_VERSION, manager.sha256_file(MARKER), game.build_id]
    sources = {}
    scales = None
    packs = []
    requests = []
    hits = 0
    for source, target in assignments:
        if source.directory not in sources:
            sources[source.directory] = tree_id(source.directory)
        key = signature([version, sources[source.directory], source.state, target])
        dest = CACHE / key
        if dest.resolve() != dest:
            raise ValueError("缓存路径异常")
        try:
            request = cached_request(dest)
            hits += 1
        except (OSError, ValueError, KeyError, TypeError):
            if scales is None:
                scales = SpineBindingScale(game.game_dir, spine_targets())
            with tempfile.TemporaryDirectory(dir=CACHE) as tmp:
                pending = Path(tmp) / "out"
                workspace = StudioWorkspace.materialize(source, target, Path(tmp) / "work", scales)
                workspace.build_pack()
                request = workspace.stage_payload(pending / "pack")
                stamp = signature([tree_id(pending / "pack"), request])
                (pending / "cache.json").write_text(
                    json.dumps(dict(hash=stamp, request=request)), "utf8"
                )
                if tree_id(source.directory) != sources[source.directory]:
                    raise RuntimeError("生成期间皮肤文件已更改，请重试。")
                if dest.is_dir():
                    shutil.rmtree(dest)
                pending.rename(dest)
        packs.append(dest / "pack")
        if request:
            requests.append(request)
    result = manager.install_many(manager.DEFAULT_RUNTIME, packs, game, spine_requests=requests)
    active = {p.parent for p in packs}
    for folder in CACHE.iterdir():
        if (
            folder not in active
            and re.fullmatch("[a-f0-9]{64}", folder.name)
            and folder.resolve() == folder
        ):
            shutil.rmtree(folder, ignore_errors=True)
    return dict(result, compiled=len(packs) - hits, cache_hits=hits)
