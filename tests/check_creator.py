"""Run with PYTHONPATH=tools and the existing v2 sandbox. Never deploy."""

import json
import tempfile
import wave
import zipfile
from pathlib import Path
from unittest.mock import patch

import skin_creator as c
import studio_v2
from PIL import Image
from voice_editor import VoiceDraft


def fixture(root):
    img = Image.new("RGBA", (256, 512), "teal")
    img.save(root / "sample.png")
    (root / "sample.atlas").write_text(
        "sample.png\nsize: 256,512\nfilter: Linear,Linear\nbox\n  bounds: 0,0,256,512\n"
    )
    model = {
        "skeleton": {"spine": "4.2.32", "width": 256, "height": 512},
        "bones": [{"name": "root"}],
        "slots": [{"name": "art", "bone": "root", "attachment": "box"}],
        "skins": [
            {
                "name": "default",
                "attachments": {"art": {"box": {"width": 256, "height": 512, "x": 20, "y": 50}}},
            }
        ],
        "animations": {"extra": {}, "pose42": {}, "extra_2": {}},
    }
    rig = root / "sample.json"
    rig.write_text(json.dumps(model))
    return rig


def main():
    studio = studio_v2.Studio()
    before = studio.bindings.copy()
    with tempfile.TemporaryDirectory() as td:
        root = Path(td).resolve()
        lib = root / "lib"
        lib.mkdir()
        with (
            patch.multiple(c, DATA=root, LIBRARY=lib),
            patch.multiple(studio_v2, DATA=root, LIBRARY=lib),
        ):
            project = c.Project(studio)
            assert not list(lib.iterdir())
            model = fixture(root)
            archive = root / "model.zip"
            with zipfile.ZipFile(archive, "w") as z:
                for ext in ("json", "atlas", "png"):
                    asset = model.with_suffix("." + ext)
                    z.write(asset, "model/" + asset.name)
            work, names = project.prepare_model(archive)
            assert "pose42" in names
            for invalid in ("", "missing"):
                try:
                    project.accept_model(work, invalid)
                except ValueError:
                    pass
                else:
                    raise AssertionError("Unspecified or absent action accepted")
                assert project.pack.state["animation"]["mode"] == "none"
            print(project.accept_model(work, "pose42"))
            anim = project.pack.state["animation"]
            assert (
                "battle_intro" not in anim["scene_actions"]
                and anim["scene_actions"]["idle"] == "pose42"
            )
            assert anim["placement"]["root_y_offset"] == 206
            assert anim["placement"]["root_x_offset"] == -20
            print(anim["placement"])
            for target in studio.targets.values():
                studio.scale.plan(anim, project.pack.state["target"], target)
            model.write_text("{}")
            try:
                project.prepare_model(model)
            except ValueError:
                pass
            else:
                raise AssertionError("Broken rig accepted")
            assert anim == project.pack.state["animation"]
            image = c.open_art(root / "sample.png")
            for slot in c.SLOTS:
                project.crops[slot] = c.Crop(image)
            project.crops[c.BOARD].x = 0.1
            sound = root / "test.wav"
            with wave.open(str(sound), "wb") as f:
                f.setparams((1, 2, 44100, 0, "NONE", "none"))
                f.writeframes(bytes(44100))
            voice = VoiceDraft(project.pack, project.pack.state["target"])
            voice.add(voice.events[0], [sound])
            voice.save(True, 100)
            voice.close()
            pack, archive = project.publish("取景测试", True)
            project.close()
            for slot, (_, size) in c.SLOTS.items():
                with Image.open(pack.visual_path(slot)) as out:
                    assert out.size == size
                    if slot == c.BOARD or slot in c.BADGES:
                        assert (
                            out.getpixel((0, 0))[3] == 0
                            and out.getpixel((size[0] // 2, size[1] // 2))[3] == 255
                        )
            with zipfile.ZipFile(archive) as z:
                assert not any(
                    n.startswith(("studio.json", "crop-originals/")) for n in z.namelist()
                )
                assert z.testzip() is None
                print(z.namelist())
            key = studio.import_pack(archive)
            assert studio.packs[key].audio_manifest()["routes"][0]["variants"]
            assert len(studio.packs[key].state["visual_slots"]) == 6
            saved = pack.state_path.read_bytes()
            copy = c.Project(studio, pack)
            assert copy.crops[c.BOARD].x == 0.1
            copy.crops[c.BOARD] = None
            clone, _ = copy.publish("副本", False)
            copy.close()
            assert c.BOARD not in clone.state["visual_slots"]
            assert pack.state_path.read_bytes() == saved
            assert before == studio.bindings
            print("OK", len(studio.targets), "targets")


if __name__ == "__main__":
    main()
