"""Exercise scene and audio editing against a throwaway copy of an isolated sandbox."""

import json
import os
import shutil
import sys
import tempfile
import time
import tkinter as tk
from pathlib import Path
from tkinter import messagebox
from types import SimpleNamespace
from unittest.mock import patch


def fail(*args, **kwargs):
    raise AssertionError(args)


def run(src, base):
    os.environ["BAZAAR_V2_HOME"] = str(base)
    from bazaar_skin_manager import sha256_file
    from manager_v2 import Window, describe
    from preview_media import clips_for
    from scene_editor import SceneEditor
    from v2_paths import DATA, GAME, LIBRARY, MARKER, STEAM
    from verify_matrix import verify_files
    from voice_editor import VoiceEditor

    name = "local.hero8.filene"
    source = src / "manager/workspaces" / name
    shutil.copytree(source, LIBRARY / name)
    record = json.loads((src / "manager/install-manifest.json").read_text("utf8"))
    original = Path(record["game"]["game_dir"])
    originals = {Path(p["target"]).resolve(): p for p in record["native_patches"]}
    if record.get("native_catalog_patch"):
        p = record["native_catalog_patch"]
        originals[Path(p["target"]).resolve()] = p
    needed = set(Path(k) for k in record["game_fingerprint"]["files"])
    needed.update(
        [
            Path("TheBazaar_Data/Managed/spine-csharp.dll"),
            Path("TheBazaar_Data/StreamingAssets/aa/catalog.bin"),
        ]
    )
    resources = json.loads(Path("tests/originals-27551845.json").read_text("utf8"))["verified"]
    for key in ["dooley-default", "vanessa-default", "karnok-default", "the-dragons-default"]:
        needed.update(Path(x) for x in resources[key])
    for rel in needed:
        live = (original / rel).resolve()
        dest = GAME / rel
        dest.parent.mkdir(exist_ok=True, parents=True)
        shutil.copyfile(originals.get(live, {}).get("backup", live), dest)
    shutil.copyfile(src / "sandbox/snapshot.json", MARKER)
    shutil.copyfile(
        original.parent.parent / "appmanifest_1617400.acf", STEAM / "appmanifest_1617400.acf"
    )
    bindings = {
        "Dooley|Skin_DOO_01/A": name,
        "Vanessa|Skin_VAN_01/A": name,
        "Karnok|Skin_KAR_01/A": name,
    }
    (DATA / "bindings.json").write_text(json.dumps(bindings))
    root = tk.Tk()
    root.geometry("+5000+5000")
    root.withdraw()
    app = Window(root)
    root.report_callback_exception = fail
    root.geometry("1190x750+5000+5000")
    root.deiconify()
    root.update()
    print("window", root.winfo_reqwidth(), root.winfo_reqheight(), flush=True)

    def wait(check):
        until = time.monotonic() + 10
        while time.monotonic() < until:
            root.update()
            if check():
                return
            time.sleep(0.025)
        raise AssertionError("Timed out")

    with patch.object(messagebox, "showerror", fail):
        ed = SceneEditor(app, describe)
        ed.top.geometry("1160x735+5000+5000")
        wait(lambda: len(ed.stage.frames) > 2)
        print(
            "scene",
            ed.top.winfo_reqwidth(),
            ed.top.winfo_reqheight(),
            ed.stage.canvas.winfo_width(),
            ed.stage.pixel,
            flush=True,
        )
        assert ed.stage.pixel > 1
        ed.press(SimpleNamespace(x=180, y=130))
        ed.drag(SimpleNamespace(x=198, y=152))
        ed.wheel(SimpleNamespace(delta=120))
        assert ed.values["x"].get() > 0 and ed.values["y"].get() < 0
        assert ed.values["size"].get() == 102
        for i in range(1, 4):
            ed.choose_scene(i)
            ed.values["x"].set(i / 10)
            ed.values["size"].set(105 + i)
            ed.values["y"].set(-i / 10)
        for field, action in [
            ("battle_intro", "greet"),
            ("idle", "positive"),
            ("end_day", "negative"),
            ("end_game", "greet"),
            ("victory", "positive"),
            ("defeat", "damage"),
        ]:
            ed.boxes[field].current(1 + ed.names.index(action))
            ed.assign(field)
        wait(lambda: ed.stage.frames)
        ed.save()
        root.update()
        app.switch(1)
        app.voice.volume.set(0)
        root.update()
        ve = VoiceEditor(app.voice)
        ve.top.geometry("740x545+5000+5000")
        root.update()
        print("voice", ve.top.winfo_reqwidth(), ve.top.winfo_reqheight(), flush=True)
        draft = ve.draft
        event = ve.event
        files = [draft.file(v) for v in draft.variants(event)]
        draft.add(event, [files[0], files[1]])
        draft.add(event, [files[1]], 0)
        draft.remove(event, 1)
        ve.refresh()
        ve.weight.set(4)
        ve.gain.set(55)
        ve.total.set(72)
        ve.listen()
        assert ve.player.active
        ve.save()
        root.update()
        pack = app.studio.packs[name]
        clip = next(
            c for c in clips_for(pack, app.studio.targets[next(iter(bindings))]) if c.event == event
        )
        assert abs(clip.gain - 0.72 * 0.55) < 1e-6
        app.switch(0)
        app.close()
    path = app.studio.export_pack(name)
    clone = app.studio.import_pack(path)
    assert app.studio.packs[clone].state["animation"] == pack.state["animation"]
    assert app.studio.packs[clone].audio_manifest() == pack.audio_manifest()
    print("Zip roundtrip OK", flush=True)
    if "--deploy" in sys.argv:
        record = app.studio.deploy()
        print(record["deployment_warnings"], flush=True)
        for installed in record["packs"]:
            path = Path(installed["path"])
            mod = json.loads((path / "mod.json").read_text("utf8"))
            assert mod["animation"]["scene_actions"]["battle_intro"] == "greet"
            assert mod["animation"]["scene_actions"]["defeat"] == "damage"
            assert mod["animation"]["runtime_ready"]
            audio = json.loads((path / mod["audio_manifest"]).read_text("utf8"))
            assert audio["playback"]["gain"] == 0.72
            variants = next(r["variants"] for r in audio["routes"] if r["logical_slot"] == event)
            assert variants[0]["weight"] == 4 and variants[0]["gain"] == 0.55
            assert sha256_file(path / variants[0]["file"]) == variants[0]["sha256"]
        print("Read back", verify_files(app.studio), flush=True)
    print("OK", flush=True)


if __name__ == "__main__":
    with tempfile.TemporaryDirectory() as tmp:
        run(Path(os.environ["BAZAAR_V2_HOME"]) / "data-v2", Path(tmp))
