"""An optional gateway must not weaken model policy or expose its credential."""
from copy import deepcopy
import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "lib"))
import gateway_policy as gateway


class GatewayPolicyTests(unittest.TestCase):
    def setUp(self):
        self.directory = tempfile.TemporaryDirectory()
        self.addCleanup(self.directory.cleanup)
        self.root = Path(self.directory.name)
        self.root.chmod(0o700)
        self.path = self.root / "gateway.json"
        self.secret_path = self.root / "gateway.key"
        self.secret = "fixture-private-gateway-key"
        self.secret_path.write_text(self.secret + "\n")
        self.secret_path.chmod(0o600)
        self.config = {
            "schema_version": 1, "provider": "omniroute",
            "base_url": "http://127.0.0.1:20138/v1",
            "connection_id": "11111111-1111-4111-8111-111111111111",
            "routes": {alias: gateway.gateway_model(alias) for alias in gateway.REVIEWED_MODELS},
            "auth": {"file": str(self.secret_path)},
        }
        self.write_config()

    def write_config(self, value=...):
        self.path.write_text(json.dumps(self.config if value is ... else value))
        self.path.chmod(0o600)

    def core_selection(self, alias="nemotron", *, offline=False):
        return {
            "alias": alias, "catalog_id": gateway.REVIEWED_MODELS[alias],
            "fcc_model": "open_router/" + gateway.REVIEWED_MODELS[alias],
            "requested_model": alias, "profile": "workspace",
            "configured_fallbacks": [], "nondeterministic": False,
            "verified": not offline, "inference_allowed": not offline,
            "required_capabilities": ["text", "tools"],
            "context_limits": {"context_length": 32768, "max_completion_tokens": 4096},
            "catalog": {"fresh": not offline, "sha256": "catalog-proof"},
        }

    def selection(self):
        return gateway.bind_selection(self.core_selection(), "gateway:nemotron", config_path=self.path)

    def test_package_import_does_not_require_launcher_path_or_config(self):
        root = Path(__file__).resolve().parents[1]
        code = ("import sys; sys.path.insert(0, " + repr(str(root)) + "); "
                "from lib.gateway_policy import is_gateway_model; "
                "assert is_gateway_model('gateway:nemotron')")
        completed = subprocess.run([sys.executable, "-I", "-c", code], capture_output=True, text=True, timeout=10)
        self.assertEqual(completed.returncode, 0, completed.stderr)

    def test_exact_reviewed_selectors_and_fcc_references_only(self):
        self.assertRegex(gateway.CUSTOM_PROVIDER_ID, r"^custom_[0-9a-f]{32}$")
        for alias in gateway.REVIEWED_MODELS:
            for selector in ("gateway:" + alias, gateway.gateway_ref(alias)):
                self.assertTrue(gateway.is_gateway_model(selector))
                self.assertEqual(gateway.gateway_alias(selector), alias)
        for value in (None, 1, [], {}, "nemotron", "gateway:auto", "gateway:free", "gateway:fusion",
                      "gateway:openai/gpt-5", "gateway:nemotron\n", gateway.CUSTOM_PROVIDER_ID + "/auto"):
            with self.subTest(value=value):
                self.assertFalse(gateway.is_gateway_model(value))
                with self.assertRaises(gateway.GatewayPolicyError):
                    gateway.gateway_alias(value)

    def test_binding_preserves_core_evidence_without_claiming_upstream_identity(self):
        core = self.core_selection()
        original = deepcopy(core)
        selected = gateway.bind_selection(core, "gateway:nemotron", config_path=self.path)
        self.assertEqual(core, original)
        self.assertEqual(selected["alias"], "gateway:nemotron")
        self.assertEqual(selected["underlying_alias"], "nemotron")
        self.assertEqual(selected["fcc_model"], gateway.gateway_ref("nemotron"))
        for key in ("catalog", "context_limits", "required_capabilities", "verified", "inference_allowed"):
            self.assertEqual(selected[key], core[key])
        self.assertIsNone(selected["resolved_upstream_model"])
        self.assertIsNone(selected["resolved_upstream_provider"])
        self.assertTrue(selected["experimental"])
        self.assertEqual(selected["configured_fallbacks"], [])
        self.assertEqual(selected["gateway_runtime"]["protocol"], "openai_chat")
        self.assertNotIn(self.secret, json.dumps(selected))
        self.assertEqual(gateway.verify_binding(selected["gateway_runtime"])["provider"], "omniroute")

    def test_offline_selection_stays_unverified_and_does_not_read_secret(self):
        self.secret_path.unlink()
        selected = gateway.bind_selection(self.core_selection(offline=True), "gateway:nemotron", config_path=self.path)
        self.assertFalse(selected["verified"])
        self.assertFalse(selected["inference_allowed"])
        self.assertFalse(selected["catalog"]["fresh"])

    def test_wrong_core_model_or_fallback_is_rejected(self):
        for key, value in (("alias", "omni"), ("catalog_id", "openai/gpt-5"),
                           ("configured_fallbacks", ["paid"]), ("nondeterministic", True)):
            core = self.core_selection()
            core[key] = value
            with self.subTest(key=key), self.assertRaises(gateway.GatewayPolicyError):
                gateway.bind_selection(core, "gateway:nemotron", config_path=self.path)

    def test_configuration_must_be_explicit(self):
        with patch.dict(os.environ, {}, clear=True):
            with self.assertRaises(gateway.GatewayPolicyError):
                gateway.load_config()
        with patch.dict(os.environ, {gateway.CONFIG_ENV: str(self.path)}):
            self.assertEqual(gateway.load_config()["config_path"], str(self.path))

    def test_bad_paths_fail_without_echoing_input(self):
        for path in ("", "relative-secret-path", "~/gateway.json", "/tmp/../secret", "/tmp/x\0secret"):
            with self.subTest(path=path), self.assertRaises(gateway.GatewayPolicyError) as caught:
                gateway.load_config(path)
            self.assertNotIn("secret", str(caught.exception))

    def test_only_numeric_loopback_and_canonical_url_allowed(self):
        bad_urls = ("https://example.com/v1", "http://localhost:20138/v1", "http://127.0.0.2:20138/v1",
                    "http://[::1]:20138/v1", "http://127.0.0.1:20138/v1/", "http://127.0.0.1:20138/v1?key=SECRET",
                    "http://user:SECRET@127.0.0.1:20138/v1", "http://127.0.0.1:0/v1",
                    "http://127.0.0.1:65536/v1", "http://127.0.0.1:020138/v1", 20138, None)
        for url in bad_urls:
            value = deepcopy(self.config)
            value["base_url"] = url
            self.write_config(value)
            with self.subTest(url=url), self.assertRaises(gateway.GatewayPolicyError) as caught:
                gateway.load_config(self.path)
            self.assertNotIn("SECRET", str(caught.exception))

    def test_unknown_inline_and_ambiguous_fields_rejected(self):
        invalid = [[], None, {**self.config, "api_key": self.secret}, {**self.config, "fallbacks": []},
                   {**self.config, "schema_version": True}, {**self.config, "schema_version": 2},
                   {**self.config, "provider": "freellmapi"}]
        for auth in ({}, {"key": self.secret}, {"env": "SECRET", "file": str(self.secret_path)},
                     {"env": "a-b"}, {"env": self.secret}, {"env": "UPPER\n"},
                     {"file": "relative"}, {"file": []}, None):
            invalid.append({**self.config, "auth": auth})
        for value in invalid:
            self.write_config(value)
            with self.subTest(value=value), self.assertRaises(gateway.GatewayPolicyError) as caught:
                gateway.load_config(self.path)
            self.assertNotIn(self.secret, str(caught.exception))
        self.path.write_text('{"schema_version":1,"schema_version":2}')
        with self.assertRaises(gateway.GatewayPolicyError):
            gateway.load_config(self.path)

    def test_no_routes_can_escape_reviewed_mapping(self):
        for routes in ({}, [], {"auto": "auto"}, {"nemotron": "nemotron"}, {"nemotron": "openrouter/auto"},
                       {"nemotron": "openrouter/openai/gpt-5"}, {"nemotron": gateway.gateway_model("omni")},
                       {"nemotron": {"model": gateway.gateway_model("nemotron")}}):
            self.write_config({**self.config, "routes": routes})
            with self.subTest(routes=routes), self.assertRaises(gateway.GatewayPolicyError):
                gateway.load_config(self.path)

    def test_connection_id_requires_canonical_uuid_v4(self):
        missing = deepcopy(self.config)
        missing.pop("connection_id")
        invalid = [None, 1, [], "", "auto", "11111111111141118111111111111111",
                   "AAAAAAAA-AAAA-4AAA-8AAA-AAAAAAAAAAAA", "11111111-1111-1111-8111-111111111111",
                   "11111111-1111-4111-7111-111111111111", self.config["connection_id"] + "\n"]
        for value in [missing, *({**self.config, "connection_id": item} for item in invalid)]:
            self.write_config(value)
            with self.subTest(value=value.get("connection_id")), self.assertRaises(gateway.GatewayPolicyError):
                gateway.load_config(self.path)

    def test_changed_connection_requires_new_binding_before_credential_resolution(self):
        selected = self.selection()
        self.assertEqual(selected["gateway_runtime"]["connection_id"], self.config["connection_id"])
        self.config["connection_id"] = "22222222-2222-4222-a222-222222222222"
        self.write_config()
        self.assertNotEqual(gateway.load_config(self.path)["config_sha256"], selected["gateway_config_sha256"])
        with self.assertRaises(gateway.GatewayPolicyError):
            gateway.verify_binding(selected["gateway_runtime"])
        with self.assertRaises(gateway.GatewayPolicyError):
            gateway.resolve_credential(config_path=self.path, expected_fingerprint=selected["gateway_config_sha256"])

    def test_unconfigured_reviewed_alias_is_not_available(self):
        self.config["routes"] = {"omni": gateway.gateway_model("omni")}
        self.write_config()
        with self.assertRaises(gateway.GatewayPolicyError):
            self.selection()

    def test_private_modes_apply_to_configuration_and_credential(self):
        for target in (self.path, self.secret_path):
            for mode in (0o644, 0o640, 0o700):
                target.chmod(mode)
                with self.subTest(target=target.name, mode=mode), self.assertRaises(gateway.GatewayPolicyError):
                    if target == self.path:
                        gateway.load_config(self.path)
                    else:
                        gateway.resolve_credential(config_path=self.path, expected_fingerprint=gateway.config_fingerprint(self.config))
                target.chmod(0o600)
            target.chmod(0o400)
        self.assertEqual(gateway.resolve_credential(config_path=self.path,
                         expected_fingerprint=gateway.load_config(self.path)["config_sha256"]), self.secret)

    def test_world_accessible_parent_is_rejected(self):
        self.root.chmod(0o755)
        with self.assertRaises(gateway.GatewayPolicyError):
            gateway.load_config(self.path)

    def test_symlink_and_hardlink_files_are_rejected(self):
        for kind in ("symlink", "hardlink"):
            for target in (self.path, self.secret_path):
                link = self.root / (target.name + "." + kind)
                if kind == "symlink":
                    link.symlink_to(target)
                else:
                    os.link(target, link)
                with self.subTest(kind=kind, target=target.name), self.assertRaises(gateway.GatewayPolicyError):
                    gateway._private_bytes(link, 16384)
                link.unlink()

    def test_wrong_owner_rejected(self):
        with patch.object(gateway.os, "getuid", return_value=os.getuid() + 1):
            with self.assertRaises(gateway.GatewayPolicyError):
                gateway.load_config(self.path)

    def test_malformed_oversized_and_nonregular_files_rejected(self):
        for value in (b"not json", b"\xff", b" " * (gateway.MAX_CONFIG_BYTES + 1)):
            self.path.write_bytes(value)
            with self.subTest(size=len(value)), self.assertRaises(gateway.GatewayPolicyError):
                gateway.load_config(self.path)
        self.path.unlink()
        os.mkfifo(self.path, 0o600)
        with self.assertRaises(gateway.GatewayPolicyError):
            gateway.load_config(self.path)

    def test_canonical_fingerprint_ignores_json_format_but_binds_every_policy_field(self):
        initial = gateway.load_config(self.path)["config_sha256"]
        self.path.write_text(json.dumps(self.config, sort_keys=True, indent=4))
        self.assertEqual(gateway.load_config(self.path)["config_sha256"], initial)
        changed = deepcopy(self.config)
        changed["base_url"] = "http://127.0.0.1:20139/v1"
        self.write_config(changed)
        self.assertNotEqual(gateway.load_config(self.path)["config_sha256"], initial)

    def test_changed_config_blocks_binding_and_credential_resolution(self):
        selected = self.selection()
        self.config["base_url"] = "http://127.0.0.1:20139/v1"
        self.write_config()
        with self.assertRaises(gateway.GatewayPolicyError):
            gateway.verify_binding(selected["gateway_runtime"])
        with self.assertRaises(gateway.GatewayPolicyError):
            gateway.resolve_credential(config_path=self.path, expected_fingerprint=selected["gateway_config_sha256"])

    def test_every_changed_runtime_field_or_added_field_is_rejected(self):
        runtime = self.selection()["gateway_runtime"]
        for key in (*runtime, "extra"):
            changed = deepcopy(runtime)
            changed[key] = "modified"
            with self.subTest(key=key), self.assertRaises(gateway.GatewayPolicyError):
                gateway.verify_binding(changed)

    def test_file_credential_read_is_explicit_and_never_added_to_config(self):
        config = gateway.load_config(self.path)
        self.assertNotIn(self.secret, json.dumps(config))
        resolved = gateway.resolve_credential(config_path=self.path, expected_fingerprint=config["config_sha256"])
        self.assertEqual(resolved, self.secret)
        self.assertNotIn(self.secret, json.dumps(gateway.load_config(self.path)))

    def test_environment_credential_is_resolved_without_shell_expansion(self):
        self.config["auth"] = {"env": "CLAUDE_HARNESS_GATEWAY_FIXTURE_KEY"}
        self.write_config()
        fingerprint = gateway.load_config(self.path)["config_sha256"]
        with patch.dict(os.environ, {"CLAUDE_HARNESS_GATEWAY_FIXTURE_KEY": self.secret}):
            self.assertEqual(gateway.resolve_credential(config_path=self.path, expected_fingerprint=fingerprint), self.secret)
        with patch.dict(os.environ, {}, clear=True), self.assertRaises(gateway.GatewayPolicyError):
            gateway.resolve_credential(config_path=self.path, expected_fingerprint=fingerprint)

    def test_environment_references_require_reserved_prefix_and_bounded_name(self):
        for name in ("HOME", "ANTHROPIC_API_KEY", "CUSTOM_GATEWAY_KEY", "CLAUDE_HARNESS_GATEWAY_",
                     "CLAUDE_HARNESS_GATEWAY_lowercase", "CLAUDE_HARNESS_GATEWAY_" + "A" * 106):
            self.write_config({**self.config, "auth": {"env": name}})
            with self.subTest(name=name), self.assertRaises(gateway.GatewayPolicyError):
                gateway.load_config(self.path)

    def test_malformed_optional_config_cannot_leak_reserved_worker_credentials(self):
        self.config["auth"] = {"env": "CLAUDE_HARNESS_GATEWAY_FIXTURE_KEY"}
        self.config.pop("connection_id")
        self.write_config()
        source = {gateway.CONFIG_ENV: str(self.path), "CLAUDE_HARNESS_GATEWAY_FIXTURE_KEY": self.secret,
                  "CLAUDE_HARNESS_GATEWAY_API_KEY": self.secret, "HOME": str(self.root)}
        with patch.object(gateway, "load_config", side_effect=AssertionError("Optional configuration must not be read")):
            self.assertEqual(gateway.worker_environment(source), {"HOME": str(self.root)})
        with self.assertRaises(gateway.GatewayPolicyError):
            gateway.worker_environment(source, require_config=True)

    def test_invalid_credentials_are_not_echoed_in_errors(self):
        for content in (b"", b"SECRET\nSECOND", b"SECRET token", b"SECRET\x00", b"SECRET\xff",
                        b"S" * (gateway.MAX_CREDENTIAL_BYTES + 1)):
            self.secret_path.write_bytes(content)
            with self.subTest(size=len(content)), self.assertRaises(gateway.GatewayPolicyError) as caught:
                gateway.resolve_credential(config_path=self.path, expected_fingerprint=gateway.load_config(self.path)["config_sha256"])
            self.assertNotIn("SECRET", str(caught.exception))

    def test_missing_or_invalid_fingerprint_prevents_secret_read(self):
        for value in ("", "A" * 64, "0" * 64, None):
            with self.subTest(value=value), self.assertRaises(gateway.GatewayPolicyError):
                gateway.resolve_credential(config_path=self.path, expected_fingerprint=value)


if __name__ == "__main__":
    unittest.main()
