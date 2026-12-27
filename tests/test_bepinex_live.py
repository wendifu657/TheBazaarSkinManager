"""Steam loader tests use a temporary game and a private transaction journal."""

import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

import bepinex_live as loader
import live_deploy as live


class LoaderTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        base = Path(tmp.name).resolve()
        self.root = base / "The Bazaar"
        self.root.mkdir()
        self.game = SimpleNamespace(game_dir=self.root)
        self.store = base / "state"
        self.enterContext(
            patch.multiple(live, LIVE=self.store, STATE=self.store / "installation.json")
        )
        self.closed = self.enterContext(patch.object(live, "ensure_closed"))
        self.enterContext(patch("data_storage.location_file", return_value=base / "lock"))
        self.active = {"game": str(self.root), "files": {}, "count": 1}
        self.files = loader.payload()

    def existing(self, name, data=None):
        path = self.root / name
        path.parent.mkdir(exist_ok=True, parents=True)
        path.write_bytes(self.files[name] if data is None else data)
        return path

    def apply(self, changes=None):
        return live.apply_changes(
            self.game, {}, self.active, changes or {}, None, loader.inspect(self.root)
        )

    def test_install_readback_and_keep_on_restore(self):
        other = self.existing("BepInEx/plugins/Other/a.dll", b"other")
        self.assertTrue(loader.inspect(self.root).files)
        self.assertFalse((self.root / loader.CORE).exists())
        self.assertEqual(self.apply(), len(self.files))
        self.assertTrue(self.closed.called)
        self.assertFalse(loader.inspect(self.root).files)
        self.assertEqual(
            loader.existing_version(self.root / loader.CORE), live.manager.BEPINEX_VERSION
        )
        self.assertEqual(live.state()["bepinex"]["version"], live.manager.BEPINEX_VERSION)
        self.assertEqual(live.repair_loader(self.game, live.state(), loader.inspect(self.root)), 0)
        live.restore(self.game)
        self.assertEqual(other.read_bytes(), b"other")
        self.assertTrue(all((self.root / p).read_bytes() == v for p, v in self.files.items()))
        self.assertFalse((self.root / "changelog.txt").exists())

    def test_repair_only_missing_files(self):
        self.apply()
        custom = self.files[loader.CONFIG] + b"\n# user options\n"
        self.existing(loader.CONFIG, custom)
        (self.root / loader.PRELOADER).unlink()
        plan = loader.inspect(self.root)
        self.assertTrue(plan.repair)
        self.assertEqual(list(plan.files), [loader.PRELOADER])
        self.assertEqual(live.repair_loader(self.game, live.state(), plan), 1)
        self.assertEqual((self.root / loader.CONFIG).read_bytes(), custom)

    def test_conflict_and_disabled_config(self):
        for name, data in (
            (loader.PROXY, b"other"),
            (loader.CONFIG, b"[General]\nenabled=false\n"),
            (loader.CORE, b"invalid"),
            ("BepInEx/core/BepInEx.Core.dll", b"6"),
        ):
            path = self.existing(name, data)
            with self.assertRaises(RuntimeError):
                self.apply()
            self.assertEqual(path.read_bytes(), data)
            path.unlink()
            self.assertFalse(live.STATE.exists())

    def test_archive_tamper(self):
        archive = self.existing("damaged.zip", b"not archive")
        with (
            patch.object(live.manager, "DEFAULT_BEPINEX_ARCHIVE", archive),
            self.assertRaisesRegex(RuntimeError, "校验失败"),
        ):
            self.apply()
        self.assertFalse(live.STATE.exists())

    def test_running_game(self):
        self.closed.side_effect = RuntimeError("游戏正在运行")
        with self.assertRaisesRegex(RuntimeError, "正在运行"):
            self.apply()
        self.assertEqual(list(self.root.iterdir()), [])

    def test_write_error_and_recovery(self):
        for exc in (OSError, KeyboardInterrupt):
            keep = self.existing(loader.CONFIG)
            create = loader.create_file
            counter = []

            def fail(path, data, counter=counter, exc=exc, create=create):
                if len(counter) == 3:
                    raise exc()
                counter.append(path)
                create(path, data)

            with patch.object(loader, "create_file", fail), self.assertRaises(exc):
                self.apply()
            if exc is KeyboardInterrupt:
                self.assertIn("pending", live.state())
                live.restore(self.game)
            self.assertFalse(live.state())
            self.assertEqual([p for p in self.root.rglob("*") if p.is_file()], [keep])

    def test_later_skin_failure(self):
        keep = self.existing(loader.CORE)
        with (
            patch.object(live, "put", side_effect=OSError("failed skin")),
            self.assertRaises(OSError),
        ):
            self.apply({live.CONFIG.as_posix(): (None, "mock", None)})
        self.assertFalse(live.state())
        self.assertEqual([p for p in self.root.rglob("*") if p.is_file()], [keep])

    def test_conflicting_concurrent_writer(self):
        original = loader.create_file

        def conflict(path, data):
            path.parent.mkdir(exist_ok=True, parents=True)
            path.write_bytes(b"external")
            original(path, data)

        with patch.object(loader, "create_file", conflict), self.assertRaises(FileExistsError):
            self.apply()
        self.assertEqual(
            [p.read_bytes() for p in self.root.rglob("*") if p.is_file()], [b"external"]
        )

    def test_reject_unsafe_journal_paths(self):
        with self.assertRaises(RuntimeError):
            loader.rollback(self.root, {"../external": "0" * 64})
