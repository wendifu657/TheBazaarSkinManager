"""The resource compiler always targets the sandbox. Only live_deploy publishes to Steam."""

import json
import os
import sys
from pathlib import Path

HOME = (
    Path(sys.executable).parent
    if getattr(sys, "frozen", False)
    else Path(os.environ.get("BAZAAR_V2_HOME", Path(__file__).resolve().parents[1]))
).resolve()
DATA = HOME / "data-v2"
LIBRARY = DATA / "manager" / "workspaces"
STEAM = DATA / "sandbox" / "steamapps"
GAME = STEAM / "common" / "The Bazaar"
MARKER = DATA / "sandbox" / "snapshot.json"


def require_sandbox(path):
    if (
        path is None
        or Path(path).resolve() != GAME
        or GAME.resolve() != GAME
        or not MARKER.is_file()
        or json.loads(MARKER.read_text("utf8")).get("format") != 2
    ):
        raise RuntimeError("资源生成阶段只能写入独立测试副本。")
    return GAME
