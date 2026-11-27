import hashlib
import json
import tempfile
import unittest
from pathlib import Path

from locations import temp_root
from texthook import CallbackStream, local_components


class StandaloneHookTest(unittest.TestCase):
    def setUp(self):
        self.events = []
        self.stream = CallbackStream(
            0xABCD,
            {"name": "PONScripter2", "ctx": "377AE", "ctx2": "0"},
            "v",
            [
                "I finished first on the floor.",
                "The next sentence.",
                "Since before I can remember, I existed with that sound...",
                '"Wait. You\'re dressed like that again!"',
                '"Onee-chan!"',
            ],
            self.events.append,
        )

    def frame(self, text, pid="ABCD", ctx="377AE"):
        return self.stream.push(f"[#4|4:{pid}:469460:{ctx}:0:PONScripter2:HB4@469460] {text}\r\n".encode("utf-16-le"))

    def test_normalizes_real_ligatures_and_preserves_wire(self):
        row = self.frame("I \ufb01nished \ufb01rst on the \ufb02oor.")
        self.assertEqual(row["text"], "I finished first on the floor.")
        self.assertEqual(row["pid"], 0xABCD)
        event = self.events[-1]
        self.assertIn("U+FB01", event["codepoints"])
        self.assertIn("01fb", event["wire_hex"])
        self.assertEqual(event["capture_point"], "luna_host_cli_stdout_bytes")
        self.assertEqual(event["capture_point_label"], "CLI 输出字节")
        self.assertEqual(event["upstream_missing_char_status"], "undetermined")
        self.assertIsNone(self.frame("I finished first on the floor."))

    def test_fail_closed_and_verify_boundaries(self):
        self.assertIsNone(self.frame("I finished first on the floor.", pid="ABCE"))
        self.assertIsNone(self.frame("I finished first on the floor.", ctx="377AF"))
        self.assertIsNone(self.frame("I fnished frst on the foor."))
        self.assertEqual(self.events[-1]["decoded"], "I fnished frst on the foor.")
        self.assertEqual(self.events[-1]["upstream_missing_char_status"], "undetermined")
        self.assertIsNone(self.frame("The next "))
        self.assertEqual(self.frame("sentence.")["text"], "The next sentence.")
        self.assertIsNone(self.frame("a partial prefix"))
        self.assertEqual(self.frame("I finished first on the floor.")["text"], "I finished first on the floor.")

    def test_accepts_ponscripter_punctuation_and_strips_footnote_controls(self):
        row1 = self.frame("Since before I can remember, I existed with that sound.")
        self.assertEqual(row1["text"], "Since before I can remember, I existed with that sound.")
        row2 = self.frame("`Wait. You're dressed like that again!'")
        self.assertEqual(row2["text"], "`Wait. You're dressed like that again!'")
        row3 = self.frame("`Onee-chan!'\x19*\x17\x19* \x1f\x12(O)nee-chan/san\x12 - big sister\x1f")
        self.assertEqual(row3["text"], "`Onee-chan!'")

    def test_local_components_prefers_packaged_then_root_and_guides_repair(self):
        with tempfile.TemporaryDirectory(dir=temp_root()) as tmp:
            base = Path(tmp)
            pkg = base / "install"
            root = base / "root"
            pkg.mkdir()
            root.mkdir()
            payloads = {
                "LunaHostCLI32.exe": b"cli32",
                "LunaHook32.dll": b"hook32",
                "LunaHost32.dll": b"host32",
            }
            manifest = {
                "files": [
                    {"path": f"luna_builds/{name}", "sha256": hashlib.sha256(data).hexdigest()}
                    for name, data in payloads.items()
                ]
            }
            (pkg / "LunaHook-manifest.json").write_text(json.dumps(manifest), encoding="utf-8")

            with self.assertRaises(FileNotFoundError) as missing_exc:
                local_components(pkg, 32, root=root)
            self.assertIn("LunaHostCLI32.exe", str(missing_exc.exception))
            self.assertIn("重新运行 EnglishQuest 安装包修复", str(missing_exc.exception))

            root_dir = root / "components/lunahook/luna_builds"
            root_dir.mkdir(parents=True)
            for name, data in payloads.items():
                (root_dir / name).write_bytes(data)
            self.assertEqual(local_components(pkg, 32, root=root), root_dir)

            pkg_dir = pkg / "components/lunahook/luna_builds"
            pkg_dir.mkdir(parents=True)
            for name, data in payloads.items():
                (pkg_dir / name).write_bytes(data)
            self.assertEqual(local_components(pkg, 32, root=root), pkg_dir)
