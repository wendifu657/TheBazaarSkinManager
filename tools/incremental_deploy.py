"""Plan skin changes against the currently installed, verified transaction."""

import copy
import hashlib
import json
import logging
import os
import re
import shutil
import tempfile
from collections import defaultdict
from contextlib import ExitStack, contextmanager
from contextvars import ContextVar
from pathlib import Path

import bazaar_skin_manager as manager


LOGGER = logging.getLogger(__name__)
native_inputs = ContextVar("native_inputs", default=({}, None))
operation_active = ContextVar("deployment_active", default=False)


@contextmanager
def operation_lock():
    from data_storage import location_file

    root = location_file().parent
    root.mkdir(parents=True, exist_ok=True)
    with (root / "deployment.lock").open("a+b") as lock:
        if os.name == "nt":
            import msvcrt

            lock.seek(0)
            try:
                msvcrt.locking(lock.fileno(), msvcrt.LK_NBLCK, 1)
            except OSError as error:
                raise RuntimeError("另一个皮肤部署或取消操作正在运行。") from error
        else:
            import fcntl

            fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
        token = operation_active.set(True)
        try:
            yield
        finally:
            operation_active.reset(token)


def _json(path):
    return json.loads(path.read_text(encoding="utf-8-sig"))


def _pack_path(root, pack_id):
    path = (root / pack_id).resolve()
    if path.parent != root or path.name != pack_id:
        raise ValueError(f"Invalid managed pack id: {pack_id}")
    return path


def _identity(request):
    package = request["package"]
    return {
        "target": request["target"],
        "package": {key: package.get(key) for key in (
            "json_sha256", "atlas_sha256", "texture_sha256", "source_version"
        )},
        "placement": request["placement"],
        "overrides": request.get("bundle_overrides") or {},
    }


def _native_dependencies(packs, manifests, requests, game, digest, installed=False):
    spine = manager._spine_module()
    adapters = {adapter.adapter_id: adapter for adapter in spine.targets()} if requests else {}
    requests_by_adapter = {}
    spine_paths = {}
    dependencies = defaultdict(list)
    for request in requests:
        adapter_id = request["adapter_id"]
        if adapter_id in requests_by_adapter:
            raise ValueError(f"Duplicate Spine adapter: {adapter_id}")
        requests_by_adapter[adapter_id] = request
        adapter = adapters[adapter_id]
        if adapter.supported_builds and game.build_id not in adapter.supported_builds:
            raise ValueError(f"Spine adapter no longer supports this build: {adapter_id}")
        paths = tuple(spine._bundle_path(game, contract) for contract in spine._bundle_contracts(adapter))
        if installed:
            previously_deployed = {Path(item["target"]) for item in request["deployed_bundles"]}
            if previously_deployed != set(paths):
                raise ValueError(f"Previously installed Spine files differ for {adapter_id}")
        else:
            package = request["package"]
            for key in ("json", "atlas", "texture"):
                path = Path(package[f"{key}_path"]).resolve()
                path.relative_to(Path(package["root"]).resolve())
                if digest(path) != package[f"{key}_sha256"]:
                    raise ValueError(f"Spine input changed: {path}")
        spine_paths[adapter_id] = set(paths)

    exclusions = {}
    for pack, manifest in zip(packs, manifests):
        adapter_id = (manifest.get("adapter") or {}).get("id")
        request = requests_by_adapter.get(adapter_id, {})
        suppressed = set(request.get("suppress_visual_slots") or [])
        if suppressed:
            exclusions[str(pack.resolve()).casefold()] = suppressed
        index = _json(pack / "asset-index.json")["files"] if installed else {}
        for spec in manager.native_patch_specs(pack):
            if spec["slot"] in suppressed:
                continue
            binding = spec["deployment"]
            path = manager.native_patch_target(game, binding)
            image = (pack / spec["file"]).resolve()
            image.relative_to(pack)
            image_hash = digest(image)
            if installed and image_hash != index[spec["file"]]["sha256"]:
                raise ValueError(f"Previously installed native input changed: {image}")
            dependencies[path].append(
                (spec["slot"], binding["unity_version"], binding["asset_name"],
                 tuple(binding["target_size"]), image_hash)
            )

    for adapter_id, request in requests_by_adapter.items():
        signature = _identity(request)
        for path in spine_paths[adapter_id]:
            dependencies[path].append((adapter_id, signature))
    return dependencies, spine_paths, exclusions


def _verified_original(record, digest):
    path = Path(record["target"])
    backup = Path(record["backup"]).resolve()
    backup.relative_to((manager.manager_root() / "native-backups").resolve())
    if digest(path) != record["patched_sha256"] or digest(backup) != record["original_sha256"]:
        raise ValueError(f"Game bundle or its backup changed: {path}")
    return backup


def _pack_manifest(source, manifest, requests):
    adapter_id = (manifest.get("adapter") or {}).get("id")
    request = requests.get(adapter_id)
    if request is None:
        return (source / "mod.json").read_bytes()
    manifest = copy.deepcopy(manifest)
    animation = manifest.setdefault("animation", {})
    animation["runtime_ready"] = True
    animation["suppress_visual_slots"] = sorted(set(request.get("suppress_visual_slots") or []))
    return manager.serialized_json(manifest).encode("utf-8")


