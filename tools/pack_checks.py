"""Read-only checks for authoring workspaces and their actual target slots."""

import json
import math
import re
import wave
from collections import defaultdict

from bazaar_skin_manager import sha256_file
from PIL import Image
from preview_media import clips_for, get_visuals, inside
from scene_editor import FIELDS, HEIGHTS, SCENE_LABELS
from skin_projection import SCENES
from spine_manager_core import _atlas_pages, _resolve_atlas_texture, atlas_scale

PORTRAIT_EVENTS = {
    "click": "点击头像",
    "last_life": "最后一命",
    "victory": "战斗胜利",
    "defeat": "战斗失败",
}


def image_size(path):
    with Image.open(path) as im:
        size = im.size
        im.verify()
    return size


def portrait_assets(pack):
    files = pack.state["animation"]["files"]
    root = inside(pack, "animation")
    paths = [inside(pack, f) for f in files]
    rigs = [p for p in paths if p.suffix.lower() == ".json"]
    atlases = [p for p in paths if p.suffix.lower() == ".atlas"]
    if len(rigs) != 1 or len(atlases) != 1:
        raise ValueError("动态头像需要一套完整的 Spine 模型。")
    pages = _atlas_pages(atlases[0].read_text("utf-8-sig"))
    if len(pages) != 1:
        raise ValueError("请先在制作窗口重新导入模型以合并图集。")
    texture = _resolve_atlas_texture(atlases[0], pages[0].name)
    assets = {"json": rigs[0], "atlas": atlases[0], "texture": texture}
    for p in assets.values():
        if not p.is_relative_to(root) or p not in paths or p.stat().st_size > 128 * 1024 * 1024:
            raise ValueError("动态头像资源不在模型文件列表里或超过 128 MB。")
    return {k: p.relative_to(pack.directory).as_posix() for k, p in assets.items()}


