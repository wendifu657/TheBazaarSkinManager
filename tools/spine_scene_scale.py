import math
import re
from pathlib import Path

from bazaar_skin_manager import (
    existing_install_record,
    preferred_game_install,
    sha256_file,
)
from skin_projection import DEFAULT, PVP_SCENE, SCENES, Scene, Slot, normalize, project


def _prefab_name(name):
    # Some bundles omit zero padding in the Spine data name but keep it on the prefab.
    return re.sub(r"\d+", lambda match: str(int(match[0])), name).casefold()


def scene_nodes(environment, skeleton_asset, prefix):
    """Find the prefab transforms that draw the actual bound skeleton."""
    root_name = _prefab_name(prefix + "_SE_P")
    renderers = set()
    for obj in environment.objects:
        if obj.type.name != "MonoBehaviour" or obj.assets_file is not skeleton_asset.assets_file:
            continue
        try:
            data = obj.read_typetree()
        except (ValueError, RuntimeError, KeyError):
            continue
        binding = data.get("skeletonDataAsset") or {}
        if binding.get("m_FileID") == 0 and binding.get("m_PathID") == skeleton_asset.path_id:
            renderers.add(data["m_GameObject"]["m_PathID"])

    result = {}
    ambiguous = set()
    for obj in environment.objects:
        if (
            obj.type.name not in {"Transform", "RectTransform"}
            or obj.assets_file is not skeleton_asset.assets_file
        ):
            continue
        transform = obj.read()
        if transform.m_GameObject.path_id not in renderers:
            continue
        node = transform
        x = y = 1.0
        while node is not None:
            x *= node.m_LocalScale.x
            y *= node.m_LocalScale.y
            name = node.m_GameObject.read().m_Name
            if _prefab_name(name) == root_name:
                break
            parent = node.m_Father.read() if node.m_Father else None
            if (
                name in SCENES
                and parent
                and _prefab_name(parent.m_GameObject.read().m_Name) == root_name
            ):
                scales = abs(x * parent.m_LocalScale.x), abs(y * parent.m_LocalScale.y)
                if all(math.isfinite(v) and v > 0 for v in scales):
                    if name in result:
                        ambiguous.add(name)
                    result[name] = (obj, scales)
                break
            node = parent
    return {name: value for name, value in result.items() if name not in ambiguous}


def _vector(vector):
    return vector.x, vector.y, vector.z


def _cross(left, right):
    x, y, z = left
    a, b, c = right
    return y * c - z * b, z * a - x * c, x * b - y * a


def _rotate(point, rotation, inverse=False):
    axis = _vector(rotation)
    if inverse:
        axis = tuple(-component for component in axis)
    cross = _cross(axis, point)
    double_cross = _cross(axis, cross)
    return tuple(
        value + 2 * (rotation.w * a + b) for value, a, b in zip(point, cross, double_cross)
    )


def _prefab_ancestors(renderer, prefix):
    root_name = _prefab_name(prefix + "_SE_P")
    ancestors = []
    node = renderer
    while node.m_Father:
        node = node.m_Father.read()
        if _prefab_name(node.m_GameObject.read().m_Name) == root_name:
            return ancestors
        ancestors.append(node)
    raise ValueError(f"Could not locate the SkinEdit prefab for {prefix}.")


def _layout_offsets(ancestors):
    """Resolve RectTransform positions as Unity does after laying out the prefab."""
    size = pivot = (0.0, 0.0)
    offsets = []
    for parent in reversed(ancestors):
        x, y, z = _vector(parent.m_LocalPosition)
        if hasattr(parent, "m_AnchoredPosition"):
            lo = parent.m_AnchorMin.x, parent.m_AnchorMin.y
            hi = parent.m_AnchorMax.x, parent.m_AnchorMax.y
            local_pivot = parent.m_Pivot.x, parent.m_Pivot.y
            anchored = parent.m_AnchoredPosition.x, parent.m_AnchoredPosition.y
            size_delta = parent.m_SizeDelta.x, parent.m_SizeDelta.y
            span = tuple(b - a for a, b in zip(lo, hi))
            x, y = (
                pos + extent * (low + stretch * local - outer)
                for pos, extent, low, stretch, local, outer in zip(
                    anchored, size, lo, span, local_pivot, pivot
                )
            )
            size = tuple(
                extent * stretch + delta for extent, stretch, delta in zip(size, span, size_delta)
            )
            pivot = local_pivot
        else:
            size = pivot = (0.0, 0.0)
        offsets.append((x, y, z))
    return reversed(offsets)