def _pack_files(directory, digest):
    return {
        path.relative_to(directory): digest(path)
        for path in directory.rglob("*")
        if path.is_file() and path != directory / "mod.json"
    }


def _stage_packs(staging, packs, manifests, requests, previous, digest):
    old = {item["id"].casefold(): item for item in previous["packs"]}
    root = manager.mods_root().resolve()
    by_adapter = {request["adapter_id"]: request for request in requests}
    records = []
    replacements = []
    reused = []
    for source, manifest in zip(packs, manifests):
        pack_id = manifest["id"]
        destination = _pack_path(root, pack_id)
        contents = _pack_manifest(source, manifest, by_adapter)
        digest_manifest = hashlib.sha256(contents).hexdigest()
        entry = {
            "path": str(destination),
            "id": pack_id,
            "version": manifest["version"],
            "target": manifest.get("target"),
            "source_pack": manifest.get("source_pack"),
            "manifest_sha256": digest_manifest,
        }
        if (old.get(pack_id.casefold()) == entry
                and _pack_files(source, digest) == _pack_files(destination, digest)):
            reused.append(pack_id)
        else:
            staged = staging / f"pack-{len(records):02d}"
            shutil.copytree(source, staged)
            (staged / "mod.json").write_bytes(contents)
            replacements.append((destination, staged))
        records.append(entry)
    active = {row["id"].casefold() for row in records}
    removed = [row["id"] for key, row in old.items() if key not in active]
    replacements.extend((Path(old[pack_id.casefold()]["path"]), None) for pack_id in removed)
    return records, replacements, reused, removed


def _plan_native(staging, packs, requests, game, previous, originals, selected, spine_paths, excluded):
    old_patches = {Path(row["target"]): row for row in previous["native_patches"]}
    if not selected:
        return list(old_patches.values()), previous["spine_replacements"], previous.get("native_catalog_patch"), []

    reused_requests = {request["adapter_id"]: request for request in previous["spine_replacements"]}
    normalized = []
    token = native_inputs.set((originals, selected))
    try:
        prepared = manager.prepare_native_patches_many(
            packs, game, staging, excluded_slots_by_pack=excluded
        )
        for request in requests:
            adapter_id = request["adapter_id"]
            if not (spine_paths[adapter_id] & selected):
                normalized.append(reused_requests[adapter_id])
                continue
            folder = staging / f"spine-{len(normalized):02d}"
            folder.mkdir()
            prepared, new_requests = manager._spine_module().prepare_spine_native_patches(
                [request], game, folder, prepared
            )
            normalized.extend(new_requests)
        retained = [row for path, row in old_patches.items() if path not in selected]
        catalog = manager.prepare_native_catalog_patch(retained + prepared, game, staging)
    finally:
        native_inputs.reset(token)

    def record_only(row):
        return {key: value for key, value in row.items() if key != "staged"}

    changes = [(Path(row["target"]), Path(row["staged"]), row) for row in prepared]
    prepared_paths = {path for path, _, _ in changes}
    changes.extend((path, originals[path], None)
                   for path in (old_patches.keys() & selected) - prepared_paths)
    catalog_path = manager.addressables_catalog_path(game)
    if catalog is not None:
        changes.append((catalog_path, Path(catalog["staged"]), catalog))
    elif catalog_path in originals:
        changes.append((catalog_path, originals[catalog_path], None))
    return retained + [record_only(row) for row in prepared], normalized, catalog and record_only(catalog), changes


def _verify_previous(runtime, game, previous, digest):
    if previous.get("schema_version") != 4 or previous.get("deployment_warnings"):
        raise ValueError("The previous deployment needs a full compatibility check")
    if manager.fingerprint(game) != previous.get("game_fingerprint"):
        raise ValueError("The game installation changed")
    plugin = previous["plugin"]
    plugin_path = game.game_dir / "BepInEx" / "plugins" / "BazaarSkinManagerRuntime" / runtime.name
    if Path(plugin["path"]) != plugin_path or digest(plugin_path) != plugin["sha256"]:
        raise ValueError("The runtime needs to be installed again")
    config = previous["runtime_config"]
    config_path = game.game_dir / "BepInEx" / "config" / manager.RUNTIME_CONFIG_FILENAME
    root = manager.mods_root().resolve()
    matches = re.findall(r"(?m)^ModsRoot\s*=[ \t]*(.*)$", config_path.read_text(encoding="utf-8-sig"))
    if Path(config["path"]) != config_path or len(matches) != 1 or Path(matches[0].strip()) != root:
        raise ValueError("The runtime pack directory changed")
    if not manager.bepinex_status(game.game_dir)["ready"]:
        raise ValueError("BepInEx needs repair")
    compatibility = previous["runtime_compatibility"]
    if Path(compatibility["path"]) != manager.runtime_compatibility_path() or digest(Path(compatibility["path"])) != compatibility["sha256"]:
        raise ValueError("The runtime compatibility file changed")
    installed_paths = []
    installed_manifests = []
    for row in previous["packs"]:
        path = _pack_path(root, row["id"])
        if Path(row["path"]) != path or digest(path / "mod.json") != row["manifest_sha256"]:
            raise ValueError(f"Managed pack manifest changed: {path}")
        installed_paths.append(path)
        installed_manifests.append(_json(path / "mod.json"))
    return installed_paths, installed_manifests


