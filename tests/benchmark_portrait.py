"""Offline CPU timing for animation and mesh clipping. No Unity/GPU timings."""

import shutil
import subprocess
import tempfile
import threading
from pathlib import Path

from pack_checks import portrait_assets
from PIL import Image
from portrait_ui import fit_camera
from preview_media import FRAME_SIZE, SPINE, MotionSource
from studio_v2 import Studio

ROOT = Path(__file__).resolve().parents[1]


def main():
    with tempfile.TemporaryDirectory() as tmp:
        temp = Path(tmp)
        for src, dst in [
            ("build-preview.ps1", "build-preview.ps1"),
            ("tests/benchmark_portrait.cs", "src/Preview/Player.cs"),
            (
                "src/BazaarSkinManager.Runtime/PortraitGeometry.cs",
                "src/BazaarSkinManager.Runtime/PortraitGeometry.cs",
            ),
        ]:
            out = temp / dst
            out.parent.mkdir(parents=True, exist_ok=True)
            shutil.copyfile(ROOT / src, out)
        subprocess.run(
            [
                "pwsh",
                "-NoProfile",
                "-File",
                temp / "build-preview.ps1",
                "-GameRoot",
                SPINE.parents[2],
            ],
            check=True,
        )
        for name, pack in Studio().packs.items():
            anim = pack.state["animation"]
            if anim["mode"] != "spine":
                continue
            assets = portrait_assets(pack)
            cam = anim.get("portrait_spine")
            action = cam["action"] if cam else anim["placement"]["animation"]
            if not cam:
                frames = MotionSource().frames(pack, action, threading.Event(), rgba=True)
                _, raw, g = next(frames)
                frames.close()
                cam = fit_camera(Image.frombytes("RGBA", (FRAME_SIZE, FRAME_SIZE), raw), g)
            result = subprocess.run(
                [
                    "dotnet",
                    temp / "dist/preview/SkinPreview.dll",
                    SPINE,
                    pack.directory / assets["json"],
                    pack.directory / assets["atlas"],
                    action,
                    *[str(cam[k]) for k in ("cx", "cy", "span")],
                ],
                timeout=45,
                capture_output=True,
                check=True,
            )
            print(name, result.stdout.decode().strip(), flush=True)


if __name__ == "__main__":
    main()
