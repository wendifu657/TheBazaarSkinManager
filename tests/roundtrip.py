"""Exercise the editor's ZIP and calibration flow in temporary storage."""

from math import isclose
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import patch

from studio_v2 import Studio

s = Studio()
s.migrate()
with TemporaryDirectory() as tmp:
    root = Path(tmp)
    with patch("studio_v2.DATA", root), patch("studio_v2.LIBRARY", root / "packs"):
        name = next(k for k, p in s.packs.items() if p.state["animation"]["mode"] == "spine")
        slot = "Dooley|Skin_DOO_01/A"
        ref = "Vanessa|Skin_VAN_01/A"
        initial = s.preview(name, slot)
        copied = s.import_pack(s.export_pack(name))
        assert initial == s.preview(copied, slot)
        s.bind(copied, [slot, ref])
        s.calibrate(copied, ref, 110)
        changed = s.preview(copied, slot)
        for prefix, pose in changed.items():
            assert isclose(pose["scale_multiplier"], initial[prefix]["scale_multiplier"] * 1.1)
            assert (
                tuple(pose["scene_anchors"]["PvpScreen"])
                == s.scale.slots(s.targets[ref])[0].scenes["PvpScreen"].anchor
            )
        assert initial == s.preview(name, slot)
        assert changed == s.preview(s.import_pack(s.export_pack(copied)), slot)
        s.bind(None, [slot, ref])
        assert slot not in s.bindings
        print("ZIP round trip, multi-bind, resize, independent anchor and detach OK")
