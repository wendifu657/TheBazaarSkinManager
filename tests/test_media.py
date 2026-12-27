"""Media errors should be visible and must not play unintended files."""

import json
import unittest
from pathlib import Path
from tempfile import TemporaryDirectory
from types import SimpleNamespace
from unittest.mock import patch

from preview_media import clips_for, inside, get_visuals
from voice_player import VoicePlayer


class PreviewTests(unittest.TestCase):
    def setUp(self):
        tmp = TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name).resolve()
        self.target = {"hero": "Demo", "skin": "Demo"}
        self.pack = SimpleNamespace(directory=self.root, state={"target": self.target})
        self.template = {
            "routes": [{"logical_slot": "Idle.default"}, {"logical_slot": "Menu.CharacterSelect"}]
        }
        self.path = self.root / "audio-manifest.json"

    def test_no_manifest(self):
        with patch("preview_media._audio_template", return_value=self.template):
            rows = clips_for(self.pack, self.target)
        self.assertEqual(len(rows), 2)
        self.assertTrue(all(r.status == "沿用原声" and not r.path for r in rows))

    def test_missing_or_invalid_wave(self):
        (self.root / "bad.wav").write_bytes(b"not a WAV")
        self.path.write_text(
            json.dumps(
                {
                    "routes": [
                        {
                            "logical_slot": "Idle.default",
                            "variants": [
                                {"file": "missing.wav"},
                                {"file": "bad.wav"},
                                {"file": "../other.wav"},
                            ],
                        }
                    ]
                }
            )
        )
        with patch("preview_media._audio_template", return_value=self.template):
            rows = clips_for(self.pack, self.target)
        self.assertEqual([r.status for r in rows], ["缺文件", "格式异常", "格式异常", "沿用原声"])
        for row in rows:
            with self.assertRaises(ValueError):
                VoicePlayer().play(row, 0)

    def test_media_is_local(self):
        with self.assertRaises(ValueError):
            inside(self.pack, "../different-package/file.png")
        self.pack.state["visual_slots"] = {"portrait_small": "../outside.png"}
        with self.assertRaises(ValueError):
            get_visuals(self.pack)
