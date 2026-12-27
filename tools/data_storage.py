"""Storage for the isolated 2.0 workspace."""

import re


def legacy_directory():
    from v2_paths import DATA

    return DATA


def location_file():
    return legacy_directory() / "data-location.json"


def data_directory():
    return legacy_directory()


def configure_runtime(game, mods):
    from bazaar_skin_manager import RUNTIME_CONFIG_FILENAME, atomic_write_text
    from v2_paths import require_sandbox

    require_sandbox(game.game_dir)
    config = game.game_dir / "BepInEx" / "config" / RUNTIME_CONFIG_FILENAME
    root = str(mods.resolve())
    if config.is_file():
        text = config.read_text(encoding="utf-8-sig")
        pattern = re.compile(r"(?m)^ModsRoot[ \t]*=.*$")
        if pattern.search(text):
            text = pattern.sub(lambda _match: f"ModsRoot = {root}", text, count=1)
        else:
            separator = "" if text.endswith(("\n", "\r")) else "\n"
            text += f"{separator}\n[General]\nModsRoot = {root}\n"
    else:
        text = f"[General]\n\nEnabled = true\nModsRoot = {root}\nUiRescanSeconds = 2\n"
    atomic_write_text(config, text)
    return config
