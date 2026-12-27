"""Read-only skin media and an isolated player for supplied Spine motions."""

from __future__ import annotations

import gc
import json
import os
import struct
import subprocess
import sys
import threading
import wave
from dataclasses import dataclass
from pathlib import Path
from tempfile import TemporaryDirectory

from bazaar_skin_manager import sha256_file
from mod_studio_core import _audio_template, _retarget_audio_manifest_payload
from PIL import Image
from spine_manager_core import import_spine_package
from v2_paths import GAME

ROOT = Path(getattr(sys, "_MEIPASS", Path(__file__).resolve().parents[1]))
PLAYER = ROOT / "dist/preview"
DOTNET = Path(os.environ.get("ProgramFiles", r"C:\Program Files")) / "dotnet/dotnet.exe"
SPINE = GAME / "TheBazaar_Data/Managed/spine-csharp.dll"

FRAME_SIZE = 1024

VISUALS = {
    "standing_overlay": "角色立绘",
    "portrait_gameplay": "对战头像",
    "portrait_small": "小头像",
    "hero_select": "选角卡图",
    "hero_icon_small": "英雄图标",
    "portrait_background": "头像背景",
}
EVENTS = {
    "Merchant.EnterShop": "商店 · 进入",
    "Merchant.Exit": "商店 · 离开",
    "Merchant.MultiClick": "商店 · 连续点击",
    "Merchant.Idle": "商店 · 待机",
    "Merchant.BuyItem": "商店 · 购买",
    "Menu.CharacterSelect": "选择角色",
    "Menu.EquipMusic": "装备音乐",
    "Hit_React.default": "受到伤害",
    "Idle.default": "待机",
    "Last_Life.default": "最后一命",
    "Level_Up.default": "角色升级",
    "MultiClick.default": "连续点击",
    "No_Buy_Gold.default": "金币不足",
    "No_Buy_Space.default": "空间不足",
    "PvE_VictoryDefeat.Defeat": "怪物战 · 失败",
    "PvE_VictoryDefeat.Victory": "怪物战 · 胜利",
    "PvP_Intro.Left": "对战入场 · 左侧",
    "PvP_Intro.Right": "对战入场 · 右侧",
    "PvP_VictoryDefeat.Defeat": "玩家战 · 失败",
    "PvP_VictoryDefeat.Victory": "玩家战 · 胜利",
    "Run_VictoryDefeat.Defeat": "结算 · 失败",
    "Run_VictoryDefeat.Perfect": "结算 · 完美胜利",
    "Run_VictoryDefeat.Victory": "结算 · 胜利",
    "Upgrade.default": "物品升级",
}


def inside(pack, relative):
    path = (pack.directory / relative).resolve()
    if not path.is_relative_to(pack.directory):
        raise ValueError("资源路径超出皮肤包")
    return path


@dataclass(frozen=True)
class Clip:
    event: str
    number: int
    path: Path | None
    duration: float
    gain: float
    status: str
    route: str
    digest: str

    @property
    def title(self):
        return EVENTS.get(self.event, self.event)


