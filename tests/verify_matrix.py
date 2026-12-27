"""Offline integration suite against the copied snapshot; no writes to the live game."""

import json
from copy import deepcopy
from math import isclose
from pathlib import Path

import spine_manager_core as spine
from bazaar_skin_manager import existing_install_record, sha256_file
from skin_projection import SCENES
from spine_scene_scale import prefab_layout_position, scene_nodes
from studio_v2 import Studio, save_json
from v2_paths import GAME, require_sandbox


def verify_matrix(studio):
    rows = 0
    forms = 0
    profiles = 0
    for name, workspace in studio.packs.items():
        state = workspace.state
        animation = state["animation"]
        if animation["mode"] != "spine":
            continue
        profiles += 1
        original = deepcopy(animation)
        profile = studio.scale.profile(animation, state["target"])
        for slot, target in studio.targets.items():
            plan = studio.preview(name, slot)
            copy = deepcopy(animation)
            studio.scale.apply(copy, state["target"], target)
            assert copy["placement"]["bundle_overrides"] == plan
            for i, dest in enumerate(studio.scale.slots(target)):
                form = profile["forms"][min(i, len(profile["forms"]) - 1)]
                planned = plan[dest.prefix]
                assert isclose(
                    planned["scale_multiplier"] * dest.height,
                    form["height"] * animation.get("size_percent_v2", 100) / 100,
                )
                assert planned["root_x_offset"] == form["root_x"]
                assert planned["root_y_offset"] == form["root_y"]
                idle = (
                    (animation.get("scene_actions") or {}).get("idle")
                    if i == 0 or len(profile["forms"]) == 1
                    else None
                )
                if idle or form["animation"]:
                    assert planned["animation"] == (idle or form["animation"])
                for scene in SCENES:
                    expected = form["scenes"][scene]
                    adjust = animation.get("scene_adjustments_v2", {}).get(scene, {})
                    ratios = planned["scene_scale_ratios"][scene]
                    actual = dest.scenes[scene]
                    assert all(
                        isclose(r * x, y * adjust.get("size", 100) / 100)
                        for r, x, y in zip(ratios, actual.scale, expected["scale"])
                    )
                    base = animation.get("position_reference_v2")
                    anchor = expected["anchor"]
                    if base:
                        slots = studio.scale.slots(base)
                        anchor = slots[min(i, len(slots) - 1)].scenes[scene].anchor
                    assert tuple(planned["scene_anchors"][scene]) == tuple(
                        z + adjust.get(axis, 0) for z, axis in zip(anchor, "xy")
                    )
                forms += 1
            rows += 1
        assert original == animation
    return dict(
        profiles=profiles,
        slots=len(studio.targets),
        bindings=rows,
        models=forms,
        scenes=forms * len(SCENES),
    )


def verify_files(studio):
    record = existing_install_record()
    require_sandbox(record["game"]["game_dir"])
    assert not record["deployment_warnings"], record["deployment_warnings"]
    for patch in record["native_patches"]:
        path = Path(patch["target"])
        assert path.resolve().is_relative_to(GAME)
        assert sha256_file(path) == patch["patched_sha256"]
    verified = {}
    for req in record["spine_replacements"]:
        adapter = next(
            t for t in studio.scale.targets.values() if t.adapter_id == req["adapter_id"]
        )
        row = next(item for item in record["packs"] if item["target"]["skin"] == adapter.skin)
        name = next(
            k for k, p in studio.packs.items() if p.state["pack"]["id"] == row["source_pack"]["id"]
        )
        state = studio.packs[name].state
        profile = state["animation"]["profile_v2"]
        for index, contract in enumerate(spine._bundle_contracts(adapter)):
            prefix = studio.scale.measure(contract).prefix
            path = spine._bundle_path(studio.scale.game, contract)
            env = spine._unitypy(contract.unity_version).load(path.read_bytes())
            asset, _ = spine._named(env, "MonoBehaviour", prefix + "_SkeletonData")
            data = asset.read_typetree()
            _, text = spine._named(env, "TextAsset", prefix + ".json")
            payload = json.loads(text.m_Script)
            _, atlas = spine._named(env, "TextAsset", prefix + ".atlas")
            form = profile["forms"][min(index, len(profile["forms"]) - 1)]
            expected_scale = (
                0.01
                * state["animation"].get("size_percent_v2", 100)
                / 100
                * form["height"]
                * spine.atlas_scale(atlas.m_Script)
                / payload["skeleton"]["height"]
            )
            assert isclose(data["scale"], expected_scale, rel_tol=1e-5), (
                prefix,
                data["scale"],
                expected_scale,
            )
            nodes = scene_nodes(env, asset, prefix)
            for scene in SCENES:
                obj, scale = nodes[scene]
                anchor = prefab_layout_position(obj.read(), prefix)[:2]
                wanted = form["scenes"][scene]
                base = state["animation"].get("position_reference_v2")
                expected_anchor = wanted["anchor"]
                if base:
                    slots = studio.scale.slots(base)
                    expected_anchor = slots[min(index, len(slots) - 1)].scenes[scene].anchor
                adjustment = state["animation"].get("scene_adjustments_v2", {}).get(scene, {})
                expected_anchor = [
                    v + adjustment.get(axis, 0) for v, axis in zip(expected_anchor, "xy")
                ]
                expected_scale = [v * adjustment.get("size", 100) / 100 for v in wanted["scale"]]
                assert all(
                    isclose(x, y, abs_tol=1e-5)
                    for x, y in zip((*scale, *anchor), (*expected_scale, *expected_anchor))
                ), (prefix, scene)
            verified[prefix] = dict(scale=data["scale"], pack=name, scenes=len(nodes))
    return verified


if __name__ == "__main__":
    s = Studio()
    s.migrate()
    matrix = verify_matrix(s)
    print(matrix, flush=True)
    verified = verify_files(s)
    print(verified)
    save_json(
        Path("verification-" + str(len({i["pack"] for i in verified.values()})) + ".json"),
        dict(matrix=matrix, models=verified),
    )
