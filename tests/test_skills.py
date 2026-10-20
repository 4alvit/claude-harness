"""Filesystem and format boundaries for explicit workflow instruction loading."""
import importlib.util
import hashlib
from pathlib import Path
import tempfile
import sys
import unittest

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "lib"))

spec = importlib.util.spec_from_file_location("harness_skills", Path(__file__).resolve().parents[1] / "lib/skills.py")
skills = importlib.util.module_from_spec(spec)
spec.loader.exec_module(skills)


class SkillLoadingTests(unittest.TestCase):
    def setUp(self):
        self.temporary = tempfile.TemporaryDirectory()
        self.root = Path(self.temporary.name) / "skills"
        self.root.mkdir()

    def tearDown(self):
        self.temporary.cleanup()

    def write(self, name="sample", raw=None):
        folder = self.root / name
        folder.mkdir(exist_ok=True)
        path = folder / "SKILL.md"
        path.write_bytes(raw if raw is not None else f"---\nname: {name}\ndescription: An explicit workflow.\n---\n\nUse the authorized tools.\n".encode())
        return path

    def test_valid_utf8_quoted_strings_and_exact_raw_hash(self):
        raw = b'---\r\nname: sample\r\ndescription: "Handle text: verify it."\r\n---\r\n\r\n' + "Preserve café and α.\r\n".encode()
        self.write(raw=raw)
        loaded = skills.load_selected(self.root, ["sample"])
        self.assertEqual(loaded[0]["description"], "Handle text: verify it.")
        self.assertEqual(loaded[0]["sha256"], hashlib.sha256(raw).hexdigest())
        self.assertEqual(loaded[0]["bytes"], len(raw))
        self.assertIn("café", loaded[0]["body"])
        self.assertEqual(skills.yaml_string("'A user''s workflow'"), "A user's workflow")

    def test_paths_and_unsafe_names_rejected(self):
        for name in ["../sample", "/tmp/sample", "a/b", "a\\b", ".", "..", "Sample", "bad_name", "-bad", "bad--name", "x" * 64]:
            with self.subTest(name=name), self.assertRaises(ValueError):
                skills.load_selected(self.root, [name])

    def test_symlinked_file_directory_and_root_rejected(self):
        path = self.write()
        target = path.with_name("original.md")
        path.rename(target)
        path.symlink_to(target)
        with self.assertRaises(ValueError):
            skills.load_selected(self.root, ["sample"])
        path.unlink()
        target.rename(path)
        (self.root / "alias").symlink_to(path.parent, target_is_directory=True)
        with self.assertRaises(ValueError):
            skills.load_selected(self.root, ["alias"])
        with self.assertRaises(ValueError):
            skills.list_available(self.root)
        other = self.root.with_name("linked-skills")
        other.symlink_to(self.root, target_is_directory=True)
        with self.assertRaises(ValueError):
            skills.load_selected(other, ["sample"])
        with self.assertRaises(ValueError):
            skills.list_available(other)

    def test_non_regular_skill_rejected(self):
        path = self.write()
        path.unlink()
        path.mkdir()
        with self.assertRaises((ValueError, OSError)):
            skills.load_selected(self.root, ["sample"])

    def test_reject_invalid_frontmatter_and_utf8(self):
        invalid = [
            b"no frontmatter", b"---\nname: sample\n", b"---\nname: sample\n---\nbody",
            b"---\nname: other\ndescription: Fine\n---\nbody",
            b"---\nname: sample\ndescription: Fine\nname: sample\n---\nbody",
            b"---\nname: sample\ndescription: [not, text]\n---\nbody",
            b"---\nname: sample\ndescription: true\n---\nbody",
            b"---\nname: sample\ndescription: YES\n---\nbody",
            b"---\nname: sample\ndescription: .nan\n---\nbody",
            b"---\nname: sample\ndescription: 0xFF\n---\nbody",
            b"---\nname: sample\ndescription: 123\n---\nbody",
            b"---\nname: sample\ndescription: |\n  multiline\n---\nbody",
            b"---\nname: sample\ndescription: Fine\nextra: ignored\n---\nbody",
            b'---\nname: sample\ndescription: "embedded\\nnewline"\n---\nbody',
            b"---\nname: sample\ndescription: Fine\n---\n",
            b"---\nname: sample\ndescription: Fine\n---\n\xff",
        ]
        for raw in invalid:
            with self.subTest(raw=raw):
                self.write(raw=raw)
                with self.assertRaises(ValueError):
                    skills.load_selected(self.root, ["sample"])

    def test_duplicate_and_more_than_eight_selections_rejected(self):
        self.write()
        for names in [["sample", "sample"], [f"sample-{index}" for index in range(9)]]:
            with self.subTest(names=names), self.assertRaises(ValueError):
                skills.load_selected(self.root, names)

    def test_combined_utf8_byte_limit_and_exact_boundary(self):
        base = self.write().read_bytes()
        self.write(raw=base + b"x" * (skills.MAX_BYTES - len(base)))
        self.assertEqual(skills.load_selected(self.root, ["sample"])[0]["bytes"], skills.MAX_BYTES)
        self.write(raw=base + b"x" * (skills.MAX_BYTES - len(base) + 1))
        with self.assertRaises(ValueError):
            skills.load_selected(self.root, ["sample"])
        self.write(raw=base + "é".encode() * 20000)
        self.write("second", b"---\nname: second\ndescription: Another workflow.\n---\n" + b"x" * 30000)
        with self.assertRaises(ValueError):
            skills.load_selected(self.root, ["sample", "second"])

    def test_missing_catalog_empty_and_metadata_excludes_instruction_bodies(self):
        self.assertEqual(skills.list_available(self.root / "missing"), [])
        self.assertEqual(skills.load_selected(self.root / "missing", []), [])
        self.write()
        loaded = skills.load_selected(self.root, ["sample"])
        self.assertNotIn("body", skills.metadata(loaded)[0])
        self.assertEqual(skills.list_available(self.root), [{
            "name": "sample", "description": "An explicit workflow.",
            "bytes": loaded[0]["bytes"], "sha256": loaded[0]["sha256"],
            "standalone_context_utf8_bytes": len(skills.context(loaded).encode("utf-8")),
        }])

    def test_discovery_measures_utf8_context_without_disclosing_body(self):
        raw = b'---\nname: sample\ndescription: Small workflow.\n---\n' + 'Private body: café, α and 日本語.\n'.encode()
        self.write(raw=raw)
        page = skills.discover(self.root, query="small", limit=1)
        entry = page["skills"][0]
        self.assertEqual(entry["bytes"], len(raw))
        self.assertEqual(entry["sha256"], hashlib.sha256(raw).hexdigest())
        self.assertEqual(entry["standalone_context_utf8_bytes"],
                         len(skills.context(skills.load_selected(self.root, ["sample"])).encode("utf-8")))
        self.assertNotIn("Private body", str(page))
        self.assertNotIn("path", entry)
        self.assertFalse(page["automatically_injected"])
        self.write(raw=raw + b'Changed.\n')
        newer = skills.discover(self.root)["skills"][0]
        self.assertNotEqual(entry["sha256"], newer["sha256"])
        self.assertEqual(newer["standalone_context_utf8_bytes"] - entry["standalone_context_utf8_bytes"], 9)


if __name__ == "__main__":
    unittest.main()