def clips_for(pack, target):
    """Show actual manifest variants including missing and unbound lines."""
    path = inside(pack, pack.state.get("audio_manifest") or "audio-manifest.json")
    manifest = json.loads(path.read_text("utf-8-sig")) if path.is_file() else {}
    mapped = manifest
    if (
        manifest.get("editable_v2")
        or pack.state.get("target", {}).get("hero") != target["hero"]
        or pack.state.get("target", {}).get("skin") != target["skin"]
    ):
        mapped = _retarget_audio_manifest_payload(manifest, target)
    routes = {r["logical_slot"]: r for r in mapped.get("routes", []) if r.get("variants")}
    required = {r["logical_slot"] for r in _audio_template(target)["routes"]}
    sources = {r["logical_slot"]: r for r in manifest.get("routes", [])}
    gain = float((mapped.get("playback") or {}).get("gain", 0.8))
    if not 0 < gain <= 1:
        gain = 0.8
    rows = []
    order = {event: i for i, event in enumerate(EVENTS)}
    for event in sorted(
        required | sources.keys(), key=lambda k: (k not in sources, order.get(k, 999), k)
    ):
        variants = sources.get(event, {}).get("variants", [])
        if not variants:
            rows.append(Clip(event, 0, None, 0, gain, "沿用原声", "", ""))
        for n, variant in enumerate(variants, 1):
            route = routes.get(event, {})
            status = "" if route and event in required else "未映射"
            if not manifest.get("enabled", True):
                status = "未启用"
            path = None
            duration = 0
            try:
                path = inside(pack, variant["file"])
                with wave.open(str(path), "rb") as src:
                    duration = src.getnframes() / src.getframerate()
                    if (
                        not 0 < duration <= 180
                        or src.getsampwidth() != 2
                        or src.getnchannels() not in (1, 2)
                    ):
                        raise ValueError
            except FileNotFoundError:
                status = "缺文件"
                path = None
            except (
                KeyError,
                TypeError,
                OSError,
                wave.Error,
                EOFError,
                ValueError,
                ZeroDivisionError,
            ):
                status = "格式异常"
                path = None
            rows.append(
                Clip(
                    event,
                    n,
                    path,
                    duration,
                    gain * float(variant.get("gain", 1)),
                    status,
                    route.get("event_path", ""),
                    variant.get("sha256", ""),
                )
            )
    return rows


def get_visuals(pack):
    result = []
    paths = pack.state.get("visual_slots") or {}
    for slot in dict.fromkeys([*VISUALS, *paths]):
        if paths.get(slot):
            result.append((VISUALS.get(slot, slot), "image", inside(pack, paths[slot])))
    return result


def get_actions(pack):
    animation = pack.state.get("animation") or {}
    if animation.get("mode") != "spine":
        return []
    folder = inside(pack, "animation")
    path = next(folder.rglob("*.json"), None)
    if not path:
        return []
    path = inside(pack, path)
    payload = json.loads(path.read_text("utf-8-sig"))
    actions = payload.get("animations") or {}
    config = animation.get("scene_actions") or {}
    pose = animation.get("placement") or {}
    chosen = {}

    def include(action, label):
        if action in actions:
            chosen.setdefault(action, label + "   ·   " + action)

    include(config.get("main_menu") or pose.get("animation", "idle"), "主菜单")
    include(config.get("battle_intro"), "对战入场")
    for field, title in [
        ("idle", "待机"),
        ("end_day", "过天"),
        ("end_game", "结算"),
        ("victory", "结算胜利"),
        ("defeat", "结算失败"),
    ]:
        include(config.get(field), title)
    for form in animation.get("profile_v2", {}).get("forms", [])[1:]:
        include(form.get("animation"), "副形态")
    labels = {
        "idle": "待机",
        "greet": "问候",
        "damage": "受击",
        "positive": "肯定",
        "negative": "否定",
        "win": "胜利",
        "lose": "失败",
        "extra": "特殊动作",
        "extra_2": "特殊动作 2",
    }
    for action in sorted(actions):
        include(action, labels.get(action, "动作"))
    return [(label, "motion", name) for name, label in chosen.items()]


# Both the audition and placement windows can have a cancelled worker in flight.
# Serialize their decoder lifetimes to avoid holding two 8K atlases at once.
_DECODE_LOCK = threading.Lock()


