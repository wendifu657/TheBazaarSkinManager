import tkinter as tk
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import patch

import studio_v2
from manager_v2 import Window


def test():
    root = tk.Tk()
    root.withdraw()
    app = Window(root)
    root.update()
    old = dict(app.studio.bindings)
    slot = "Stelle|Skin_STE_01/A"
    with TemporaryDirectory() as tmp, patch.object(studio_v2, "DATA", Path(tmp)):
        app.studio.bind(None, [slot])
        app.refresh()
        app.add_button.invoke()
        root.update()
        children = app.slots.get_children()
        assert slot in children and not set(children) & app.studio.bindings.keys()
        assert app.slots.item(slot, "values")[0] == "斯黛尔 · 默认皮肤"
        assert children[0].endswith("_01/A")
        app.slots.selection_set([slot, children[-1]])
        app.bind_button.invoke()
        root.update()
        assert app.filter.get() == "已绑定"
        assert set(app.slots.selection()) == {slot, children[-1]}
        assert app.studio.bindings[slot] == app.name
        assert all(app.studio.bindings[k] == v for k, v in old.items() if k != slot)
        app.unbind_button.invoke()
        app.add_button.invoke()
        assert slot in app.slots.get_children()
        print("PASS", len(children), app.bind_button.cget("text"))
    app.close()


if __name__ == "__main__":
    test()
