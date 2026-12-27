"""Read-only asset audit for the local test library."""

import wave
from threading import Event

from PIL import Image
from preview_media import MotionSource, clips_for, get_actions, get_visuals, sha256_file
from studio_v2 import Studio

studio = Studio()
source = MotionSource()
counts = dict(packs=0, images=0, clips=0, bindings=0, actions=0, frames=0)
heroes = {t["hero"]: t for t in studio.targets.values() if t["skin"].endswith("_01/A")}
for name, pack in studio.packs.items():
    print(name, flush=True)
    counts["packs"] += 1
    for _, _, path in get_visuals(pack):
        with Image.open(path) as image:
            image.verify()
        counts["images"] += 1
    for clip in clips_for(pack, pack.state["target"]):
        if not clip.number:
            assert clip.status == "沿用原声"
            continue
        assert clip.path and sha256_file(clip.path) == clip.digest, clip
        with wave.open(str(clip.path)) as audio:
            assert (
                len(audio.readframes(audio.getnframes()))
                == audio.getnframes() * audio.getnchannels() * audio.getsampwidth()
            )
        counts["clips"] += 1
    for target in heroes.values():
        rows = clips_for(pack, target)
        assert all(not row.status and row.route for row in rows if row.number), [
            (r.event, r.status, r.route) for r in rows if r.status or not r.route
        ]
        assert {r.event for r in rows if not r.number} == (
            {
                k
                for k in (
                    "Merchant.EnterShop",
                    "Merchant.Exit",
                    "Merchant.Idle",
                    "Merchant.BuyItem",
                    "Merchant.MultiClick",
                )
            }
            if target["hero"] == "Mak"
            else set()
        )
        counts["bindings"] += 1
    for label, _, action in get_actions(pack):
        if label.split()[0] not in ("主菜单", "对战入场", "副形态"):
            continue
        first = None
        moved = False
        for step, frame in source.frames(pack, action, Event()):
            if first is None:
                first = frame
            moved |= frame != first
            counts["frames"] += 1
        assert first and moved, (name, action)
        counts["actions"] += 1
print(counts, flush=True)
