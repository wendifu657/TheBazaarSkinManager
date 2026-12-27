"""Create isolated authoring workspaces and publish only checked packs."""

import json
import math
import re
import shutil
import struct
import subprocess
import threading
from dataclasses import dataclass
from pathlib import Path
from tempfile import TemporaryDirectory
from uuid import uuid4

from mod_studio_core import StudioWorkspace, _safe_extract
from pack_checks import check_audio, image_size, portrait_assets, skeleton_check
from PIL import Image, ImageChops, ImageDraw, ImageOps
from preview_media import DOTNET, PLAYER, SPINE, MotionSource, inside, sha256_file
from spine_manager_core import (
    _atlas_pages,
    _resolve_atlas_texture,
    import_spine_package,
)
from v2_paths import DATA, LIBRARY

REFERENCE = "Vanessa|Skin_VAN_01/A"
SLOTS = {
    "portrait_gameplay": ("对战头像", (1024, 1024)),
    "portrait_background": ("头像背景", (1024, 1024)),
    "portrait_small": ("小头像", (512, 512)),
    "hero_select": ("英雄选择", (512, 512)),
    "hero_icon_small": ("英雄图标", (256, 256)),
    "standing_overlay": ("静态立绘", (1086, 1448)),
}
BOARD = "portrait_gameplay"
BADGES = ("hero_select", "hero_icon_small")


def board_mask(size):
    # Outline measured on the native board, projected into its 1024px texture.
    points = [
        (83, 94),
        (89, 85),
        (110, 73),
        (136, 64),
        (162, 57),
        (195, 48),
        (220, 45),
        (240, 44),
        (269, 46),
        (305, 51),
        (339, 61),
        (371, 71),
        (393, 85),
        (397, 94),
        (397, 309),
        (392, 315),
        (88, 315),
        (83, 309),
    ]
    mask = Image.new("L", (size * 2, size * 2))
    unit = size * 2 / (1024 * 0.36593)
    ImageDraw.Draw(mask).polygon(
        [((x - 53.1) * unit, (y + 9.28) * unit) for x, y in points], fill=255
    )
    return mask.resize((size, size), Image.Resampling.LANCZOS)


def open_art(path):
    with Image.open(path) as im:
        if im.width * im.height > 40_000_000:
            raise ValueError("请先将图片缩小到 4000 万像素以内。")
        return ImageOps.exif_transpose(im).convert("RGBA")


@dataclass
class Crop:
    art: Image.Image
    zoom: float = 1.0
    x: float = 0.0
    y: float = 0.0

    def reset(self, slot, fit):
        w, h = SLOTS[slot][1]
        ratio = self.art.width * h / (self.art.height * w)
        self.zoom = min(ratio, 1 / ratio) if fit else 1.0
        self.x = self.y = 0.0

    def render(self, slot, size=None):
        w, h = size or SLOTS[slot][1]
        scale = max(w / self.art.width, h / self.art.height) * self.zoom
        ox = self.art.width / 2 - w * (0.5 + self.x) / scale
        oy = self.art.height / 2 - h * (0.5 + self.y) / scale
        out = self.art.transform(
            (w, h),
            Image.Transform.AFFINE,
            (1 / scale, 0, ox, 0, 1 / scale, oy),
            Image.Resampling.BICUBIC,
        )
        if slot == BOARD:
            out.putalpha(ImageChops.multiply(out.getchannel("A"), board_mask(w)))
        if slot in BADGES:
            badge = Image.new("RGBA", (w * 2, h * 2))
            draw = ImageDraw.Draw(badge)
            mask = Image.new("L", badge.size)
            for inset, color in (
                (23, "#282432"),
                (28, "#dba762"),
                (33, "#ffe0a0"),
                (39, "#292635"),
                (42, "white"),
            ):
                margin = round(inset * w / 256)
                box = (margin, margin, 2 * w - 1 - margin, 2 * h - 1 - margin)
                if inset == 42:
                    ImageDraw.Draw(mask).ellipse(box, fill=255)
                else:
                    draw.ellipse(box, fill=color)
            badge = badge.resize((w, h), Image.Resampling.LANCZOS)
            out.putalpha(
                ImageChops.multiply(
                    out.getchannel("A"), mask.resize((w, h), Image.Resampling.LANCZOS)
                )
            )
            if not out.getbbox():
                return out
            badge.alpha_composite(out)
            return badge
        return out


