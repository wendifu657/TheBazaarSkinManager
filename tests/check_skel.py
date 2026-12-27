"""Run in a temp library with an optional local SKEL fixture and explicit action."""

import json
import shutil
import subprocess
import sys
import tempfile
import threading
import zipfile
from pathlib import Path
from unittest.mock import patch

import skin_creator as creator
import studio_v2
from check_creator import fixture
from preview_media import MotionSource, get_actions, sha256_file
from spine_manager_core import _spine_converter_path


def check(studio, root, rig, action):
    atlas = rig.with_suffix(".atlas")
    if not atlas.is_file():
        (atlas,) = rig.parent.glob("*.atlas")
    files = [rig, atlas, *rig.parent.glob("*.png")]
    original = [sha256_file(p) for p in files]
    archive = root / "素材.zip"
    with zipfile.ZipFile(archive, "w") as z:
        for p in files:
            z.write(p, "model/" + p.name)

    project = creator.Project(studio)
    try:
        work, names = project.prepare_model(rig)
        assert action in names
        zipped, entries = project.prepare_model(archive)
        assert names == entries
        for file in ("model.json", "model.atlas", "model.png"):
            assert (work.directory / "animation" / file).read_bytes() == (
                zipped.directory / "animation" / file
            ).read_bytes()
        print("SKEL and ZIP", project.accept_model(work, action))
        assert "battle_intro" not in project.pack.state["animation"]["scene_actions"]
        player = MotionSource()
        frames = sum(1 for _ in player.frames(project.pack, action, threading.Event()))
        assert frames > 0
        player.release()
        print("Preview frames", frames)
        saved = project.pack.state_path.read_bytes()
        empty = root / "empty.skel"
        empty.write_bytes(b"")
        shutil.copyfile(atlas, empty.with_suffix(".atlas"))
        for p in files[2:]:
            if p.parent != root:
                shutil.copyfile(p, root / p.name)
        try:
            project.prepare_model(empty)
        except ValueError as error:
            assert "SKEL" in str(error)
        else:
            raise AssertionError("Empty SKEL accepted")
        assert saved == project.pack.state_path.read_bytes()
        _pack, exported = project.publish("临时骨骼导入测试", True)
        with zipfile.ZipFile(exported) as z:
            assert not any(n.lower().endswith(".skel") for n in z.namelist())
            data = json.loads(z.read("animation/model.json"))
            assert data["skeleton"]["spine"].startswith("4.2.")
            assert set(names) == set(data["animations"])
        key = studio.import_pack(exported)
        assert len(get_actions(studio.packs[key])) == len(names)
        assert [sha256_file(p) for p in files] == original
        print("Round trip OK", len(names), "actions")
    finally:
        project.close()


def main():
    studio = studio_v2.Studio()
    with tempfile.TemporaryDirectory() as td:
        root = Path(td).resolve()
        lib = root / "library"
        lib.mkdir()
        with (
            patch.multiple(creator, DATA=root, LIBRARY=lib),
            patch.multiple(studio_v2, DATA=root, LIBRARY=lib),
        ):
            if len(sys.argv) == 3:
                rig, action = Path(sys.argv[1]).resolve(), sys.argv[2]
            else:
                model = fixture(root)
                rig = root / "binary.skel"
                action = "pose42"
                subprocess.run(
                    [_spine_converter_path(), model, rig, "-v", "4.2.43"],
                    check=True,
                    capture_output=True,
                    creationflags=subprocess.CREATE_NO_WINDOW,
                )
            check(studio, root, rig, action)


if __name__ == "__main__":
    main()