def skeleton_check(pack):
    a = pack.state["animation"]
    paths = [inside(pack, p) for p in a["files"]]
    for path in paths:
        if not path.is_file():
            raise ValueError(f"缺少文件 {path.name}")
    rig = [p for p in paths if p.suffix.lower() == ".json"]
    atlases = [p for p in paths if p.suffix.lower() == ".atlas"]
    if len(rig) != 1 or len(atlases) != 1:
        raise ValueError("需要一份骨骼 JSON 和一份 Atlas 图集。")
    data = json.loads(rig[0].read_text("utf-8-sig"))
    box = data["skeleton"]
    if not all(math.isfinite(float(box[k])) and float(box[k]) > 0 for k in ("height", "width")):
        raise ValueError("骨骼尺寸无效。")
    bones = {b["name"] for b in data["bones"]}
    if not bones or len(bones) != len(data["bones"]):
        raise ValueError("骨骼为空或名称重复。")
    slots = {s["name"] for s in data["slots"]}
    for b in data["bones"]:
        if b.get("parent") and b["parent"] not in bones:
            raise ValueError("父骨骼不存在 " + b["parent"])
    for s in data["slots"]:
        if s["bone"] not in bones:
            raise ValueError("插槽引用了不存在的骨骼 " + s["bone"])
    text = atlases[0].read_text("utf-8-sig")
    regions = set()
    for page in _atlas_pages(text):
        tex = inside(pack, _resolve_atlas_texture(atlases[0], page.name))
        w, h = image_size(tex)
        for line in page.lines[1 : page.metadata_end]:
            if m := re.fullmatch(r"\s*size:\s*(\d+)\s*,\s*(\d+)\s*", line):
                if (w, h) != (int(m[1]), int(m[2])):
                    raise ValueError(f"{page.name} 纹理与 Atlas 尺寸不一致")
        regions.update(
            s.strip() for s in page.lines[page.metadata_end :] if s.strip() and ":" not in s
        )
    skins = data.get("skins", [])
    maps = skins.values() if isinstance(skins, dict) else [s.get("attachments", {}) for s in skins]
    rendered = 0
    missing = set()
    for mapping in maps:
        for slot, attachments in mapping.items():
            if slot not in slots:
                raise ValueError("附件引用了不存在的插槽 " + slot)
            for name, entry in attachments.items():
                if entry.get("type", "region") not in (
                    "mesh",
                    "linkedmesh",
                    "region",
                    "skinnedmesh",
                    "weightedmesh",
                ):
                    continue
                path = entry.get("path") or entry.get("name") or name
                sequence = entry.get("sequence")
                if sequence:
                    start = sequence.get("start", 1)
                    images = [
                        path + str(n).zfill(sequence.get("digits", 0))
                        for n in range(start, start + sequence["count"])
                    ]
                else:
                    images = [path]
                missing.update(set(images) - regions)
                if images and images[0] in regions:
                    rendered += 1
    if not rendered:
        raise ValueError("没有可渲染的附件。请检查骨骼、皮肤层和 Atlas 区域名称。")
    if missing:
        raise ValueError(f"图集缺少 {len(missing)} 个附件区域 · " + ", ".join(sorted(missing)[:12]))
    actions = set(data["animations"])
    configured = a.get("scene_actions") or {}
    expected = {title: configured.get(k) for k, title in FIELDS.items()}
    expected["默认动画"] = (a.get("placement") or {}).get("animation")
    for n, form in enumerate((a.get("profile_v2") or {}).get("forms", []), 1):
        expected[f"形态 {n}"] = form.get("animation")
    invalid = [f"{k} · {v}" for k, v in expected.items() if v and v not in actions]
    if invalid or not actions:
        raise ValueError("缺少已配置的动作 " + "、".join(invalid))
    live = a.get("portrait_spine")
    if live:
        if live.get("action") not in actions or live.get("fps") not in (15, 30, 60):
            raise ValueError("动态头像动作或帧率无效。")
        for key, label in PORTRAIT_EVENTS.items():
            if key in live and (not isinstance(live[key], str) or live[key] not in actions):
                raise ValueError(f"动态头像「{label}」指定的动作不存在。")
        if not (0 < live["span"] < 1e6 and abs(live["cx"]) < 1e6 and abs(live["cy"]) < 1e6):
            raise ValueError("动态头像取景无效。")
        if any(live.get(k) != v for k, v in portrait_assets(pack).items()):
            raise ValueError("动态头像与模型不匹配。")
        if a.get("portrait_idle") or not pack.visual_path("portrait_gameplay"):
            raise ValueError("动态头像缺少静态备用图或与旧序列帧冲突。")
    portrait = a.get("portrait_idle") or {}
    if portrait.get("sheet"):
        image_size(inside(pack, portrait["sheet"]))
    return (
        box,
        atlas_scale(text),
        f"{len(bones)} 根骨骼 · {rendered} 个可渲染附件 · {len(actions)} 个动作",
    )


def check_fit(studio, name, slot, box, scale):
    plan = studio.preview(name, slot)
    a = studio.packs[name].state["animation"]
    menu = float((a.get("scene_actions") or {}).get("main_menu_scale", 1))
    risks = []
    for model in studio.scale.slots(studio.targets[slot]):
        spec = plan[model.prefix]
        base = 0.01 * scale / float(box["height"]) * model.height * spec["scale_multiplier"]
        for scene, title in zip(SCENES, SCENE_LABELS):
            anchor = spec["scene_anchors"][scene]
            for i, axis in enumerate(("x", "y")):
                limit = HEIGHTS[scene] / 2 * (16 / 9 if i == 0 else 1)
                unit = (
                    base
                    * model.scenes[scene].scale[i]
                    * spec["scene_scale_ratios"][scene][i]
                    * (menu if scene == "MainMenu" else 1)
                )
                low = (
                    anchor[i] + (float(box.get(axis, 0)) + spec["root_" + axis + "_offset"]) * unit
                )
                high = low + unit * float(box["width" if i == 0 else "height"])
                if not math.isfinite(high + low) or unit <= 0:
                    raise ValueError("模型变换无效 " + title)
                if min(high, limit) - max(low, -limit) < 0.65 * min(high - low, 2 * limit):
                    risks.append(f"{model.prefix} · {title} · {'横向' if i == 0 else '纵向'}")
    return risks


