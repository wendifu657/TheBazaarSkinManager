"""Interactive controls under Tk with silent PCM and the local snapshot."""

import time
import tkinter as tk
from types import SimpleNamespace

from manager_v2 import Window
from v2_paths import DATA

root = tk.Tk()
root.withdraw()
app = Window(root)


def fail(*args):
    raise args[1]


root.report_callback_exception = fail


def wait(check, deadline=8):
    until = time.monotonic() + deadline
    while time.monotonic() < until:
        root.update()
        if check():
            return
        time.sleep(0.02)
    raise AssertionError("Timed out waiting for UI state")


before = (DATA / "bindings.json").read_bytes()
root.update()
app.switch(1)
voice = app.voice
stage = app.stage
voice.volume.set(0)
root.update()
voice.query.set("入场")
root.update()
assert len(voice.table.get_children()) >= 2
voice.begin()
wait(lambda: voice.player.active and voice.player.position() > 0.06)
voice.play()
assert voice.player.paused
voice.release(SimpleNamespace(x=0))
assert voice.player.paused
voice.play()
assert not voice.player.paused
old = voice.current
voice.advance(1)
root.update()
assert voice.current != old and voice.player.active
voice.auto.set(True)
old = voice.current
voice.begin(voice.rows[old].duration - 0.12)
if str(old) != voice.table.get_children()[-1]:
    wait(lambda: voice.current != old and voice.current is not None)
voice.query.set("")
root.update()
assert not voice.player.active
voice.load(stage.pack, "Mak")
voice.query.set("商店")
root.update()
assert len(voice.table.get_children()) == 5
voice.play()
assert not voice.player.active
voice.query.set("")
root.update()
wait(lambda: stage.finished and len(stage.frames) > 1)
stage.pause()
stage.scrub(5)
assert stage.position == 5
stage.pause()
wait(lambda: stage.position > 5)
stage.pick_type(1)
assert stage.original and not stage.frames
stage.pick_type(0)
stage.choices.current(1)
stage.start()
wait(lambda: len(stage.frames) > 1)
voice.load(stage.pack, "Dooley")
voice.begin()
assert voice.player.active
app.library.selection_set("local.the-dragons.gold-silver")
root.update()
assert not voice.player.active and stage.original and not stage.frames
for name in list(app.studio.packs)[:5]:
    app.library.selection_set(name)
    root.update()
app.switch(0)
assert not app.previewing and not voice.player.active and not stage.frames
assert before == (DATA / "bindings.json").read_bytes()
app.close()
print(
    "Media UI OK: search, pause/resume, seek, next, auto, original voice, images, motion, cancellation, no binding changes"
)
