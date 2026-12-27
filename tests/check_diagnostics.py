"""Offline regressions for damaged assets, log isolation and the large-atlas path."""

import shutil
import tempfile
from pathlib import Path

import live_deploy as live
from pack_checks import check_audio, skeleton_check
from PIL import Image, ImageChops
from runtime_checks import parse_session
from spine_manager_core import _premultiply
from studio_v2 import Studio, StudioWorkspace


def main():
    image = Image.frombytes(
        "RGBA",
        (133, 263),
        bytes(range(256)) * (133 * 263 * 4 // 256) + bytes(range((133 * 263 * 4) % 256)),
    )
    r, g, b, a = image.split()
    expect = Image.merge(
        "RGBA", (ImageChops.multiply(r, a), ImageChops.multiply(g, a), ImageChops.multiply(b, a), a)
    )
    assert _premultiply(image).tobytes() == expect.tobytes()
    sample = {"count": 1, "release": "a" * 32}
    mods = live.LIVE / "releases" / sample["release"] / "mods"
    session = "[Info   : BepInEx] Loading [The Bazaar Skin Manager Runtime 2.0.4]\n"
    session += "\n".join(
        "[Info   :The Bazaar Skin Manager Runtime] " + msg
        for msg in (
            f"Scanning external skin packs at: {mods}",
            "Loaded 1 enabled skin pack(s); compatibility verified.",
            "Scene check test MainMenu waiting idle",
            "Scene check test MainMenu ok idle",
            "Scene check test PvpScreen missing extra",
            "Pack ready test routes=4",
            "Confirmed first external voice playback for menu_voice/Menu.CharacterSelect from pack (Skin_TEST).",
        )
    )
    session += "\n[Info   :The Bazaar Skin Manager Runtime] Voice decision unmapped OnLevelUp test"
    menu_only = parse_session(session, sample)
    assert any(a == "正常" and b == "选角语音" for a, b, *_ in menu_only)
    assert not any(a == "正常" and b == "局内英雄" for a, b, *_ in menu_only)
    assert any(a == "注意" and b == "语音判定" for a, b, *_ in menu_only)
    session += "\n[Info   :The Bazaar Skin Manager Runtime] Confirmed first external voice playback for hero_voice/Level_Up.default from test (Skin_TEST)."
    assert any(a == "正常" and b == "局内英雄" for a, b, *_ in parse_session(session, sample))
    rows = parse_session(session, sample)
    assert any(a == "正常" and b == "主菜单" for a, b, *_ in rows)
    assert not any(a == "注意" and b == "主菜单" for a, b, *_ in rows)
    assert any(a == "错误" and b == "对战入场" for a, b, *_ in rows)
    assert not any(a == "正常" for a, *_ in parse_session(session, dict(sample, release="b" * 32)))
    assert not any(
        a == "正常"
        for a, *_ in parse_session(session + "\n[Message:   BepInEx] BepInEx 5.4", sample)
    )
    s = Studio()
    with tempfile.TemporaryDirectory() as tmp:
        w = StudioWorkspace.load(
            shutil.copytree(s.packs["local.dooley.ralmia"].directory, Path(tmp) / "test")
        )
        anim = w.state["animation"]
        skeleton_check(w)
        old = anim["scene_actions"]["battle_intro"]
        anim["scene_actions"]["battle_intro"] = "__not_present__"
        try:
            skeleton_check(w)
        except ValueError as exc:
            assert "__not_present__" in str(exc)
        else:
            raise AssertionError("missing action")
        anim["scene_actions"]["battle_intro"] = old
        atlas = next((w.directory / "animation").glob("*.atlas"))
        text = atlas.read_text("utf8")
        atlas.write_text(text.replace("EX_head_ring", "badregion"), "utf8")
        try:
            skeleton_check(w)
        except ValueError as exc:
            assert "附件区域" in str(exc)
        else:
            raise AssertionError("missing region")
        wav = w.directory / w.audio_manifest()["routes"][0]["variants"][0]["file"]
        assert wav.resolve().is_relative_to(Path(tmp))
        wav.unlink()
        assert check_audio(w, w.state["target"])[0] == "错误"
    print("missing action, attachment, audio, session isolation and RGBA checks passed")


if __name__ == "__main__":
    main()
