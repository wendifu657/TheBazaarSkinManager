"""First launch with tiny local Steam fixtures. Never read or write an installed game."""

import json
import shutil
import tempfile
import threading
import unittest
from pathlib import Path
from unittest.mock import Mock, patch

import first_run as setup
import live_deploy


class FirstRun(unittest.TestCase):
    def setUp(self):
        td = tempfile.TemporaryDirectory()
        self.addCleanup(td.cleanup)
        root = Path(td.name).resolve()
        self.data = root / "便携版/data-v2"
        self.game = root / "Steam" / setup.GAME_REL
        self.manifest = self.game.parents[1] / setup.MANIFEST
        self.library = self.data / "manager/workspaces"
        self.bindings = self.data / "bindings.json"
        self.snapshot = self.data / "sandbox/snapshot.json"
        self.cancel = threading.Event()
        self.progress = Mock()
        files = {}
        for name, content in [
            ("TheBazaar.exe", b"fixture"),
            ("TheBazaar_Data/Managed/test.dll", b"test"),
        ]:
            f = self.game / name
            f.parent.mkdir(parents=True, exist_ok=True)
            f.write_bytes(content)
            files[name] = {"size": len(content), "sha256": setup.manager.sha256_file(f)}
        self.manifest.write_text(
            '"appid" "1617400"\n"buildid" "123"\n"installdir" "The Bazaar"\n"LastOwner" "secret"'
        )
        self.enterContext(patch.object(setup, "DATA", self.data))
        self.enterContext(
            patch("data_storage.location_file", return_value=self.data / "data-location.json")
        )
        self.enterContext(
            patch.object(setup, "read_recipe", return_value={"build": "123", "files": files})
        )
        self.detect = self.enterContext(
            patch.object(
                setup.manager,
                "detect_installs",
                return_value=[setup.manager.explicit_install(self.game)],
            )
        )

    def run_init(self, manual=False):
        return setup.initialize(self.progress, self.cancel, self.game if manual else None)

    def test_clean_init_isolated_and_idempotent(self):
        self.assertTrue(self.run_init())
        self.assertTrue(setup.ready())
        self.assertEqual(json.loads(self.bindings.read_bytes()), {})
        self.assertEqual(list(self.library.iterdir()), [])
        self.assertTrue((self.data / "exports").is_dir())
        copy = self.data / "sandbox" / setup.GAME_REL / "TheBazaar.exe"
        self.assertFalse(copy.samefile(self.game / "TheBazaar.exe"))
        self.assertNotIn("secret", (copy.parents[2] / setup.MANIFEST).read_text())
        self.assertNotIn("selected_game", json.loads(self.snapshot.read_bytes()))
        self.assertEqual(self.progress.call_args.args[:2], (11, 11))
        (self.library / "existing").mkdir()
        self.bindings.write_text('{"slot":"existing"}')
        copy.write_bytes(b"locally changed")
        self.detect.reset_mock()
        self.assertFalse(self.run_init())
        self.detect.assert_not_called()
        self.assertEqual(copy.read_bytes(), b"locally changed")
        self.assertEqual((self.game / "TheBazaar.exe").read_bytes(), b"fixture")
        self.assertEqual(self.bindings.read_bytes(), b'{"slot":"existing"}')

    def test_select_game_and_reuse_for_deploy(self):
        self.detect.return_value = []
        with self.assertRaisesRegex(setup.SetupError, "未找到"):
            self.run_init()
        self.assertTrue(self.run_init(True))
        with (
            patch.object(live_deploy, "MARKER", self.snapshot),
            patch.object(live_deploy, "state", return_value={}),
        ):
            self.assertEqual(live_deploy.find_game().game_dir, self.game)

    def test_bad_hash_and_retry(self):
        target = self.game / "TheBazaar_Data/Managed/test.dll"
        target.write_bytes(b"bad!")
        with self.assertRaisesRegex(setup.SetupError, "校验失败"):
            self.run_init()
        self.assertFalse(self.snapshot.exists())
        self.assertFalse(self.bindings.exists())
        self.assertFalse(list(self.data.glob(".first-run-*")))
        target.write_bytes(b"test")
        self.assertTrue(self.run_init())

    def test_cancel_cleanup(self):
        self.progress.side_effect = lambda n, *args: self.cancel.set() if n else None
        with self.assertRaises(setup.Cancelled):
            self.run_init()
        self.assertFalse((self.data / "sandbox").exists())
        self.assertFalse(list(self.data.glob(".first-run-*")))

    def test_build_rejected_before_copy(self):
        self.manifest.write_text(self.manifest.read_text().replace("123", "456"))
        with self.assertRaisesRegex(setup.SetupError, "构建号"):
            self.run_init()
        self.assertFalse(self.snapshot.exists())

    def test_no_free_space(self):
        usage = shutil.disk_usage(self.game)._replace(free=1)
        with (
            patch("first_run.shutil.disk_usage", return_value=usage),
            self.assertRaisesRegex(setup.SetupError, "可用空间"),
        ):
            self.run_init()
        self.assertFalse(self.snapshot.exists())

    def test_partial_existing_state_not_replaced(self):
        self.library.mkdir(parents=True)
        (self.library / "project").mkdir()
        self.bindings.write_text('{"a":"project"}')
        self.snapshot.parent.mkdir()
        prev = self.snapshot.parent / "keep"
        prev.write_bytes(b"unchanged")
        with self.assertRaisesRegex(setup.SetupError, "缺少"):
            self.run_init()
        self.assertEqual(prev.read_bytes(), b"unchanged")
        self.assertEqual(self.bindings.read_text(), '{"a":"project"}')
        self.assertFalse(self.snapshot.exists())

    def test_missing_bindings_with_existing_projects(self):
        (self.library / "keep").mkdir(parents=True)
        with self.assertRaisesRegex(setup.SetupError, "bindings"):
            self.run_init()
        self.assertFalse(self.bindings.exists())

    def test_missing_resource_and_bad_manifest(self):
        (self.game / "TheBazaar_Data/Managed/test.dll").unlink()
        with self.assertRaisesRegex(setup.SetupError, "缺失"):
            self.run_init()
        self.manifest.write_text(self.manifest.read_text().replace("1617400", "9876"))
        with self.assertRaisesRegex(setup.SetupError, "不一致"):
            self.run_init(True)

    def test_reject_escaping_path(self):
        with self.assertRaises(setup.SetupError):
            setup.local_path(self.game, "../outside")
