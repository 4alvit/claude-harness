"""Offline visual identity revisions and source-bound SVG verification."""
from concurrent.futures import ThreadPoolExecutor
import contextlib
import io
import json
from pathlib import Path
import sys
import tempfile
import unittest
from unittest import mock

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
from lib import visual_assets as visual


class VisualAssetTests(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name).resolve()
        self.svg = self.root / "card.svg"
        self.text = "Energy · Энергия · Énergie · Energía · Energie"
        self.svg.write_text(self.content(), encoding="utf-8")
        self.checks = {"width": 640, "height": 360, "text": [self.text],
                       "colors": ["#ffffff", "#102030"], "fonts": ["Noto Sans"]}
        visual.initialize(self.root)
        visual.approve(self.root, "palette", {"background": "#FFFFFF", "foreground": "#102030"}, 0, "fixture operator")
        visual.approve(self.root, "typography", {"body": "Noto Sans"}, 0, "fixture operator")

    def content(self):
        return ('<svg xmlns="http://www.w3.org/2000/svg" width="640" height="360" viewBox="0 0 640 360">'
                '<title>Example card</title><rect width="640" height="360" fill="#ffffff"/>'
                '<text x="20" y="50" fill="#102030" font-family="Noto Sans" font-size="24">'
                + self.text + '</text></svg>')

    def register(self, identifier="card", dependencies=None, **kwargs):
        return visual.register(self.root, identifier, "card.svg", dependencies or ["palette", "typography"], self.checks, **kwargs)

    def artifact(self, identifier="card"):
        return visual.status(self.root)["artifacts"][identifier]

    def test_explicit_registration_and_source_checks_do_not_claim_visual_acceptance(self):
        self.register()
        self.assertEqual(self.artifact()["status"], "unverified")
        report = visual.verify(self.root, "card")
        self.assertTrue(report["structural_passed"])
        self.assertEqual(report["observed"]["text"], [self.text])
        self.assertEqual(report["visual_review"], "required")
        self.assertNotIn("accepted", report)
        self.assertEqual(self.artifact()["status"], "current")
        self.assertEqual(report["sha256"], visual.digest(self.svg.read_bytes()))

    def test_only_declared_dependents_become_stale_and_reversion_does_not_revive(self):
        self.register()
        self.register("typography-only", ["typography"])
        visual.verify(self.root, "card")
        visual.verify(self.root, "typography-only")
        visual.approve(self.root, "palette", {"background": "#ffffff", "foreground": "#112233"}, 1, "fixture operator")
        self.assertEqual(self.artifact()["status"], "stale")
        self.assertEqual(self.artifact()["stale_dependencies"], ["palette"])
        self.assertEqual(self.artifact("typography-only")["status"], "current")
        visual.approve(self.root, "palette", {"background": "#ffffff", "foreground": "#102030"}, 2, "fixture operator")
        self.assertEqual(self.artifact()["status"], "stale")

    def test_identical_approval_is_noop_and_stale_revision_rejected(self):
        old = visual.status(self.root)["slots"]["palette"]
        old.pop("source_current")
        result = visual.approve(self.root, "palette", {"foreground": "#102030", "background": "#ffffff"}, 1, "second operator")
        self.assertEqual(result, old)
        with self.assertRaisesRegex(ValueError, "revision changed"):
            visual.approve(self.root, "palette", result["value"], 0, "fixture operator")

    def test_changed_artifact_keeps_original_receipt_until_explicit_registration(self):
        self.register()
        receipt = visual.verify(self.root, "card")
        self.svg.write_text(self.content().replace('x="20"', 'x="30"'), encoding="utf-8")
        item = self.artifact()
        self.assertEqual(item["status"], "changed")
        self.assertEqual(item["verification"], receipt)
        self.assertEqual(item["sha256"], receipt["sha256"])
        self.assertFalse(visual.verify(self.root, "card")["structural_passed"])
        with self.assertRaisesRegex(ValueError, "revision changed"):
            self.register()
        self.register(expected_revision=1)
        self.assertEqual(self.artifact()["status"], "unverified")
        self.assertTrue(visual.verify(self.root, "card")["structural_passed"])

    def test_changed_logo_requires_new_approval(self):
        logo = self.root / "logo.svg"
        logo.write_text(self.content(), encoding="utf-8")
        visual.approve(self.root, "logo", {"path": "logo.svg"}, 0, "fixture operator")
        self.register(dependencies=["logo"])
        logo.write_text(self.content() + "\n", encoding="utf-8")
        self.assertEqual(self.artifact()["status"], "stale")
        self.assertFalse(visual.status(self.root)["slots"]["logo"]["source_current"])
        with self.assertRaisesRegex(ValueError, "source changed"):
            self.register(expected_revision=1, dependencies=["logo"])
        visual.approve(self.root, "logo", {"path": "logo.svg"}, 1, "fixture operator")
        self.register(expected_revision=1, dependencies=["logo"])

    def test_expected_colors_and_fonts_must_belong_to_approved_slots(self):
        for key, value in (("colors", ["#ff0000"]), ("fonts", ["Other Font"])):
            with self.subTest(key=key), self.assertRaisesRegex(ValueError, "conflict"):
                visual.register(self.root, "card", "card.svg", ["palette", "typography"], {**self.checks, key: value})

    def test_exact_text_is_not_substring_or_title(self):
        variants = [self.content().replace(self.text, self.text + " changed"),
                    self.content().replace("Example card", self.text).replace('font-size="24">' + self.text, 'font-size="24">Other')]
        for changed in variants:
            report = visual.inspect_svg(changed.encode(), self.checks)
            self.assertFalse(report["checks"]["text"])

    def test_split_and_repeated_text_nodes(self):
        changed = self.content().replace(self.text, "Energy · <tspan>Энергия</tspan> · Énergie · Energía · Energie")
        self.assertTrue(visual.inspect_svg(changed.encode(), self.checks)["structural_passed"])
        changed = self.content().replace("</svg>", "<text>" + self.text + "</text></svg>")
        checks = {**self.checks, "text": [self.text, self.text]}
        visual.validate_checks(checks)
        self.assertTrue(visual.inspect_svg(changed.encode(), checks)["structural_passed"])

    def test_mismatch_has_failed_receipt(self):
        self.svg.write_text(self.content().replace('width="640"', 'width="641"'), encoding="utf-8")
        self.register()
        report = visual.verify(self.root, "card")
        self.assertFalse(report["checks"]["width"])
        self.assertEqual(self.artifact()["status"], "failed")

    def test_unsupported_features_and_non_utf8_entities_fail_closed(self):
        variants = [
            '<!DOCTYPE svg [<!ENTITY x "bad">]>' + self.content(),
            '<?xml version="1.0"?>' + self.content(),
            self.content().replace("<title>", "<!-- hidden --> <title>"),
            self.content().replace("</svg>", "<script>alert(1)</script></svg>"),
            self.content().replace("</svg>", '<foreignObject><div>x</div></foreignObject></svg>'),
            self.content().replace('fill="#102030"', 'style="fill:#102030"'),
            self.content().replace('fill="#102030"', 'fill="url(https://example.invalid/image)"'),
            self.content().replace('fill="#102030"', 'fill="red"'),
            self.content().replace('font-size="24"', 'onload="alert(1)"'),
            self.content().replace('font-size="24"', 'href="file:///etc/passwd"'), '<svg>']
        for raw in variants:
            with self.subTest(raw=raw[:80]), self.assertRaises(ValueError):
                visual.inspect_svg(raw.encode(), self.checks)
        for encoding in ("utf-16", "utf-16-le", "utf-32", "utf-32-le"):
            with self.subTest(encoding=encoding), self.assertRaises(ValueError):
                visual.inspect_svg(variants[0].encode(encoding), self.checks)
        self.svg.write_text(variants[3], encoding="utf-8")
        self.register()
        report = visual.verify(self.root, "card")
        self.assertFalse(report["structural_passed"])
        self.assertFalse(report["checks"]["supported_svg"])

    def test_hidden_text_never_claims_render_acceptance(self):
        changed = self.content().replace('x="20"', 'x="-20000" opacity="0"')
        report = visual.inspect_svg(changed.encode(), self.checks)
        self.assertTrue(report["structural_passed"])
        self.assertEqual(report["visual_review"], "required")
        self.assertIn("visibility", report["scope"])

    def test_dimension_and_file_bounds(self):
        for number in (0, -1, float("nan"), float("inf"), True, 10001):
            with self.subTest(number=number), self.assertRaises(ValueError):
                visual.validate_checks({**self.checks, "width": number})
        with self.assertRaises(ValueError):
            visual.inspect_svg(b" " * (visual.MAX_SVG + 1), self.checks)
        self.svg.write_bytes(b"x" * (visual.MAX_SVG + 1))
        with self.assertRaises(ValueError):
            self.register()

    def test_bad_approvals_leave_state_unchanged(self):
        state = self.root / ".state/visual-assets/state.json"
        before = state.read_bytes()
        cases = [("palette", {"primary": "red"}, 1, "operator"),
                 ("typography", {"body": "\nOther"}, 1, "operator"),
                 ("palette", {"primary": "#123456"}, 1, ""),
                 ("unknown", {"x": "y"}, 0, "operator"),
                 ("logo", {"path": "../outside"}, 0, "operator")]
        for args in cases:
            with self.subTest(args=args), self.assertRaises(ValueError):
                visual.approve(self.root, *args)
        self.assertEqual(before, state.read_bytes())

    def test_paths_and_symlinks_rejected(self):
        (self.root / "linked.svg").symlink_to(self.svg)
        (self.root / "linked-dir").symlink_to(self.root, target_is_directory=True)
        paths = ("../card.svg", str(self.svg), "./card.svg", "linked.svg", "linked-dir/card.svg", ".state/visual-assets/state.json")
        for path in paths:
            with self.subTest(path=path), self.assertRaises((ValueError, OSError)):
                visual.register(self.root, "card", path, ["palette"], self.checks)
        with self.assertRaises(OSError):
            visual.status(self.root / "linked-dir")
        for name in ("state.json", "lock"):
            path = self.root / ".state/visual-assets" / name
            original = path.read_bytes()
            path.unlink()
            path.symlink_to(self.svg)
            with self.subTest(name=name), self.assertRaises(OSError):
                visual.status(self.root)
            path.unlink()
            path.write_bytes(original)

    def test_atomic_failure_preserves_state_and_removes_stage(self):
        path = self.root / ".state/visual-assets/state.json"
        before = path.read_bytes()
        with mock.patch.object(visual.os, "replace", side_effect=OSError("fixture failure")):
            with self.assertRaises(OSError):
                visual.approve(self.root, "palette", {"primary": "#123456"}, 1, "operator")
        self.assertEqual(path.read_bytes(), before)
        self.assertEqual(list(path.parent.glob(".stage-*")), [])
        self.assertEqual(path.stat().st_mode & 0o777, 0o600)

    def test_concurrent_approvals_reject_lost_update(self):
        def change(color):
            try:
                visual.approve(self.root, "palette", {"primary": color}, 1, "operator")
                return "updated"
            except ValueError:
                return "conflict"
        with ThreadPoolExecutor(max_workers=2) as pool:
            results = list(pool.map(change, ("#111111", "#222222")))
        self.assertEqual(sorted(results), ["conflict", "updated"])
        self.assertEqual(visual.status(self.root)["slots"]["palette"]["revision"], 2)

    def test_missing_asset_retains_receipt(self):
        self.register()
        original = visual.verify(self.root, "card")
        self.svg.unlink()
        self.assertEqual(self.artifact()["status"], "changed")
        self.assertEqual(self.artifact()["verification"], original)

    def test_duplicate_json_keys_and_nonfinite_values_rejected(self):
        for raw in (b'{"width": 1, "width": 2}', b'{"width": NaN}'):
            with self.assertRaises(ValueError):
                visual._json(raw)

    def test_corrupt_slot_or_receipt_cannot_be_reported_current(self):
        self.register()
        visual.verify(self.root, "card")
        path = self.root / ".state/visual-assets/state.json"
        original = path.read_bytes()
        state = json.loads(original)
        state["slots"]["palette"]["value"]["foreground"] = "#badbad"
        path.write_text(json.dumps(state))
        with self.assertRaisesRegex(ValueError, "identity slot"):
            visual.status(self.root)
        state = json.loads(original)
        state["artifacts"]["card"]["verification"]["sha256"] = "0" * 64
        path.write_text(json.dumps(state))
        with self.assertRaisesRegex(ValueError, "receipt"):
            visual.status(self.root)
        state = json.loads(original)
        state["schema"] = True
        path.write_text(json.dumps(state))
        with self.assertRaisesRegex(ValueError, "schema"):
            visual.status(self.root)

    def test_identity_key_named_path_does_not_trigger_logo_resolution(self):
        visual.approve(self.root, "palette", {"path": "#123456"}, 1, "operator")
        self.assertTrue(visual.status(self.root)["slots"]["palette"]["source_current"])

    def test_cli_reads_scoped_input_and_reports_failure_exit(self):
        (self.root / "checks.json").write_text(json.dumps(self.checks), encoding="utf-8")
        with contextlib.redirect_stdout(io.StringIO()) as output:
            code = visual.main(["--project", str(self.root), "register", "--id", "cli", "--path", "card.svg", "--depends", "palette", "typography", "--checks-file", "checks.json"])
        self.assertEqual(code, 0, output.getvalue())
        self.svg.write_text(self.content() + "\n")
        with contextlib.redirect_stdout(io.StringIO()) as output:
            code = visual.main(["--project", str(self.root), "verify", "--id", "cli"])
        self.assertEqual(code, 2)
        self.assertFalse(json.loads(output.getvalue())["structural_passed"])


if __name__ == "__main__":
    unittest.main()
