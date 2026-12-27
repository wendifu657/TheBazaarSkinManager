"""Exercise creation in a temporary library with the local preview player."""

import sys
import tempfile
import time
import tkinter as tk
from pathlib import Path
from unittest.mock import patch

import skin_creator as c
import studio_v2
from check_creator import fixture
from creator_ui import IdlePicker
from manager_v2 import Window, describe
from scene_editor import SceneEditor
from voice_editor import VoiceEditor


def main():
    sys.argv.append("--self-test")
    root = tk.Tk()
    root.withdraw()
    errors = []
    app = Window(root)
    root.report_callback_exception = lambda typ, val, tb: errors.append(val)

    def wait(ok):
        deadline = time.monotonic() + 12
        while not ok() and time.monotonic() < deadline:
            root.update()
            time.sleep(0.02)
            if errors:
                raise errors[0]
        assert ok()

    with tempfile.TemporaryDirectory() as td:
        base = Path(td).resolve()
        lib = base / "skinstest"
        lib.mkdir()
        with (
            patch.multiple(c, DATA=base, LIBRARY=lib),
            patch.multiple(studio_v2, DATA=base, LIBRARY=lib),
            patch(
                "tkinter.messagebox.showerror",
                side_effect=lambda *a, **kw: errors.append(ValueError(a)),
            ),
        ):
            original = dict(app.studio.bindings)
            creator = app.create_skin()
            creator.name.set("临时测试")
            rig = fixture(base)
            creator.use_image(c.open_art(base / "sample.png"))
            creator.fill()
            creator.size = (320, 320)
            assert creator.preview(c.BOARD).getbbox()
            work, names = creator.project.prepare_model(rig)
            picker = IdlePicker(creator, work, names)
            assert picker.stage.choices.current() == -1
            picker.stage.choices.current(names.index("pose42"))
            picker.stage.start()
            wait(lambda: picker.stage.frames)
            picker.accept()
            creator.project.accept_model(work, picker.choice)
            creator.refresh()
            scene = SceneEditor(app, describe, draft=creator.project.pack, parent=creator.top)
            assert scene.boxes["battle_intro"].current() == 0
            scene.boxes["battle_intro"].current(scene.names.index("extra_2") + 1)
            scene.assign("battle_intro")
            wait(lambda: scene.stage.frames)
            scene.save()
            assert (
                creator.project.pack.state["animation"]["scene_actions"]["battle_intro"]
                == "extra_2"
            )
            voice = VoiceEditor(app.voice, draft=creator.project.pack, parent=creator.top)
            voice.save()
            creator.save(False)
            wait(lambda: not creator.top.winfo_exists())
            assert len(list(lib.iterdir())) == 1
            path = app.studio.packs[app.name].state_path
            before = path.read_bytes()
            duplicate = app.create_skin(True)
            duplicate.clear()
            duplicate.finish()
            assert path.read_bytes() == before and app.studio.bindings == original
            uid = app.name
            app.switch(0)
            integrated = SceneEditor(app, describe)
            wait(lambda: integrated.stage.frames)
            assert integrated.stage.frame_image().size == (1024, 1024)
            zoom, cx, cy, _ = integrated.stage.geometry
            integrated.apply_portrait(
                dict(
                    cx=cx,
                    cy=cy,
                    action="pose42",
                    span=1024 / zoom,
                    fps=30,
                    click="extra",
                    defeat="extra_2",
                )
            )
            integrated.save()
            assert not errors, errors
            assert app.name == uid and app.studio.bindings == original
            saved = app.studio.packs[uid].state["animation"]
            assert saved["portrait_spine"]["click"] == "extra"
            assert saved["scene_actions"]["battle_intro"] == "extra_2"
            assert len(list(lib.iterdir())) == 1
            unchanged = path.read_bytes()
            other = SceneEditor(app, describe)
            other.apply_portrait(None)
            other.save("独立皮肤")
            assert not errors, errors
            assert path.read_bytes() == unchanged and app.name != uid
            assert len(list(lib.iterdir())) == 2 and app.studio.bindings == original
            assert "portrait_spine" not in app.studio.packs[app.name].state["animation"]
            app.switch(2)
            new_uid = app.name
            edited = app.create_skin(True)
            edited.name.set("覆盖编辑")
            edited.save(False, True)
            wait(lambda: not edited.top.winfo_exists())
            assert app.studio.packs[new_uid].state["pack"]["name"] == "覆盖编辑"
            assert len(list(lib.iterdir())) == 2 and app.studio.bindings == original
            assert not errors, errors
            print(
                "Manual selection, motion preview, scene and voice editors, save and copy checks passed."
            )
    root.destroy()


if __name__ == "__main__":
    main()