def _position_in_prefab(renderer, ancestors, offsets=None):
    if offsets is None:
        offsets = (_vector(parent.m_LocalPosition) for parent in ancestors)
    point = _vector(renderer.m_LocalPosition)
    for parent, offset in zip(ancestors, offsets):
        scaled = tuple(value * scale for value, scale in zip(point, _vector(parent.m_LocalScale)))
        rotated = _rotate(scaled, parent.m_LocalRotation)
        point = tuple(value + origin for value, origin in zip(rotated, offset))
    return point


def prefab_position(renderer, prefix):
    return _position_in_prefab(renderer, _prefab_ancestors(renderer, prefix))


def prefab_layout_position(renderer, prefix):
    ancestors = _prefab_ancestors(renderer, prefix)
    return _position_in_prefab(renderer, ancestors, _layout_offsets(ancestors))


def _set_prefab_position(renderer, prefix, x, height):
    ancestors = _prefab_ancestors(renderer, prefix)
    _, _, z = _position_in_prefab(renderer, ancestors)
    expected = x, height, z
    point = expected
    for parent in reversed(ancestors):
        relative = tuple(
            value - offset for value, offset in zip(point, _vector(parent.m_LocalPosition))
        )
        rotated = _rotate(relative, parent.m_LocalRotation, inverse=True)
        scales = _vector(parent.m_LocalScale)
        if any(not math.isfinite(scale) or scale == 0 for scale in scales):
            raise ValueError(f"Invalid parent transform for {prefix}.")
        point = tuple(value / scale for value, scale in zip(rotated, scales))
    if not all(math.isfinite(value) for value in point):
        raise ValueError(f"Invalid display position for {prefix}.")
    renderer.m_LocalPosition.x, renderer.m_LocalPosition.y, renderer.m_LocalPosition.z = point
    return expected


def adjust_bundle_scenes(path, target, ratios, pvp_anchor_y=None, anchors=None):
    """Apply in prefab coordinates and verify the effective layout after serialization."""
    from spine_manager_core import _named, _unitypy, bundle_crc32

    prefix = target.prefix
    unity = _unitypy(target.unity_version)
    environment = unity.load(path.read_bytes())
    asset, _ = _named(environment, "MonoBehaviour", prefix + "_SkeletonData")
    nodes = scene_nodes(environment, asset, prefix)
    positions = dict(anchors or {})
    if pvp_anchor_y is not None and PVP_SCENE not in positions:
        obj = nodes[PVP_SCENE][0].read()
        x, y, _ = prefab_layout_position(obj, prefix)
        positions[PVP_SCENE] = (x, y + pvp_anchor_y - prefab_position(obj, prefix)[1])
    expected = {}
    for name in set(ratios) | set(positions):
        obj, scale = nodes[name]
        renderer = obj.read()
        x, y = ratios.get(name, (1.0, 1.0))
        if not all(math.isfinite(v) and v > 0 for v in (x, y)):
            raise ValueError(f"Invalid scale for {prefix}/{name}")
        renderer.m_LocalScale.x *= x
        renderer.m_LocalScale.y *= y
        if name in positions:
            current = prefab_position(renderer, prefix)
            layout = prefab_layout_position(renderer, prefix)
            px, py = positions[name]
            _set_prefab_position(
                renderer, prefix, px + current[0] - layout[0], py + current[1] - layout[1]
            )
        renderer.save()
        expected[name] = (scale[0] * x, scale[1] * y)
    path.write_bytes(environment.file.save())
    saved = unity.load(path.read_bytes())
    asset, _ = _named(saved, "MonoBehaviour", prefix + "_SkeletonData")
    nodes = scene_nodes(saved, asset, prefix)
    for name, scale in expected.items():
        obj, actual = nodes[name]
        position = prefab_layout_position(obj.read(), prefix)[:2]
        wanted = (*scale, *positions.get(name, position))
        if not all(
            math.isclose(a, b, rel_tol=1e-6, abs_tol=1e-5)
            for a, b in zip(wanted, (*actual, *position))
        ):
            raise RuntimeError(f"Saved transform mismatch for {prefix}/{name}")
    return {"output_crc32": bundle_crc32(saved), "output_sha256": sha256_file(path)}


