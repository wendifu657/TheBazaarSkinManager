"""Verify cache hits and a single audio-only edit without touching source packs."""

import json
import shutil
from pathlib import Path
from tempfile import TemporaryDirectory

from studio_v2 import Studio, StudioWorkspace


def run():
    app = Studio()
    app.migrate()
    app.deploy()
    repeat = app.deploy()
    assert repeat["compiled"] == 0 and repeat["deployment_changes"]["rebuilt_bundles"] == 0
    name = next(iter(app.bindings.values()))
    count = list(app.bindings.values()).count(name)
    original = app.packs[name]
    try:
        with TemporaryDirectory() as directory:
            copy = shutil.copytree(original.directory, Path(directory) / "test")
            pack = StudioWorkspace.load(copy)
            audio = pack.audio_manifest()
            audio["playback"]["gain"] = 0.55 if audio["playback"]["gain"] != 0.55 else 0.6
            pack.audio_manifest_path().write_text(json.dumps(audio), "utf8")
            app.packs[name] = pack
            report = app.deploy()
            changes = report["deployment_changes"]
            print(
                "compiled",
                report["compiled"],
                "reused",
                report["cache_hits"],
                "bundles",
                changes["rebuilt_bundles"],
                flush=True,
            )
            assert report["compiled"] == len(changes["updated"]) == count
            assert not changes["rebuilt_bundles"]
            assert report["cache_hits"] == len(app.bindings) - count
    finally:
        app.packs[name] = original
        app.deploy()


if __name__ == "__main__":
    run()
