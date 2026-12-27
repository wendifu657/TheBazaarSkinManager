"""Exercise the UI on throwaway workspaces, including rename and delete errors."""

import json
import sys
import tkinter as tk
import zipfile
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import patch

import studio_v2
from manager_v2 import Window
from mod_studio_core import StudioWorkspace
from PIL import Image


def read(p):
    return json.loads(p.read_text("utf-8-sig"))


def fixture(folder, name):
    pack = StudioWorkspace.create(
        name,
        root=folder,
        name=name,
        hero="Vanessa",
        skin="Skin_VAN_01/A",
        skin_name_contains="VAN_01a",
    )
    pack.import_pil_image("portrait_gameplay", Image.new("RGBA", (124, 124), "teal"))
    pack.build_pack()
    return pack


def main():
    sys.argv.append("--self-test")
    with TemporaryDirectory() as td:
        data = Path(td).resolve()
        library = data / "manager" / "workspaces"
        library.mkdir(parents=True)
        s1 = "Vanessa|Skin_VAN_01/A"
        s2 = "Dooley|Skin_DOO_01/A"
        s3 = "Stelle|Skin_STE_01/A"
        old = {s1: "one", s2: "one", s3: "two"}
        path = data / "bindings.json"
        studio_v2.save_json(path, old)
        first = fixture(library, "one")
        fixture(library, "two")
        with (
            patch.multiple(studio_v2, DATA=data, LIBRARY=library),
            patch("data_storage.location_file", return_value=data / "loc.json"),
            patch("tkinter.messagebox.showerror", side_effect=AssertionError),
        ):
            root = tk.Tk()
            root.withdraw()
            app = Window(root)
            root.update()
            assert app.root.title() == "大巴扎皮肤管理器"
            assert app.name == "one" and app.page == 2
            gal = app.gallery
            studio = app.studio
            gal.query.set("机器人")
            assert gal.items == ["one"]
            gal.query.set("不存在")
            assert not gal.current() and all(b.instate(["disabled"]) for b in gal.controls)
            gal.query.set("one")
            assert gal.current() == "one"
            dlg = gal.rename()
            entry = next(w for w in dlg.winfo_children() if w.winfo_class() == "TEntry")
            entry.delete(0, "end")
            entry.insert(0, "   ")
            row = dlg.winfo_children()[-1]
            save = next(w for w in row.winfo_children() if w.cget("text") == "保存")
            save.invoke()
            assert dlg.winfo_exists()
            entry.insert(0, "海盗测试 · 副本")
            save.invoke()
            root.update()
            assert not dlg.winfo_exists() and app.name == "one"
            assert read(first.state_path)["pack"]["name"] == "海盗测试 · 副本"
            assert read(first.directory / "mod.json")["name"] == "海盗测试 · 副本"
            assert read(first.state_path)["pack"]["id"] == "one"
            assert read(path) == old
            with zipfile.ZipFile(studio.export_pack("one")) as z:
                assert json.loads(z.read("mod.json"))["name"] == "海盗测试 · 副本"
            app.switch(0)
            assert "副本" in app.slots.item(s1, "values")[1]
            app.switch(2)
            with patch("tkinter.messagebox.askyesno", return_value=False) as ask:
                gal.remove()
                assert "机器人" in ask.call_args.args[1] and "海盗" in ask.call_args.args[1]
            assert first.directory.exists() and read(path) == old
            with patch.object(Path, "rename", side_effect=PermissionError("locked")):
                try:
                    studio.delete_pack("one")
                except PermissionError:
                    pass
                else:
                    raise AssertionError("Expected a locked workspace")
            assert studio.bindings == old == read(path) and not studio.recycled()
            with patch("tkinter.messagebox.askyesno", return_value=True):
                gal.remove()
            root.update()
            assert studio.bindings == read(path) == {s3: "two"}
            assert app.name == "two" and not first.directory.exists()
            assert len(studio.recycled()) == 1
            reopened = studio_v2.Studio()
            assert list(reopened.packs) == ["two"] and len(reopened.recycled()) == 1
            app.switch(4)
            (item,) = app.settings.list.get_children()
            app.settings.list.selection_set(item)
            root.update()
            app.settings.button.invoke()
            root.update()
            assert app.page == 2 and app.name == "one" and first.directory.exists()
            assert studio.bindings == {s3: "two"} and not studio.recycled()
            app.switch(3)
            app.creator.name.set("未保存")
            with patch("tkinter.messagebox.askyesno", return_value=False):
                app.switch(0)
                assert app.page == 3 and app.creator
            with patch("tkinter.messagebox.askyesno", return_value=True):
                app.switch(2)
                assert app.page == 2 and not app.creator
                gal.query.set("")
                gal.remove()
                gal.remove()
            root.update()
            assert not studio.packs and not studio.bindings and not app.name
            app.switch(0)
            app.switch(4)
            assert len(studio.recycled()) == 2
            app.close()
    print(
        "PASS library UI, rename, export, rollback, deletion, restore, empty state and draft navigation"
    )


if __name__ == "__main__":
    main()
