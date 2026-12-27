"""Exercise real-time portrait creation in an isolated library. No game deployment."""

import json
import sys
import tempfile
import threading
import time
import tkinter as tk
import zipfile
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

import mod_studio_core
import skin_creator as creator
import studio_v2
from check_creator import fixture
from manager_v2 import Window
from mod_studio_core import StudioWorkspace
from pack_checks import PORTRAIT_EVENTS as creator_events
from pack_checks import skeleton_check
from PIL import Image
from portrait_ui import PortraitEditor
from preview_media import MotionSource


def main():
    sample = sys.argv[1:]
    sys.argv.append("--self-test")
    root = tk.Tk()
    root.withdraw()
    app = Window(root)
    errors = []
    root.report_callback_exception = lambda typ, value, tb: errors.append(value)

    def wait(check):
        until = time.monotonic() + 15
        while not check() and time.monotonic() < until:
            root.update()
            if errors:
                raise errors[0]
            time.sleep(0.02)
        assert check(), errors

    def fake_error(title, text, **kwargs):
        raise AssertionError((title, text))

    with tempfile.TemporaryDirectory() as td:
        folder = Path(td).resolve()
        lib = folder / "lib"
        lib.mkdir()
        start = dict(app.studio.bindings)
        with (
            patch.multiple(creator, DATA=folder, LIBRARY=lib),
            patch.multiple(studio_v2, DATA=folder, LIBRARY=lib),
            patch.object(mod_studio_core, "manager_root", return_value=folder / "manager"),
            patch("tkinter.messagebox.showerror", side_effect=fake_error),
            patch("tkinter.messagebox.showwarning", side_effect=fake_error),
        ):
            dialog = app.create_skin()
            project = dialog.project
            rig, action = (Path(sample[0]), sample[1]) if sample else (fixture(folder), "pose42")
            work, _names = project.prepare_model(rig)
            project.accept_model(work, action)
            dialog.refresh()
            assert not dialog.live_btn.instate(["disabled"])
            editor = PortraitEditor(dialog, None)
            wait(lambda: editor.stage.frames)
            original = editor.camera.copy()
            editor.stage.canvas.winfo_width = lambda: 460
            editor.stage.canvas.winfo_height = lambda: 460
            editor.stage.draw()
            editor.scale(143)
            editor.press(SimpleNamespace(x=20, y=30))
            editor.drag(SimpleNamespace(x=26, y=42))
            assert all(editor.fields[key].current() == 0 for key in creator_events)
            secondary = next(name for name in _names if name != action)
            mapping = dict.fromkeys(creator_events, secondary)
            for key, value in mapping.items():
                editor.fields[key].set(value)
            editor.preview("defeat")
            wait(lambda: editor.stage.frames)
            assert editor.stage.choices.get() == secondary
            assert editor.fields["action"].get() == action
            editor.fps.set("15")
            editor.save()
            camera = project.pack.state["animation"]["portrait_spine"]
            assert all(camera[k] == v for k, v in mapping.items())
            reopened = PortraitEditor(dialog, None)
            assert all(reopened.fields[k].get() == v for k, v in mapping.items())
            reopened.close()
            assert camera["action"] == action and camera["fps"] == 15
            assert camera["span"] < original["span"] and camera["cx"] != original["cx"]
            assert project.pack.state["animation"]["placement"]["animation"] == action
            pack, z = project.publish("动态头像测试", True)
            dialog.finish()
            skeleton_check(pack)
            with Image.open(pack.visual_path(creator.BOARD)) as img:
                print("Fallback", img.size, img.getbbox())
                assert img.getbbox() and img.getpixel((0, 0))[3] == 0
                assert img.size == (1024, 1024)
            with zipfile.ZipFile(z) as a:
                manifest = json.loads(a.read("mod.json"))
                live = manifest["animation"]["portrait_spine"]
                assert all(live[k] == v for k, v in mapping.items())
                assert live["auto_still"]
                for key in ("json", "atlas", "texture"):
                    assert live[key] in a.namelist()
            uid = app.studio.import_pack(z)
            imported = app.studio.packs[uid]
            skeleton_check(imported)
            assert imported.state["animation"]["portrait_spine"] == live
            target = app.studio.targets["Dooley|Skin_DOO_01/A"]
            other = StudioWorkspace.materialize(
                imported, target, folder / "compiled", app.studio.scale
            )
            other.build_pack()
            req = other.stage_payload(folder / "payload")
            assert creator.BOARD not in req["suppress_visual_slots"]
            compiled = json.loads((folder / "payload/mod.json").read_text("utf8"))
            assert compiled["animation"]["portrait_spine"] == live
            assert any(
                r["slot"] == creator.BOARD and not r.get("deployment")
                for r in compiled["visual_replacements"]
            )
            duplicate = creator.Project(app.studio, pack)
            for key in creator_events:
                duplicate.configure_portrait({**live, key: "nonexistent"})
                try:
                    skeleton_check(duplicate.pack)
                except ValueError as error:
                    assert creator_events[key] in str(error)
                else:
                    raise AssertionError(key)
            duplicate.configure_portrait(None)
            still, _ = duplicate.publish("静态", False)
            assert not still.state["animation"].get("portrait_spine")
            assert still.visual_path(creator.BOARD)
            duplicate.close()
            assert pack.state["animation"]["portrait_spine"] == live
            legacy = next(
                (p for p in app.studio.packs.values() if p.state["animation"].get("portrait_idle")),
                None,
            )
            if legacy:
                before = legacy.state_path.read_bytes()
                copy = creator.Project(app.studio, legacy)
                sheet = copy.pack.state["animation"]["portrait_idle"]["sheet"]
                action = copy.pack.state["animation"]["placement"]["animation"]
                seq = MotionSource().frames(copy.pack, action, threading.Event(), rgba=True)
                _, _, (scale, cx, cy) = next(seq)
                seq.close()
                copy.configure_portrait(
                    {"action": action, "cx": cx, "cy": cy, "span": 500 / scale, "fps": 30}
                )
                new, _ = copy.publish("测试旧包", False)
                assert (
                    "portrait_idle" not in new.state["animation"]
                    and sheet not in new.state["animation"]["files"]
                )
                assert legacy.state_path.read_bytes() == before
                copy.close()
            assert start == app.studio.bindings
            print(
                "Portrait editing, fallback, cross-role staging, ZIP, static and legacy checks passed"
            )
    root.destroy()


if __name__ == "__main__":
    main()