def check_audio(pack, target):
    clips = clips_for(pack, target)
    found = set()
    skipped = set()
    originals = set()
    errors = []
    count = 0
    for c in clips:
        if c.status == "沿用原声":
            originals.add(c.title)
            continue
        if c.status == "未映射":
            skipped.add(c.title)
        elif not c.status:
            found.add(c.event)
        if c.path is None:
            errors.append(f"{c.title} #{c.number} · {c.status}")
            continue
        count += 1
        if c.digest and sha256_file(c.path) != c.digest:
            errors.append(c.path.name + " 文件校验值不符")
        with wave.open(str(c.path), "rb") as f:
            if f.getnframes() < 1:
                raise ValueError("空语音 " + c.path.name)
            f.setpos(f.getnframes() - 1)
            if len(f.readframes(1)) != f.getsampwidth() * f.getnchannels():
                errors.append("语音截断 " + c.path.name)
    if errors:
        return "错误", f"{len(errors)} 条语音异常", "\n".join(errors)
    notes = []
    if skipped:
        notes.append("目标没有对应路由 · " + "、".join(sorted(skipped)))
    if originals:
        notes.append("沿用原声 · " + "、".join(sorted(originals)))
    if any(c.status == "未启用" for c in clips):
        notes.append("此包已停用语音替换。")
    return (
        "注意" if skipped else "正常" if found else "信息",
        f"{count} 条语音 · {len(found)} 个映射事件 · {len(skipped)} 个未映射",
        "\n".join(notes) or "文件、格式和事件映射检查通过。",
    )


def inspect_packs(studio, names, describe):
    rows = []
    groups = defaultdict(list)
    for slot, name in studio.bindings.items():
        groups[name].append(slot)
    for name in names:
        pack = studio.packs[name]
        title = pack.state["pack"]["name"]

        def add(status, area, summary, detail=""):
            rows.append(
                (status, area, title + "  ·  " + summary, f"{title}   /   {name}\n" + detail)
            )

        try:
            images = get_visuals(pack)
            for label, _, p in images:
                image_size(p)
            add(
                "正常" if images else "信息",
                "图片",
                f"{len(images)} 张已配置图片",
                ", ".join(label for label, _, _ in images),
            )
        except Exception as exc:
            add("错误", "图片", "图片缺失或损坏", str(exc))
        rig = None
        if pack.state.get("animation", {}).get("mode") == "spine":
            try:
                rig = skeleton_check(pack)
                add(
                    "正常", "模型", rig[2], "已核对骨骼、插槽、图集、纹理、可渲染附件与已配置动作。"
                )
            except Exception as exc:
                add("错误", "模型", "模型检查失败", str(exc))
        else:
            add("信息", "模型", "静态皮肤，跳过骨骼检查")
        targets = [(slot, studio.targets[slot], describe(slot)) for slot in groups[name]]
        if not targets:
            targets = [(None, pack.state["target"], "原包目标 · 未绑定")]
        for slot, target, label in targets:
            try:
                status, summary, detail = check_audio(pack, target)
                add(status, "语音", label + " · " + summary, detail)
            except Exception as exc:
                add("错误", "语音", label + " · 语音清单异常", str(exc))
            if rig and slot:
                try:
                    risks = check_fit(studio, name, slot, *rig[:2])
                    add(
                        "注意" if risks else "正常",
                        "适配",
                        label + (" · 可能超出视口" if risks else " · 四场景计算通过"),
                        "按 16∶9 预览视口和静态骨骼边界估算，特效和镜头可能改变结果。请在实时适配页核对。\n"
                        + "\n".join(risks),
                    )
                except Exception as exc:
                    add("错误", "适配", label + " · 计算失败", str(exc))
    return rows