def _commit(staging, files, pack_changes, record, previous, digest):
    with ExitStack() as temporary, ExitStack() as rollback:
        def replace_file(path, source):
            path.parent.mkdir(parents=True, exist_ok=True)
            if path.is_file():
                folder = Path(temporary.enter_context(tempfile.TemporaryDirectory(dir=path.parent)))
                backup = folder / path.name
                try:
                    os.link(path, backup)
                except OSError:
                    shutil.copy2(path, backup)
                rollback.callback(os.replace, backup, path)
            else:
                rollback.callback(path.unlink, missing_ok=True)
            manager.atomic_copy_file(source, path)

        for path, staged, row in files:
            if path.is_file() and digest(path) == digest(staged):
                continue
            if row:
                backup = Path(row["backup"])
                if not backup.is_file():
                    replace_file(backup, path)
                if manager.sha256_file(backup) != row["original_sha256"]:
                    raise RuntimeError(f"Invalid original game backup: {backup}")
            replace_file(path, staged)
            expected = row["patched_sha256"] if row else digest(staged)
            if manager.sha256_file(path) != expected:
                raise RuntimeError(f"Unable to verify deployment file: {path}")

        for destination, source in pack_changes:
            destination.parent.mkdir(parents=True, exist_ok=True)
            folder = Path(temporary.enter_context(tempfile.TemporaryDirectory(dir=destination.parent)))
            if source is not None:
                shutil.copytree(source, folder / "incoming")
            if destination.is_dir():
                old = folder / "previous"
                destination.rename(old)
                rollback.callback(os.replace, old, destination)
            if source is not None:
                (folder / "incoming").rename(destination)
                rollback.callback(shutil.rmtree, destination)

        if record != previous:
            staged_record = staging / "install-manifest.json"
            staged_record.write_bytes(manager.serialized_json(record).encode("utf-8"))
            replace_file(manager.manager_root() / "install-manifest.json", staged_record)
        rollback.pop_all()


def redeploy(runtime, packs, manifests, game, requests, previous):
    """Reuse intact managed files, or hand incompatible state to full recovery."""
    hashes = {}

    def digest(path):
        if path not in hashes:
            hashes[path] = manager.sha256_file(path)
        return hashes[path]

    with tempfile.TemporaryDirectory(prefix="bazaar-redeploy-") as temp:
        staging = Path(temp)
        try:
            old_packs, old_manifests = _verify_previous(runtime, game, previous, digest)
            old, _, _ = _native_dependencies(
                old_packs, old_manifests, previous["spine_replacements"], game, digest, installed=True
            )
            new, spine_paths, exclusions = _native_dependencies(packs, manifests, requests, game, digest)
            native_rows = previous["native_patches"]
            if {Path(row["target"]) for row in native_rows} != old.keys():
                raise ValueError("The previous deployment has incomplete native coverage")
            catalog = previous.get("native_catalog_patch")
            checked_rows = native_rows + ([catalog] if catalog else [])
            originals = {Path(row["target"]): _verified_original(row, digest) for row in checked_rows}
            selected = {path for path in old.keys() | new.keys() if old.get(path) != new.get(path)}
            # A Spine request may cover multiple bundles (for example, Rage).
            # Keep that request and all overlapping writes in one component.
            while True:
                together = set().union(*(paths for paths in spine_paths.values() if paths & selected))
                if together <= selected:
                    break
                selected.update(together)
            patches, normalized, catalog, files = _plan_native(
                staging, packs, requests, game, previous, originals, selected, spine_paths, exclusions
            )
            records, pack_changes, reused, removed = _stage_packs(
                staging, packs, manifests, requests, previous, digest
            )
        except (KeyError, OSError, RuntimeError, TypeError, ValueError) as error:
            LOGGER.info("Full deployment required: %s", error)
            return None
        record = dict(previous, manager={"version": manager.MANAGER_VERSION}, packs=records,
                      pack=records[0] if records else None, spine_replacements=normalized,
                      native_patches=patches, native_catalog_patch=catalog)
        if digest(runtime) != previous["plugin"]["sha256"]:
            # Upgrade a verified runtime without invalidating unrelated Unity bundles.
            release = manager.runtime_release_info(runtime)
            plugin = dict(previous["plugin"], sha256=release["sha256"])
            record.update(plugin=plugin, runtime=dict(release, path=plugin["path"]))
            files.append((Path(plugin["path"]), runtime, None))
        _commit(staging, files, pack_changes, record, previous, digest)
        return dict(record, deployment_changes={
            "updated": [row["id"] for row in records if row["id"] not in reused],
            "reused": reused, "removed": removed, "rebuilt_bundles": len(selected & new.keys()),
        })