class MotionSource:
    """Keep only the selected normalized texture, serialize large atlas decodes."""

    def __init__(self):
        self.lock = _DECODE_LOCK
        self.cached = None

    def release(self):
        self.cached = None

    def _prepare(self, pack, cancel):
        root = inside(pack, "animation")
        if self.cached and self.cached[0] == root:
            return self.cached[1:]
        self.release()
        if not DOTNET.is_file() or not (PLAYER / "SkinPreview.dll").is_file():
            raise ValueError("缺少 .NET 动作播放器，请选择图片预览")
        if (
            not SPINE.is_file()
            or sha256_file(SPINE) != (PLAYER / "spine.sha256").read_text("ascii").strip()
        ):
            raise ValueError("测试副本缺少匹配的 Spine 组件")
        with TemporaryDirectory() as tmp:
            pkg = import_spine_package(root, Path(tmp) / "normalized")
            if cancel.is_set():
                return
            with Image.open(pkg.texture_path) as img:
                if max(img.size) > 4096:
                    img.thumbnail((4096, 4096), Image.Resampling.LANCZOS)
                rgba = img.convert("RGBA")
                data = (
                    pkg.json_path.read_bytes(),
                    pkg.atlas_path.read_bytes(),
                    rgba.width,
                    rgba.height,
                    rgba.tobytes(),
                    pkg.atlas_scale,
                )
            if cancel.is_set():
                return
            self.cached = (root, *data)
            return data

    def frames(self, pack, action, cancel, placement=None, *, rgba=False, portrait=None):
        with self.lock:
            if cancel.is_set():
                return
            if not self.cached:
                gc.collect()
            ready = self._prepare(pack, cancel)
            if not ready:
                return
            skeleton, atlas, width, height, texture, atlas_scale = ready
            if placement:
                payload = json.loads(skeleton.decode("utf-8-sig"))
                root = payload["bones"][0]
                for axis in ("x", "y"):
                    root[axis] = float(root.get(axis, 0)) + placement["root_" + axis + "_offset"]
                skeleton = json.dumps(payload).encode("utf8")
                units = 0.01 * atlas_scale / float(payload["skeleton"]["height"])
            with TemporaryDirectory() as tmp:
                rig = Path(tmp) / "skeleton.json"
                layout = Path(tmp) / "skin.atlas"
                rig.write_bytes(skeleton)
                layout.write_bytes(atlas)
                cmd = [
                    str(DOTNET),
                    str(PLAYER / "SkinPreview.dll"),
                    str(SPINE),
                    str(rig),
                    str(layout),
                    action,
                    str(width),
                    str(height),
                ]
                if portrait is not None:
                    args = [str(float(portrait[k])) for k in ("cx", "cy", "span")]
                    result = subprocess.run(
                        [*cmd, "--board", *args],
                        input=texture,
                        capture_output=True,
                        timeout=35,
                        check=False,
                        creationflags=subprocess.CREATE_NO_WINDOW,
                    )
                    if result.returncode or len(result.stdout) != 1024 * 1024 * 4:
                        detail = result.stderr.decode("utf8", "replace")[:200]
                        raise ValueError("动态头像取景无效，请检查画面里是否有角色。" + detail)
                    yield Image.frombytes("RGBA", (1024, 1024), result.stdout)
                    return
                if rgba:
                    cmd.append("--rgba")
                with subprocess.Popen(
                    cmd,
                    stdin=subprocess.PIPE,
                    stdout=subprocess.PIPE,
                    stderr=subprocess.PIPE,
                    creationflags=subprocess.CREATE_NO_WINDOW,
                ) as proc:
                    timer = threading.Timer(90, proc.kill)
                    timer.daemon = True
                    timer.start()
                    try:
                        proc.stdin.write(texture)
                        proc.stdin.close()
                        header = proc.stdout.read(24)
                        if len(header) != 24:
                            raise ValueError(
                                "动作读取失败 " + proc.stderr.read(240).decode("utf8", "replace")
                            )
                        size, count, seconds, zoom, cx, cy = struct.unpack("<iiffff", header)
                        if size != FRAME_SIZE or not 0 < count <= 160 or not 0 < seconds <= 2:
                            raise ValueError("动作帧数据无效")
                        for _ in range(count):
                            if cancel.is_set():
                                return
                            expected = size * size * (4 if rgba else 3)
                            frame = proc.stdout.read(expected)
                            if len(frame) != expected:
                                raise ValueError("动作预览中断")
                            if rgba:
                                yield seconds, frame, (zoom, cx, cy)
                            elif placement:
                                yield seconds, frame, (zoom, cx, cy, units)
                            else:
                                yield seconds, frame
                    finally:
                        timer.cancel()
                        if proc.poll() is None:
                            proc.kill()