class SpineBindingScale:
    def __init__(self, game_dir, targets):
        self.game = preferred_game_install(game_dir)
        self.targets = {(t.hero.casefold(), t.skin.casefold()): t for t in targets}
        self.metrics = {}
        record = existing_install_record() or {}
        current = (
            Path((record.get("game") or {}).get("game_dir") or ".").resolve()
            == self.game.game_dir.resolve()
        )
        self.installed = (
            {Path(row["target"]).resolve(): row for row in record.get("native_patches", ())}
            if current
            else {}
        )

    @staticmethod
    def key(target):
        return (str(target.get("hero") or "").casefold(), str(target.get("skin") or "").casefold())

    def measure(self, contract):
        from spine_manager_core import (
            _binary_bounds,
            _bundle_path,
            _named,
            _resolve_contract_prefix,
            _unitypy,
            atlas_scale,
        )

        key = contract.bundle_relative, contract.prefix
        if key in self.metrics:
            return self.metrics[key]
        path = _bundle_path(self.game, contract)
        entry = self.installed.get(path)
        digest = sha256_file(path)
        if entry and digest == entry["patched_sha256"]:
            path = Path(entry["backup"])
            digest = sha256_file(path)
            if digest != entry["original_sha256"]:
                raise RuntimeError(f"Invalid original bundle backup: {path.name}")
        supported = set(contract.supported_original_sha256)
        if supported and digest.casefold() not in supported:
            raise RuntimeError(f"Unsupported original bundle: {path.name}")
        prefix = _resolve_contract_prefix(path, contract)
        environment = _unitypy(contract.unity_version).load(path.read_bytes())
        _, atlas = _named(environment, "TextAsset", prefix + ".atlas")
        asset, _ = _named(environment, "MonoBehaviour", prefix + "_SkeletonData")
        height = _binary_bounds(environment, prefix)[3] / atlas_scale(atlas.m_Script)
        if not math.isfinite(height) or height <= 0:
            raise ValueError(f"Invalid reference dimensions for {prefix}.")
        nodes = scene_nodes(environment, asset, prefix)
        scenes = {
            name: Scene(scale, prefab_layout_position(obj.read(), prefix)[:2])
            for name, (obj, scale) in nodes.items()
        }
        result = Slot(prefix, height, scenes)
        self.metrics[key] = result
        return result

    def slots(self, target):
        from spine_manager_core import _bundle_contracts

        entry = self.targets.get(self.key(target))
        if entry is None:
            raise ValueError(f"Unknown Spine slot: {target}")
        return tuple(self.measure(contract) for contract in _bundle_contracts(entry))

    def profile(self, animation, source):
        if "profile_v2" in animation:
            return animation["profile_v2"]
        placement = animation.get("placement") or {}
        size = placement.get("reference_target") or (source if source.get("hero") else DEFAULT)
        position = placement.get("position_reference_target") or size
        return normalize(placement, self.slots(size), self.slots(position))

    def plan(self, animation, source, target):
        position = animation.get("position_reference_v2")
        result = project(
            self.profile(animation, source),
            self.slots(target),
            self.slots(position) if position else None,
            animation.get("size_percent_v2", 100),
            animation.get("scene_adjustments_v2"),
        )

        idle = (animation.get("scene_actions") or {}).get("idle")
        if idle:
            forms = self.profile(animation, source)["forms"]
            for i, entry in enumerate(result.values()):
                if i == 0 or len(forms) == 1:
                    entry["animation"] = idle
        return result

    def apply(self, animation, source, target):
        animation["profile_v2"] = self.profile(animation, source)
        overrides = self.plan(animation, source, target)
        animation.setdefault("placement", {})["bundle_overrides"] = overrides
        return overrides