def measure(json_path, atlas_path, action):
    if not DOTNET.is_file() or not (PLAYER / "SkinPreview.dll").is_file():
        raise ValueError("自动取景需要本地预览组件及 .NET 6。")
    if (
        not SPINE.is_file()
        or sha256_file(SPINE) != (PLAYER / "spine.sha256").read_text("ascii").strip()
    ):
        raise ValueError("测试副本缺少匹配的 Spine 组件。")
    result = subprocess.run(
        [
            str(DOTNET),
            str(PLAYER / "SkinPreview.dll"),
            str(SPINE),
            str(json_path),
            str(atlas_path),
            action,
            "1",
            "1",
            "--bounds",
        ],
        check=False,
        capture_output=True,
        timeout=30,
        creationflags=subprocess.CREATE_NO_WINDOW,
    )
    if result.returncode or len(result.stdout) != 16:
        raise ValueError("待机动作无法取景。" + result.stderr.decode("utf8", "replace")[:280])
    l, b, r, t = struct.unpack("<4f", result.stdout)
    if not all(map(math.isfinite, (l, b, r, t))) or r <= l or t <= b:
        raise ValueError("待机动作没有可见范围。")
    return l, b, r, t


def stage_spine(source, tmp):
    raw = tmp / "raw"
    raw.mkdir()
    if source.suffix.lower() == ".zip":
        _safe_extract(source, raw)
    else:
        atlas = source.with_suffix(".atlas")
        if not atlas.exists():
            choices = list(source.parent.glob("*.atlas"))
            if not choices:
                raise ValueError("缺少 .atlas，请把图集和对应的 PNG 放在骨骼文件旁。")
            if len(choices) != 1:
                raise ValueError(
                    "找到多个图集。请将匹配的 .atlas 改为与骨骼同名，或单独放入一个目录。"
                )
            atlas = choices[0]
        shutil.copyfile(source, raw / source.name)
        shutil.copyfile(atlas, raw / atlas.name)
        for page in _atlas_pages(atlas.read_text("utf-8-sig")):
            texture = _resolve_atlas_texture(atlas, page.name)
            dest = (raw / page.name).resolve()
            if raw.resolve() not in dest.parents or dest.suffix.lower() != ".png" or dest.exists():
                raise ValueError("图集纹理文件名无效或重复。")
            dest.parent.mkdir(parents=True, exist_ok=True)
            shutil.copyfile(texture, dest)
    pkg = import_spine_package(raw, tmp / "normalized")
    if max(pkg.width, pkg.height) > 8192:
        raise ValueError("合并后的图集不能超过 8192 像素。")
    out = tmp / "animation"
    out.mkdir()
    # The game's reader requires the optional export hash key.
    payload = json.loads(pkg.json_path.read_text("utf-8-sig"))
    payload["skeleton"].setdefault("hash", "")
    (out / "model.json").write_text(json.dumps(payload, ensure_ascii=False), encoding="utf8")
    atlas = pkg.atlas_path.read_text("utf-8-sig").strip().splitlines()
    atlas[0] = "model.png"
    (out / "model.atlas").write_text("\n".join(atlas) + "\n", encoding="utf8")
    shutil.copyfile(pkg.texture_path, out / "model.png")
    return pkg.animations


def fit_model(studio, work, idle):
    target = work.state["target"]
    slots = studio.scale.slots(target)
    base = slots[0]
    anim = work.state["animation"] = {
        "mode": "spine",
        "runtime_ready": False,
        "files": ["animation/model." + ext for ext in ("json", "atlas", "png")],
        "scene_actions": {
            "idle": idle,
            "main_menu": idle,
            "target_skeletons": [s.prefix + "_SkeletonData" for s in slots],
        },
    }
    box, atlas_scale, summary = skeleton_check(work)
    root = work.directory / "animation"
    left, bottom, right, top = measure(root / "model.json", root / "model.atlas", idle)
    sx, sy = map(abs, base.scenes["MainMenu"].scale)
    desired = min(7.1 / ((top - bottom) * sy), 10 / ((right - left) * sx))
    native = 0.01 * base.height * atlas_scale / float(box["height"])
    anim["placement"] = {
        "animation": idle,
        "root_x_offset": -(left + right) / 2,
        "root_y_offset": -bottom,
        "scale_multiplier": desired / native,
    }
    anim["profile_v2"] = studio.scale.profile(anim, target)
    studio.scale.plan(anim, target, target)
    return summary


