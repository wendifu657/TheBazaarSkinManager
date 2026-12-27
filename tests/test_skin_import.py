import json
import tempfile
import unittest
from pathlib import Path

from manager_v2 import describe, skin_names
from mod_studio_core import StudioWorkspace, validate_imported_pack, validate_pack
from PIL import Image


class SlotNames(unittest.TestCase):
    def test_catalog(self):
        names = skin_names()
        self.assertEqual(len(names), 176)
        self.assertEqual(len(set(map(describe, names))), len(names))
        self.assertEqual(sum(v == "默认皮肤" for v in names.values()), 8)
        self.assertEqual(describe("Vanessa|Skin_VAN_15/A"), "海盗 · 休憩片刻瓦内莎")
        self.assertEqual(describe("Dooley|Skin_DOO_01/A"), "机器人 · 默认皮肤")
        self.assertTrue(all("<br" not in v for v in names.values()))
        self.assertEqual(describe("Unknown|Skin_NEW_99/Y"), "Unknown · 99/Y")


class ImportResourceMetadata(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        pack = StudioWorkspace.create(
            "local.test",
            root=Path(temp.name),
            hero="Karnok",
            skin="Skin_KAR_01/A",
            skin_name_contains="KAR_01a",
        )
        pack.import_pil_image("hero_select", Image.new("RGBA", (512, 512), "teal"))
        self.root = pack.build_pack()
        self.path = self.root / "mod.json"
        self.initial = json.loads(self.path.read_text("utf8"))
        self.pack = json.loads(self.path.read_text("utf8"))
        self.resource = self.pack["visual_replacements"][0]["deployment"]
        self.resource["unity_version"] = "6000.3.11f1"
        self.resource["supported_original_sha256"] = self.resource[
            "supported_original_sha256"
        ][:1]

    def write(self):
        self.path.write_text(json.dumps(self.pack), "utf8")

    def test_one_current_format(self):
        self.write()
        self.assertTrue(validate_pack(self.root))
        self.assertEqual(validate_imported_pack(self.root), [])
        self.assertEqual(json.loads(self.path.read_text("utf8")), self.initial)
        self.assertEqual(validate_pack(self.root), [])
        self.assertEqual(validate_imported_pack(self.root), [])

    def test_foreign_destination_rejected(self):
        self.resource["target"] = "other.bundle"
        self.write()
        self.assertTrue(validate_imported_pack(self.root))

    def test_unknown_hash_rejected(self):
        self.resource["supported_original_sha256"] = ["f" * 64]
        self.write()
        self.assertTrue(validate_imported_pack(self.root))

    def test_asset_digest_still_checked(self):
        self.write()
        (self.root / "assets/hero_select.png").write_bytes(b"bad")
        self.assertTrue(
            any("hash mismatch" in e for e in validate_imported_pack(self.root))
        )
