"""Operator configuration projection and private CI evidence boundaries."""
import importlib.machinery
import importlib.util
import json
from pathlib import Path
import tempfile
import unittest

ROOT = Path(__file__).resolve().parents[1]
loader = importlib.machinery.SourceFileLoader("pr_repair_cli", str(ROOT / "bin/github-pr-repair"))
spec = importlib.util.spec_from_loader(loader.name, loader)
cli = importlib.util.module_from_spec(spec)
loader.exec_module(cli)


class ConfigurationTests(unittest.TestCase):
    def test_actual_configmap_projection_is_readable(self):
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            revision = root / "..2026_revision"
            revision.mkdir()
            (revision / "config.json").write_bytes((ROOT / "deployments/pr-repair/config.example.json").read_bytes())
            (root / "..data").symlink_to(revision.name)
            (root / "config.json").symlink_to("..data/config.json")
            policy, _ = cli.configuration(root / "config.json")
            self.assertFalse(policy["apply"])

    def test_large_configuration_rejected(self):
        with tempfile.TemporaryDirectory() as temporary:
            path = Path(temporary) / "config.json"
            path.write_bytes(b" " * (2 * 1024 * 1024 + 1))
            with self.assertRaises(ValueError):
                cli.configuration(path)

    def test_private_image_credentials_are_explicit_names_only(self):
        with tempfile.TemporaryDirectory() as temporary:
            path = Path(temporary) / "config.json"
            config = json.loads((ROOT / "deployments/pr-repair/config.example.json").read_bytes())
            for names in (["registry-pull"], [], ["bad/name"], ["same", "same"], "registry-pull"):
                config["runtime"]["worker_image_pull_secrets"] = names
                path.write_text(json.dumps(config))
                with self.subTest(names=names):
                    if names in (["registry-pull"], []):
                        self.assertEqual(cli.configuration(path)[1]["worker_image_pull_secrets"], names)
                    else:
                        with self.assertRaises(ValueError):
                            cli.configuration(path)

    def test_secondary_secret_redaction_preserves_failure_evidence(self):
        fake = "ghp_" + "X" * 36
        text = f"AssertionError: 2 != 3\nAuthorization: Bearer {fake}\nhttps://user:password@example.invalid/log\n{fake}"
        safe = cli.redact_log(text)
        self.assertIn("AssertionError: 2 != 3", safe)
        self.assertNotIn(fake, safe)
        self.assertNotIn("password", safe)
        self.assertIn("[REDACTED]", safe)


if __name__ == "__main__":
    unittest.main()