class Project:
    def __init__(self, studio, source=None):
        self.studio = studio
        self.tmp = TemporaryDirectory(prefix="skin-draft-", dir=DATA)
        self.root = Path(self.tmp.name)
        uid = "local.skin." + uuid4().hex[:12]
        self.source = source
        if source:
            from compiled_packs import tree_id

            self.original = tree_id(source.directory)
            pack = StudioWorkspace.load(shutil.copytree(source.directory, self.root / uid))
            pack.state["pack"].update(id=uid, name=pack.state["pack"]["name"] + " · 副本")
            pack.state.pop("source_pack", None)
            pack.save()
        else:
            target = studio.targets[REFERENCE]
            pack = StudioWorkspace.create(
                uid,
                root=self.root,
                name="未命名皮肤",
                version="1.0.0",
                hero=target["hero"],
                skin=target["skin"],
                skin_name_contains=target["skin_name_contains"],
            )
        self.pack = pack
        self.crops = {}
        self.sources = {}
        for slot, meta in pack.state.get("crops_v2", {}).items():
            path = inside(pack, meta["file"])
            if path.is_file() and slot in SLOTS:
                if path not in self.sources:
                    self.sources[path] = open_art(path)
                self.crops[slot] = Crop(self.sources[path], meta["zoom"], meta["x"], meta["y"])

    def close(self):
        self.tmp.cleanup()

    def prepare_model(self, source):
        tmp = self.root / uuid4().hex
        tmp.mkdir()
        names = stage_spine(source, tmp)
        work = StudioWorkspace(
            tmp, {"target": self.pack.state["target"], "animation": {"mode": "spine"}}
        )
        return work, names

    def accept_model(self, work, idle):
        if not idle:
            raise ValueError("请先手动选择一个待机动作。")
        tmp = work.directory
        summary = fit_model(self.studio, work, idle)
        current = self.pack.directory / "animation"
        old = tmp / "old"
        if current.exists():
            current.rename(old)
        previous = self.pack.state["animation"]
        try:
            (tmp / "animation").rename(current)
            self.pack.state["animation"] = work.state["animation"]
            self.pack.save()
        except Exception:
            self.pack.state["animation"] = previous
            if current.exists():
                current.rename(tmp / "animation")
            if old.exists():
                old.rename(current)
            raise
        self.pack = StudioWorkspace.load(self.pack.directory)
        return summary

    def has(self, slot):
        return (
            self.crops[slot] is not None
            if slot in self.crops
            else bool(self.pack.state["visual_slots"].get(slot))
        )

    def configure_portrait(self, camera):
        anim = self.pack.state["animation"]
        if camera is not None:
            anim["portrait_spine"] = {**camera, **portrait_assets(self.pack)}
        else:
            anim.pop("portrait_spine", None)
        self.remove_sheet(anim)
        self.pack.save()

    @staticmethod
    def remove_sheet(anim):
        sheet = (anim.pop("portrait_idle", None) or {}).get("sheet")
        if sheet:
            anim["files"] = [f for f in anim["files"] if f != sheet]

    def apply_art(self, work):
        state = work.state
        records = state["crops_v2"] = {}
        saved = {}
        for slot, crop in self.crops.items():
            if slot == BOARD:
                self.remove_sheet(state["animation"])
            if crop is None:
                state["visual_slots"].pop(slot, None)
                continue
            image = crop.render(slot)
            if not image.getbbox():
                raise ValueError(SLOTS[slot][0] + " 没有可见内容，请重新取景。")
            work.import_pil_image(slot, image)
            if id(crop.art) not in saved:
                path = work.directory / "crop-originals" / (uuid4().hex + ".png")
                path.parent.mkdir(exist_ok=True)
                crop.art.save(path, compress_level=2)
                saved[id(crop.art)] = path.relative_to(work.directory).as_posix()
            records[slot] = {
                "file": saved[id(crop.art)],
                "zoom": crop.zoom,
                "x": crop.x,
                "y": crop.y,
            }
        for path in (work.directory / "crop-originals").glob("*.png"):
            if path.relative_to(work.directory).as_posix() not in saved.values():
                path.unlink()

    def _replace(self, work):
        from compiled_packs import tree_id
        from incremental_deploy import operation_lock

        dest = self.source.directory
        uid = dest.name
        with operation_lock():
            if dest != LIBRARY / uid or self.studio._current_pack(uid) is not self.source:
                raise ValueError("皮肤已发生变化，请重新打开编辑器。")
            if tree_id(dest) != self.original:
                raise ValueError("素材已在其他窗口修改，请重新打开后再保存。")
            for slot, bound in self.studio.bindings.items():
                if bound == uid and work.state["animation"]["mode"] == "spine":
                    self.studio.scale.plan(
                        work.state["animation"], work.state["target"], self.studio.targets[slot]
                    )
            previous = LIBRARY.parent / ("previous-" + uuid4().hex)
            dest.rename(previous)
            try:
                work.directory.rename(dest)
            except BaseException:
                previous.rename(dest)
                raise
            work.directory = dest
            shutil.rmtree(previous, ignore_errors=True)
        return work, None

    def publish(self, name, export, *, overwrite=False, motion_only=False):
        if overwrite and (self.source is None or export):
            raise ValueError("请选择原皮肤进行覆盖保存。")
        if not name.strip():
            raise ValueError("请填写皮肤名称。")
        with TemporaryDirectory(dir=self.root) as td:
            tmp = Path(td)
            work = StudioWorkspace.load(shutil.copytree(self.pack.directory, tmp / "ready"))
            state = work.state
            state["pack"]["name"] = name.strip()
            if overwrite:
                state["pack"]["id"] = self.source.state["pack"]["id"]
                if "source_pack" in self.source.state:
                    state["source_pack"] = self.source.state["source_pack"]
            if not motion_only:
                self.apply_art(work)
            live = state["animation"].get("portrait_spine")
            previous = self.source.state["animation"].get("portrait_spine") if self.source else None
            if live:
                if not motion_only and BOARD in self.crops:
                    live.pop("auto_still", None)
                changed = any(
                    live.get(k) != (previous or {}).get(k) for k in ("cx", "cy", "span", "action")
                )
                if not work.visual_path(BOARD) or (
                    live.get("auto_still") and (not motion_only or changed)
                ):
                    (poster,) = MotionSource().frames(
                        work, live["action"], threading.Event(), portrait=live
                    )
                    work.import_pil_image(BOARD, poster)
                    live["auto_still"] = True
            for rel in state["visual_slots"].values():
                image_size(inside(work, rel))
            target = state["target"]
            anim = state["animation"]
            if anim["mode"] == "spine":
                skeleton_check(work)
                self.studio.scale.plan(anim, target, target)
            if work.audio_manifest():
                status, title, detail = check_audio(work, target)
                if status == "错误":
                    raise ValueError(title + "\n" + detail)
            errors = work.validation_errors()
            if errors:
                raise ValueError("\n".join(errors))
            if (
                not state["visual_slots"]
                and anim["mode"] == "none"
                and not any(
                    r.get("variants") for r in (work.audio_manifest() or {}).get("routes", [])
                )
            ):
                raise ValueError("请至少添加一张图片、一个模型或一条语音。")
            if overwrite:
                return self._replace(work)
            dest = LIBRARY / state["pack"]["id"]
            archive = None
            if export:
                zipfile = work.export_zip(tmp / "pack.zip")
                label = re.sub(r"[^\w. -]", "_", name.strip())[:48].strip(" .") or "skin"
                archive = DATA / "exports" / (label + "-" + dest.name[-8:] + ".zip")
                archive.parent.mkdir(exist_ok=True)
                zipfile.rename(archive)
            try:
                work.directory.rename(dest)
            except Exception:
                if archive:
                    archive.unlink()
                raise
            return StudioWorkspace.load(dest), archive
