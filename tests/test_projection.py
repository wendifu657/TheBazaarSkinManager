from copy import deepcopy
from pathlib import Path
from unittest import TestCase

from skin_projection import SCENES, Scene, Slot, normalize, project
from v2_paths import DATA, GAME, require_sandbox


def slot(prefix, height, scale, x, y):
    return Slot(prefix, height, {s: Scene((scale, scale), (x, y)) for s in SCENES})


class ProjectionTests(TestCase):
    def setUp(self):
        self.source = slot("source", 200, 1, 2, -6)
        self.target = slot("target", 400, 2, 1, -3)
        self.profile = normalize(
            {"animation": "idle", "scale_multiplier": 1.1}, [self.source], [self.source]
        )

    def test_placement_is_independent_of_size(self):
        base = project(self.profile, [self.target])["target"]
        moved = project(self.profile, [self.target], [self.target])["target"]
        self.assertEqual(base["scene_anchors"]["PvpScreen"], [2, -6])
        self.assertEqual(moved["scene_anchors"]["PvpScreen"], [1, -3])
        self.assertEqual(moved["scale_multiplier"], 0.55)
        self.assertEqual(moved["scene_scale_ratios"]["PvpScreen"], [0.5, 0.5])

    def test_one_pose_and_dual_pose(self):
        extra = slot("creature", 800, 2, 0, 0)
        pair = project(self.profile, [self.target, extra])
        self.assertEqual(pair["creature"]["animation"], "idle")
        native = normalize(
            {
                "animation": "idle",
                "bundle_overrides": {"creature": {"animation": "rage_loop", "root_y_offset": 123}},
            },
            [self.source, extra],
            [self.source, extra],
        )
        pair = project(native, [self.source, extra])
        self.assertEqual(pair["creature"]["animation"], "rage_loop")
        self.assertEqual(pair["creature"]["root_y_offset"], 123)
        self.assertEqual(project(native, [self.target])["target"]["animation"], "idle")

    def test_repeat_and_size(self):
        frozen = deepcopy(self.profile)
        for _ in range(100):
            value = project(self.profile, [self.target], percent=120)["target"]
            self.assertAlmostEqual(value["scale_multiplier"], 0.66)
        self.assertEqual(self.profile, frozen)

    def test_incomplete_profile_and_non_finite(self):
        for height in (float("nan"), float("inf"), -1, 0):
            self.profile["forms"][0]["height"] = height
            with self.assertRaises(ValueError):
                project(self.profile, [self.target])
        with self.assertRaises(ValueError):
            project({"version": 3}, [self.target])

    def test_reject_unrelated_paths(self):
        for unsafe in (None, Path.cwd(), GAME.parent, DATA):
            with self.assertRaises(RuntimeError):
                require_sandbox(unsafe)
