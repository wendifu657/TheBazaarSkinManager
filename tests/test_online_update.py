"""All tests use disposable data, signing keys and download responses."""

import json
import random
import tempfile
import threading
import unittest
from io import BytesIO
from pathlib import Path
from unittest.mock import Mock, patch

import online_update as u
import update_install as inst
from nacl.signing import SigningKey
from publish_update import sign


class Updates(unittest.TestCase):
    def setUp(self):
        directory = tempfile.TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        self.home = Path(directory.name).resolve()
        self.exe = self.home / u.ASSET
        self.old = random.Random(42).randbytes(2_000_000)
        self.new = self.old[:130000] + b"replace" + self.old[130006:]
        self.exe.write_bytes(self.old)
        self.key = SigningKey.generate()
        self.public = bytes(self.key.verify_key).hex()
        self.raw = sign(self.new, "2.0.10", "公开版", self.key)
        self.job = u.plan(self.raw, "2.0.9", self.exe, self.public)
        self.cancel = threading.Event()
        self.sentinel = self.home / "data-v2" / "bindings.json"
        self.sentinel.parent.mkdir()
        self.sentinel.write_bytes(b'{"keep":"me"}')

    def tearDown(self):
        self.assertEqual(self.sentinel.read_bytes(), b'{"keep":"me"}')

    def test_delta_and_skip_versions(self):
        calls = []

        def read(url, start, end, total, progress, cancel):
            self.assertTrue(url.endswith("/download/v2.0.10/BazaarSkinManager.exe"))
            calls.append(end - start)
            return self.new[start:end]

        self.assertIsNone(u.plan(self.raw, "2.0.10", self.exe, self.public))
        self.assertIsNone(u.plan(self.raw, "2.1.0", self.exe, self.public))
        self.assertEqual(
            u.assemble(self.job, self.exe, Mock(), self.cancel, download=read), self.new
        )
        self.assertEqual(sum(calls), self.job.transfer)
        self.assertLess(sum(calls), len(self.new) // 2)
        calls.clear()
        self.assertEqual(u.assemble(self.job, self.exe, Mock(), self.cancel, True, read), self.new)
        self.assertEqual(calls, [len(self.new)])

    def test_tampering(self):
        changed = json.loads(self.raw)
        changed["release"]["version"] = "3.0.0"
        with self.assertRaises(ValueError):
            u.verified(u.canonical(changed), self.public)
        with self.assertRaises(ValueError):
            u.verified(self.raw, bytes(SigningKey.generate().verify_key).hex())
        with self.assertRaises(ValueError):
            u.assemble(
                self.job,
                self.exe,
                Mock(),
                self.cancel,
                download=lambda url, a, b, *args: bytes(b - a),
            )
        self.assertEqual(self.exe.read_bytes(), self.old)

    def test_cancel_or_changed_base(self):
        self.cancel.set()
        with self.assertRaises(u.Cancelled):
            u.assemble(self.job, self.exe, Mock(), self.cancel)
        self.exe.write_bytes(b"changed")
        with self.assertRaises(ValueError):
            u.assemble(self.job, self.exe, Mock(), self.cancel)

    def test_http_range(self):
        for code, header, err in [
            (206, "bytes 3-5/7", None),
            (200, None, u.RangeUnavailable),
            (206, "bytes 0-2/7", ValueError),
        ]:
            response = BytesIO(b"123")
            response.status = code
            response.headers = {"Content-Range": header}
            with patch.object(u, "request", return_value=response) as get:
                args = ("test", 3, 6, 7, Mock(), self.cancel)
                if err:
                    with self.assertRaises(err):
                        u.fetch(*args)
                else:
                    self.assertEqual(u.fetch(*args), b"123")
                get.assert_called_once_with("test", {"Range": "bytes=3-5"})

    def stage(self):
        with patch("data_storage.location_file", return_value=self.home / "lock"):
            inst.prepare(self.job, self.exe, self.new, launch=Mock())
        self.folder = self.home / u.WORK
        return self.folder / inst.BACKUP, self.exe.name, self.job.original, "2.0.9", self.public

    def test_success(self):
        def launch(exe, flag, nonce):
            self.assertEqual(exe, self.exe)
            self.assertEqual(flag, "--update-ready")
            (self.folder / (nonce + ".ready")).write_bytes(b"ready")
            return Mock()

        self.assertTrue(inst.apply(*self.stage(), launch=launch))
        self.assertEqual(self.exe.read_bytes(), self.new)
        self.assertEqual((self.folder / inst.BACKUP).read_bytes(), self.old)

    def test_recover_after_crash(self):
        launch = Mock()
        launch.return_value.poll.return_value = 1
        self.assertFalse(inst.apply(*self.stage(), launch=launch))
        launch.assert_called_with(self.exe, "--update-rollback")
        self.assertEqual(self.exe.read_bytes(), self.old)

    def test_recheck_before_replacing(self):
        args = self.stage()
        with self.assertRaises(ValueError):
            inst.apply(args[0], "../other.exe", *args[2:], launch=Mock())
        (self.folder / inst.CANDIDATE).write_bytes(b"tamper")
        with self.assertRaises(ValueError):
            inst.apply(*args, launch=Mock())
        self.assertEqual(self.exe.read_bytes(), self.old)
