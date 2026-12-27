"""Pure projection from persisted, hero-independent poses to a prefab slot."""

from dataclasses import asdict, dataclass
from math import isfinite

SCENES = ("MainMenu", "PvpScreen", "EndOfDayScreen", "EndOfGameScreen")
PVP_SCENE = "PvpScreen"
DEFAULT = {"hero": "Vanessa", "skin": "Skin_VAN_01/A"}


@dataclass(frozen=True)
class Scene:
    scale: tuple[float, float]
    anchor: tuple[float, float]  # after Unity RectTransform layout


@dataclass(frozen=True)
class Slot:
    prefix: str
    height: float
    scenes: dict[str, Scene]


@dataclass(frozen=True)
class Pose:
    height: float  # atlas-normalized skeleton height, before scene scaling
    scenes: dict[str, Scene]
    root_x: float
    root_y: float
    animation: str

    @classmethod
    def read(cls, row):
        return cls(
            **{
                **row,
                "scenes": {
                    name: Scene(tuple(values["scale"]), tuple(values["anchor"]))
                    for name, values in row["scenes"].items()
                },
            }
        )


def normalize(placement, sizes, positions):
    """Compile old authored offsets once. Do not carry destination overrides along."""
    forms = []
    overrides = placement.get("bundle_overrides") or {}
    for i, size in enumerate(sizes):
        base = positions[min(i, len(positions) - 1)]
        authored = {**placement, **overrides.get(size.prefix, {})}
        scenes = {name: Scene(size.scenes[name].scale, base.scenes[name].anchor) for name in SCENES}
        pose = Pose(
            size.height * float(authored.get("scale_multiplier", 1)),
            scenes,
            float(authored.get("root_x_offset", 0)),
            float(authored.get("root_y_offset", 300)),
            str(authored.get("animation") or ""),
        )
        forms.append(asdict(pose))
    return {"version": 2, "forms": forms}


def project(profile, destinations, anchors=None, percent=100, adjustments=None):
    """Produce only final, per-form values. Rebinding never multiplies a past correction."""
    if profile.get("version") != 2 or not profile.get("forms"):
        raise ValueError("Invalid Spine profile")
    poses = [Pose.read(row) for row in profile["forms"]]
    output = {}
    for index, dest in enumerate(destinations):
        pose = poses[min(index, len(poses) - 1)]
        if not 50 <= percent <= 150:
            raise ValueError("Invalid profile size")
        factor = pose.height * (percent / 100) / dest.height
        if not 0.05 <= factor <= 20:
            raise ValueError(f"{dest.prefix}: scale {factor} outside supported range")
        if not all(isfinite(x) and abs(x) <= 12000 for x in (pose.root_x, pose.root_y)):
            raise ValueError(f"{dest.prefix}: invalid root offset")
        ratios, positions = {}, {}
        for name in SCENES:
            wanted, actual = pose.scenes[name], dest.scenes[name]
            anchor = (
                anchors[min(index, len(anchors) - 1)].scenes[name].anchor
                if anchors
                else wanted.anchor
            )
            if len(anchor) != 2 or not all(isfinite(x) for x in anchor):
                raise ValueError(f"{dest.prefix}/{name}: invalid position")
            if not all(
                len(pair) == 2 and all(isfinite(v) and v > 0 for v in pair)
                for pair in (wanted.scale, actual.scale)
            ):
                raise ValueError(f"{dest.prefix}/{name}: invalid scale")
            tuning = (adjustments or {}).get(name, {})
            zoom = float(tuning.get("size", 100)) / 100
            offset = [float(tuning.get(axis, 0)) for axis in ("x", "y")]
            if not 0.5 <= zoom <= 1.5 or not all(abs(v) <= 10 for v in offset):
                raise ValueError(f"{dest.prefix}/{name}: invalid scene adjustments")
            positions[name] = [v + d for v, d in zip(anchor, offset)]
            ratios[name] = [zoom * a / b for a, b in zip(wanted.scale, actual.scale)]
        item = dict(
            scale_multiplier=factor,
            root_x_offset=pose.root_x,
            root_y_offset=pose.root_y,
            scene_scale_ratios=ratios,
            scene_anchors=positions,
        )
        if pose.animation:
            item["animation"] = pose.animation
        output[dest.prefix] = item
    return output
