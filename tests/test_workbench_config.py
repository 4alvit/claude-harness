"""Generated provider profiles; no native model process is launched."""

import json
import os
from pathlib import Path
import stat
import subprocess
import sys
import tempfile
import unittest
from unittest import mock

from workbench.config import initialize, read_config
from workbench.jobs import ENV_ALLOWLIST, JobManager, policy_hash


class WorkbenchProfileTests(unittest.TestCase):
    def setUp(self):
        self.temporary = tempfile.TemporaryDirectory()
        self.addCleanup(self.temporary.cleanup)
        self.root = Path(self.temporary.name)
        self.state = self.root / "instance"
        self.owner = self.root / "owner"
        self.owner_config = self.owner / ".config/opencode/opencode.json"
        self.owner_auth = self.owner / ".local/share/opencode/auth.json"
        for path, content in ((self.owner_config, '{"mcp":{"owner-only":{"enabled":true}}}'),
                              (self.owner_auth, '{"fixture":{"key":"do-not-copy"}}')):
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_text(content)
        self.owner_before = {path: path.read_bytes() for path in (self.owner_config, self.owner_auth)}

    def initialize(self):
        # Git initialization is tested by the workspace integration tests. This
        # unit suite must not execute any owner's Git template hooks.
        with mock.patch("workbench.config.subprocess.run"):
            path = initialize(self.state, self.root / "harness")
        return path, read_config(path)

    def test_anonymous_profile_has_private_distinct_dirs_and_does_not_copy_owner(self):
        path, config = self.initialize()
        env = config["providers"]["opencode"]["env"]
        profile = (self.state / "providers/opencode").resolve()
        directory_keys = ("HOME", "XDG_CONFIG_HOME", "XDG_DATA_HOME", "XDG_CACHE_HOME", "XDG_STATE_HOME")
        directories = [Path(env[key]) for key in directory_keys]
        self.assertEqual(len(set(directories)), len(directory_keys))
        for directory in [self.state / "providers", profile, *directories]:
            self.assertTrue(directory.is_dir())
            self.assertEqual(stat.S_IMODE(directory.stat().st_mode), 0o700)
        for directory in directories:
            self.assertEqual(directory.parent, profile)
            self.assertEqual(list(directory.iterdir()), [])
        self.assertEqual(stat.S_IMODE(path.stat().st_mode), 0o600)
        self.assertNotIn("do-not-copy", path.read_text())
        for file, content in self.owner_before.items():
            self.assertEqual(file.read_bytes(), content)
        for name in ("fcc", "agy"):
            self.assertFalse(set(config["providers"][name].get("env", {})) & set(directory_keys))

    def test_terminal_and_job_use_same_profile_without_inherited_native_config(self):
        _, config = self.initialize()
        provider = config["providers"]["opencode"]
        projects = {key: Path(value["path"]) for key, value in config["projects"].items()}
        manager = JobManager(self.state / "job-fixture", projects, config["providers"])
        row = {"provider_id": "opencode", "project_id": "demo", "task": "fixture only",
               "timeout_seconds": 1, "workdir": str(projects["demo"]),
               "provider_policy_sha256": policy_hash(provider)}
        with mock.patch.dict(os.environ, {"OPENCODE_CONFIG": str(self.owner_config),
                                         "OPENCODE_CONFIG_DIR": str(self.owner_config.parent),
                                         "OPENCODE_TEST_HOME": str(self.owner),
                                         "OPENAI_API_KEY": "do-not-inherit"}):
            argv, job_env, cwd, style = manager._launch(row)
        self.assertEqual(style, "opencode")
        self.assertEqual(cwd, projects["demo"])
        self.assertEqual(argv[-2:], ["--", "fixture only"])
        self.assertEqual(set(job_env) - set(ENV_ALLOWLIST), set(provider["env"]) - set(ENV_ALLOWLIST))
        for key in ("OPENCODE_CONFIG", "OPENCODE_CONFIG_DIR", "OPENCODE_TEST_HOME", "OPENAI_API_KEY"):
            self.assertNotIn(key, job_env)
        for key, value in provider["env"].items():
            self.assertEqual(job_env[key], value)

        command = config["commands"]["opencode"]["argv"]
        self.assertEqual(command[0], "/usr/bin/env")
        terminal_env = dict(item.split("=", 1) for item in command[1:1 + len(provider["env"])])
        self.assertEqual(terminal_env, provider["env"])
        self.assertIn("--pure", command)
        # Execute only a Python environment probe in place of the native CLI.
        probe = "import json,os;print(json.dumps({k:os.environ.get(k) for k in " + repr(list(terminal_env)) + "}))"
        result = subprocess.run([*command[:1 + len(terminal_env)], sys.executable, "-c", probe],
                                env={"PATH": os.defpath, "HOME": str(self.owner)},
                                text=True, capture_output=True, check=True, timeout=5)
        self.assertEqual(json.loads(result.stdout), terminal_env)
        for file, content in self.owner_before.items():
            self.assertEqual(file.read_bytes(), content)

    def test_free_primary_and_auxiliary_routes_do_not_fall_back_to_owner_defaults(self):
        _, config = self.initialize()
        provider = config["providers"]["opencode"]
        policy = json.loads(provider["env"]["OPENCODE_CONFIG_CONTENT"])
        self.assertEqual(provider["cost_class"], "free")
        self.assertEqual(policy["enabled_providers"], ["opencode"])
        self.assertEqual(policy["model"], provider["model"])
        self.assertEqual(policy["small_model"], provider["model"])
        for name in ("build", "plan", "general", "explore", "title", "summary", "compaction"):
            self.assertEqual(policy["agent"][name]["model"], provider["model"])
        self.assertEqual(policy["provider"]["opencode"]["whitelist"], [provider["model"].split("/", 1)[1]])
        self.assertFalse(policy["compaction"]["auto"])
        self.assertEqual(policy["share"], "disabled")
        self.assertEqual(provider["env"]["OPENCODE_DISABLE_PROJECT_CONFIG"], "1")
        self.assertNotIn("--auto", provider["argv"])
        self.assertNotIn("--dangerously-skip-permissions", provider["argv"])

    def test_initialization_preserves_existing_configuration_and_rejects_profile_symlink(self):
        path, _ = self.initialize()
        before = path.read_bytes()
        self.assertEqual(initialize(self.state, self.root / "different-harness"), path)
        self.assertEqual(path.read_bytes(), before)
        other_state = self.root / "another-instance"
        other_state.mkdir()
        (other_state / "providers").symlink_to(self.owner, target_is_directory=True)
        with mock.patch("workbench.config.subprocess.run"), self.assertRaisesRegex(ValueError, "symlink"):
            initialize(other_state, self.root / "harness")
        for file, content in self.owner_before.items():
            self.assertEqual(file.read_bytes(), content)

    def test_planner_has_explicit_free_route_and_read_only_catalog(self):
        _, config = self.initialize()
        planner = config["providers"]["fcc-planner"]
        self.assertEqual(planner["cost_class"], "free")
        self.assertEqual(planner["model"], "nvidia/nemotron-3-super-120b-a12b:free")
        argv = planner["argv"]
        self.assertEqual(argv[argv.index("--only-tools") + 1], "Read")
        self.assertEqual(argv[argv.index("--model") + 1], "nemotron")
        self.assertNotIn("fcc-planner", config["commands"])


if __name__ == "__main__":
    unittest.main()
