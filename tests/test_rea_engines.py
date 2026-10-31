"""Local REA provider configuration helper tests; no engines are launched."""
from __future__ import annotations

import importlib.util
from importlib.machinery import SourceFileLoader
import json
from pathlib import Path
import shutil
import stat
import sys
import tempfile
import unittest
from unittest import mock

ROOT = Path(__file__).resolve().parents[1]
LOADER = SourceFileLoader("rea_engines", str(ROOT / "bin" / "rea-engines"))
SPEC = importlib.util.spec_from_loader("rea_engines", LOADER)
rea_engines = importlib.util.module_from_spec(SPEC)
assert SPEC.loader is not None
SPEC.loader.exec_module(rea_engines)


class ReaEnginesTests(unittest.TestCase):
    def setUp(self):
        temporary = tempfile.TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        self.root = Path(temporary.name).resolve()
        (self.root / "reverse").mkdir()
        shutil.copy2(ROOT / "reverse" / "extended-contract.json",
                     self.root / "reverse" / "extended-contract.json")

    def test_configure_preserves_execution_policy_and_writes_private_file(self):
        state = self.root / ".state"
        state.mkdir(mode=0o700)
        config_path = state / "rea-extended.json"
        config_path.write_text(json.dumps({"allowed_tools": [], "timeout_seconds": 90,
                                           "env": {"JAVA_HOME": "/jdk/old"}}))
        executable = self.root / "kuna"
        executable.write_text("#!/bin/sh\nexit 0\n")
        executable.chmod(0o700)
        node = self.root / "node"
        node.write_text("#!/bin/sh\nexit 0\n")
        node.chmod(0o700)
        args = rea_engines.parser().parse_args(["configure", "--node-path", str(node),
                                                "--kuna-command", str(executable), "--kuna-jobs", "1"])

        result = rea_engines.configure(args, root=self.root)
        saved = json.loads(config_path.read_text())
        self.assertEqual(saved["allowed_tools"], [])
        self.assertEqual(saved["timeout_seconds"], 90)
        self.assertEqual(saved["env"]["JAVA_HOME"], "/jdk/old")
        self.assertEqual(saved["env"]["REA_NODE_PATH"], str(node))
        self.assertEqual(saved["env"]["REA_KUNA_COMMAND"], str(executable))
        self.assertEqual(saved["env"]["REA_KUNA_JOBS"], "1")
        self.assertEqual(config_path.stat().st_mode & 0o777, 0o600)
        self.assertEqual(result["env"]["REA_KUNA_JOBS"], "1")

    def test_configure_validates_install_shapes_without_launching_engine(self):
        ghidra = self.root / "ghidra"
        (ghidra / "support").mkdir(parents=True)
        (ghidra / "support" / "analyzeHeadless").write_text("")
        jdk = self.root / "jdk"
        (jdk / "bin").mkdir(parents=True)
        (jdk / "bin" / "java").write_text("")
        hopper = self.root / "hopper"
        hopper.write_text("")
        hopper.chmod(0o700)
        ida_config = self.root / "ida.json"
        ida_config.write_text(json.dumps({"mode": "headless", "command": "local-ida-mcp",
                                          "args": [], "env": {"TOKEN": "private-marker"}}))
        ida_config.chmod(0o600)
        kuna = self.root / "kuna"
        kuna.write_text("#!/bin/sh\nexit 0\n")
        kuna.chmod(0o700)
        cache = self.root / "cache"
        args = rea_engines.parser().parse_args([
            "configure", "--ghidra-dir", str(ghidra), "--java-home", str(jdk),
            "--hopper-launcher", str(hopper), "--ida-config", str(ida_config),
            "--kuna-command", str(kuna), "--kuna-cache-dir", str(cache),
        ])
        config = rea_engines.configure(args, root=self.root)
        self.assertEqual(config["env"]["GHIDRA_INSTALL_DIR"], str(ghidra))
        self.assertEqual(config["env"]["JAVA_HOME"], str(jdk))
        self.assertEqual(config["env"]["HOPPER_LAUNCHER_PATH"], str(hopper))
        self.assertEqual(config["env"]["REA_IDA_MCP_CONFIG"], str(ida_config))
        self.assertEqual(config["env"]["REA_KUNA_COMMAND"], str(kuna))
        self.assertTrue(cache.is_dir())
        self.assertEqual(cache.stat().st_mode & 0o777, 0o700)

    def test_existing_public_kuna_cache_is_rejected_without_chmod_or_config_write(self):
        cache = self.root / "shared-cache"
        cache.mkdir(mode=0o755)
        cache.chmod(0o755)
        args = rea_engines.parser().parse_args(["configure", "--kuna-cache-dir", str(cache)])
        with self.assertRaisesRegex(ValueError, "owner-private"):
            rea_engines.configure(args, root=self.root)
        self.assertEqual(cache.stat().st_mode & 0o777, 0o755)
        self.assertFalse((self.root / ".state" / "rea-extended.json").exists())

    def test_kuna_cache_under_nonsticky_shared_parent_is_rejected(self):
        shared = self.root / "shared"
        shared.mkdir(mode=0o700)
        shared.chmod(0o777)
        cache = shared / "cache"
        cache.mkdir(mode=0o700)
        executable = self.root / "kuna"
        executable.write_text("#!/bin/sh\nexit 0\n")
        executable.chmod(0o700)
        args = rea_engines.parser().parse_args([
            "configure", "--kuna-command", str(executable), "--kuna-cache-dir", str(cache),
        ])
        with self.assertRaisesRegex(ValueError, "parent directories"):
            rea_engines.configure(args, root=self.root)
        self.assertFalse((self.root / ".state" / "rea-extended.json").exists())

    def test_configure_refuses_invalid_or_missing_paths_and_private_ida_registration(self):
        ida_config = self.root / "ida.json"
        ida_config.write_text('{"mode":"headless","command":"x","args":[],"env":{}}')
        ida_config.chmod(0o644)
        cases = [
            ["configure", "--ghidra-dir", str(self.root / "missing")],
            ["configure", "--java-home", str(self.root)],
            ["configure", "--node-path", str(self.root / "missing")],
            ["configure", "--hopper-launcher", str(self.root / "missing")],
            ["configure", "--ida-config", str(ida_config)],
            ["configure", "--kuna-command", str(self.root / "missing")],
        ]
        for argv in cases:
            with self.subTest(argv=argv), self.assertRaises((ValueError, OSError)):
                args = rea_engines.parser().parse_args(argv)
                rea_engines.configure(args, root=self.root)
        self.assertFalse((self.root / ".state" / "rea-extended.json").exists())

    def test_settings_summary_never_contains_ida_registration_contents(self):
        secret = "private-marker"
        ida_config = self.root / "ida.json"
        ida_config.write_text(json.dumps({"type": "http", "url": "http://127.0.0.1:8765/mcp",
                                          "headers": {"Authorization": secret}}))
        ida_config.chmod(stat.S_IRUSR | stat.S_IWUSR)
        args = rea_engines.parser().parse_args(["configure", "--ida-config", str(ida_config)])
        config = rea_engines.configure(args, root=self.root)
        summary = json.dumps({"configured_setting_names": sorted(config["env"])})
        self.assertNotIn(secret, summary)

    def test_configure_exposes_documented_ghidra_overrides_and_checks_dependency(self):
        ghidra = self.root / "ghidra"
        (ghidra / "support").mkdir(parents=True)
        (ghidra / "support" / "analyzeHeadless").write_text("")
        jdk = self.root / "jdk"
        (jdk / "bin").mkdir(parents=True)
        (jdk / "bin" / "java").write_text("")
        seed = self.root / "seed.json"
        seed.write_text("{}")
        native_aot = self.root / "extension.jar"
        native_aot.write_bytes(b"jar")
        args = rea_engines.parser().parse_args([
            "configure", "--ghidra-dir", str(ghidra), "--java-home", str(jdk),
            "--ghidra-language-id", "AARCH64:LE:64:default",
            "--ghidra-compiler-spec-id", "default",
            "--ghidra-seed-file", str(seed), "--ghidra-nativeaot-jar", str(native_aot),
        ])
        config = rea_engines.configure(args, root=self.root)
        self.assertEqual(config["env"]["REA_GHIDRA_LANGUAGE_ID"], "AARCH64:LE:64:default")
        self.assertEqual(config["env"]["REA_GHIDRA_COMPILER_SPEC_ID"], "default")
        self.assertEqual(config["env"]["REA_GHIDRA_SEED_FILE"], str(seed))
        self.assertEqual(config["env"]["REA_GHIDRA_NATIVEAOT_JAR"], str(native_aot))

    def test_hopper_summary_aggregates_all_provider_checks(self):
        report = {
            "identity": {"cli_package_version": "6.8.0"},
            "providerInspections": [
                {"id": "ghidra", "configured": True, "available": True, "checks": []},
                {"id": "ida", "configured": True, "available": True, "checks": []},
                {"id": "kuna", "configured": True, "available": True,
                 "providerVersion": "1.833", "checks": []},
            ],
            "scope_checks": [
                {"name": "node", "ok": True, "classification": "healthy"},
                {"name": "host", "ok": True, "classification": "healthy"},
                {"name": "hopper", "ok": True, "classification": "healthy"},
                {"name": "hopper-version", "ok": True, "classification": "healthy"},
                {"name": "hopper-demo-runtime", "ok": False, "classification": "missing_dependency"},
            ],
        }
        summary = rea_engines.summarize_doctor(report, {"HOPPER_LAUNCHER_PATH": "/safe/hopper"})
        hopper = next(item for item in summary["providers"] if item["id"] == "hopper")
        self.assertTrue(hopper["configured"])
        self.assertFalse(hopper["available"])
        self.assertEqual(hopper["failed_checks"], ["missing_dependency"])
        self.assertFalse(summary["ready"])
        self.assertNotIn("/safe/hopper", json.dumps(summary))

    def test_hopper_summary_requires_host_check_and_reports_ready_when_all_checks_pass(self):
        inspections = [
            {"id": provider, "configured": True, "available": True,
             **({"providerVersion": "1.833"} if provider == "kuna" else {}), "checks": []}
            for provider in ("ghidra", "ida", "kuna")
        ]
        report = {
            "identity": {"cli_package_version": "6.8.0"},
            "providerInspections": inspections,
            "scope_checks": [
                {"name": "node", "ok": True, "classification": "healthy"},
                {"name": "host", "ok": True, "classification": "healthy"},
                {"name": "hopper", "ok": True, "classification": "healthy"},
                {"name": "hopper-version", "ok": True, "classification": "healthy"},
                {"name": "hopper-demo-runtime", "ok": True, "classification": "healthy"},
            ],
        }
        with mock.patch.object(rea_engines.platform, "system", return_value="Linux"):
            summary = rea_engines.summarize_doctor(report, {"HOPPER_LAUNCHER_PATH": "/safe/hopper"})
            self.assertTrue(summary["ready"])
            hopper = next(item for item in summary["providers"] if item["id"] == "hopper")
            self.assertTrue(hopper["available"])
            report["scope_checks"][0]["ok"] = False
            report["scope_checks"][0]["classification"] = "host_not_ready"
            summary = rea_engines.summarize_doctor(report, {"HOPPER_LAUNCHER_PATH": "/safe/hopper"})
            self.assertFalse(summary["ready"])
            hopper = next(item for item in summary["providers"] if item["id"] == "hopper")
            self.assertFalse(hopper["available"])
            self.assertEqual(hopper["failed_checks"], ["host_not_ready"])
            report["scope_checks"][0]["ok"] = True
            report["scope_checks"][0]["classification"] = "healthy"
            report["scope_checks"] = [check for check in report["scope_checks"] if check["name"] != "host"]
            summary = rea_engines.summarize_doctor(report, {"HOPPER_LAUNCHER_PATH": "/safe/hopper"})
            self.assertFalse(summary["ready"])
            hopper = next(item for item in summary["providers"] if item["id"] == "hopper")
            self.assertEqual(hopper["failed_checks"], ["check_not_reported"])

    def test_unverified_kuna_version_is_reported_and_keeps_matrix_not_ready(self):
        report = {
            "identity": {"cli_package_version": "6.8.0"},
            "providerInspections": [
                {"id": provider, "configured": True, "available": True,
                 **({"providerVersion": "1.984"} if provider == "kuna" else {}), "checks": []}
                for provider in ("ghidra", "ida", "kuna")
            ],
            "scope_checks": [
                {"name": name, "ok": True, "classification": "healthy"}
                for name in ("node", "host", "hopper")
            ],
        }
        summary = rea_engines.summarize_doctor(report, {})
        kuna = next(item for item in summary["providers"] if item["id"] == "kuna")
        self.assertEqual(kuna["verification_status"], "version_unverified")
        self.assertFalse(summary["ready"])

    def test_status_environment_excludes_unrelated_tool_commands(self):
        configured = {
            "GHIDRA_INSTALL_DIR": "/safe/ghidra",
            "REA_KUNA_COMMAND": "/safe/kuna",
            "REA_ILSPY_CMD_PATH": "/unexpected/ilspy",
            "REA_ADB_PATH": "/unexpected/adb",
        }
        selected = rea_engines.provider_environment(configured)
        self.assertEqual(selected, {
            "GHIDRA_INSTALL_DIR": "/safe/ghidra",
            "REA_KUNA_COMMAND": "/safe/kuna",
        })

    def test_status_propagates_provider_doctor_process_failure(self):
        with mock.patch.object(rea_engines, "doctor", return_value=(7, {"ready": False})):
            with mock.patch("builtins.print"):
                self.assertEqual(rea_engines.main(["status"]), 7)


if __name__ == "__main__":
    unittest.main()
