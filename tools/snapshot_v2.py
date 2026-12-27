"""One-way migration. Read 1.x, verify originals, never reuse its install record."""

import hashlib
import json
import shutil
import sys
from pathlib import Path

from v2_paths import DATA, GAME, LIBRARY, MARKER, STEAM


def read(path):
    return json.loads(path.read_text("utf-8-sig"))


def digest(path):
    with path.open("rb") as stream:
        return hashlib.file_digest(stream, "sha256").hexdigest()


def fingerprints(old, portable):
    record = read(old / "manager/install-manifest.json")
    game = Path(record["game"]["game_dir"])
    files = [
        old / "manager/studio-settings.json",
        old / "manager/install-manifest.json",
        portable / "TheBazaarModManager.exe",
        game / "BepInEx/config/bazaar-skin-manager.the-bazaar.runtime.cfg",
        game / "BepInEx/plugins/BazaarSkinManagerRuntime/BazaarSkinManager.Runtime.dll",
        Path.home() / "AppData/Local/BazaarSkinManager/data-location.json",
    ]
    files.extend(Path(p["target"]) for p in record["native_patches"])
    files.extend(p for p in (old / "manager/workspaces").rglob("*") if p.is_file())
    return {str(p): digest(p) if p.exists() else None for p in files}


def create(old, portable, scan):
    if DATA.exists() or DATA.resolve() != DATA or DATA.resolve().is_relative_to(old.resolve()):
        raise FileExistsError(DATA)
    before = fingerprints(old, portable)
    record = read(old / "manager/install-manifest.json")
    settings = read(old / "manager/studio-settings.json")
    live = Path(record["game"]["game_dir"]).resolve()
    originals = {Path(row["target"]).resolve(): row for row in record["native_patches"]}
    catalog = record.get("native_catalog_patch")
    if catalog:
        originals[Path(catalog["target"]).resolve()] = catalog
    paths = {Path(p): None for p in record["game_fingerprint"]["files"]}
    paths[Path("TheBazaar_Data/StreamingAssets/aa/catalog.bin")] = None
    paths[Path("TheBazaar_Data/Managed/spine-csharp.dll")] = None
    for resources in read(scan)["verified"].values():
        for rel, sha in resources.items():
            paths[Path(rel)] = sha
    paths.update({p.relative_to(live): r["original_sha256"] for p, r in originals.items()})
    for rel, expected in paths.items():
        path = (live / rel).resolve()
        if not path.is_relative_to(live) or not (GAME / rel).resolve().is_relative_to(GAME):
            raise ValueError(rel)
        if path in originals:
            path = Path(originals[path]["backup"])
        dest = GAME / rel
        dest.parent.mkdir(parents=True, exist_ok=True)
        shutil.copyfile(path, dest)
        if expected and digest(dest) != expected:
            raise ValueError(f"Original bundle differs: {dest}")
    shutil.copyfile(record["game"]["manifest"], STEAM / "appmanifest_1617400.acf")
    for item in settings["managed_workspaces"]:
        folder = Path(item["path"])
        shutil.copytree(
            folder,
            LIBRARY / folder.name,
            ignore=shutil.ignore_patterns("animation-runtime", "__pycache__"),
        )
    assignments = {
        k: Path(v["pack_path"]).name for k, v in settings["assignments"].items() if v["enabled"]
    }
    (DATA / "bindings.json").write_text(json.dumps(assignments, indent=2), encoding="utf8")
    (DATA / "before.json").write_text(json.dumps(before, indent=2), encoding="utf8")
    MARKER.write_text(
        json.dumps(dict(format=2, build=record["game"]["build_id"], resources=len(paths))),
        encoding="utf8",
    )
    print(len(paths), len(list(LIBRARY.iterdir())), len(assignments), len(before))


if __name__ == "__main__":
    create(*map(Path, sys.argv[1:]))
