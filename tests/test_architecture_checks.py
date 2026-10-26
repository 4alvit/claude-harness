"""Regression coverage for the explicitly selected dependency boundaries."""
from __future__ import annotations

import json
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "lib"))
from architecture_checks import MAX_SOURCE_BYTES, PURE_IMPORTS, browser_imports, check, js_tokens, python_imports


class ArchitectureChecksTests(unittest.TestCase):
    def setUp(self):
        self.directory = tempfile.TemporaryDirectory()
        self.addCleanup(self.directory.cleanup)
        self.root = Path(self.directory.name).resolve()
        for name in PURE_IMPORTS:
            self.write(f"lib/{name}.py", "import json\n")
        self.write("lib/execution_backend.py", "from .gateway_policy import worker_environment\n")
        self.write("lib/gateway_policy.py", "import os\nimport subprocess\n")
        self.write("workbench/ui/src/app.js", "import './style.css';\n")

    def write(self, path, source):
        destination = self.root / path
        destination.parent.mkdir(parents=True, exist_ok=True)
        destination.write_text(source, encoding="utf-8")
        return destination

    def violations(self, rule=None):
        result = check(self.root)
        return [item for item in result["violations"] if rule is None or item["rule"] == rule]

    def test_existing_repository_obeys_selected_contracts(self):
        result = check(ROOT)
        self.assertTrue(result["ok"], result["violations"])
        self.assertIn("lib/gateway_policy.py", result["checked_python_files"])
        self.assertGreater(result["checked_browser_files"], 0)

    def test_legal_core_and_native_graph(self):
        self.write("lib/evidence_task_contracts.py", "from pathlib import PurePosixPath\nfrom .operation_contracts import Op\n")
        self.write("lib/gateway_policy.py", "import os\nfrom .execution_backend import run\n")
        result = check(self.root)
        self.assertTrue(result["ok"], result["violations"])
        self.assertEqual(len(result["checked_python_files"]), 6)

    def test_core_rejects_local_orchestration_dependency_in_every_scope(self):
        self.write("lib/coordinator_jobs.py", "import os\n")
        for source in (
            "import coordinator_jobs\n",
            "from lib.coordinator_jobs import Job\n",
            "def run():\n    from . import coordinator_jobs\n",
            "try:\n    from .coordinator_jobs import Job\nexcept ImportError:\n    pass\n",
        ):
            with self.subTest(source=source):
                self.write("lib/task_recipes.py", source)
                failures = self.violations("pure-core")
                self.assertEqual(len(failures), 1)
                self.assertIn("coordinator_jobs", failures[0]["message"])

    def test_core_rejects_io_and_unreviewed_library_imports(self):
        for module in ("subprocess", "urllib.request", "socket", "os", "requests"):
            with self.subTest(module=module):
                self.write("lib/routing_observation.py", f"import {module}\n")
                self.assertEqual(len(self.violations("pure-core")), 1)

    def test_core_pathlib_is_limited_to_existing_pure_symbol(self):
        for source in ("import pathlib\n", "from pathlib import Path\n", "from pathlib import PurePosixPath, Path\n"):
            with self.subTest(source=source):
                self.write("lib/evidence_task_contracts.py", source)
                self.assertEqual(len(self.violations("pure-core")), 1)

    def test_core_edges_are_explicit_not_all_pure_to_all_pure(self):
        self.write("lib/task_recipes.py", "import operation_contracts\n")
        self.assertEqual(len(self.violations("pure-core")), 1)

    def test_native_follows_transitive_imports_and_reports_origin(self):
        self.write("lib/gateway_policy.py", "from .helper import resolve\n")
        self.write("lib/helper.py", "def resolve():\n    import free_claude_code\n")
        failures = self.violations("native-dependencies")
        self.assertEqual(len(failures), 1)
        self.assertEqual(failures[0]["path"], "lib/helper.py")
        self.assertEqual(failures[0]["line"], 2)

    def test_native_rejects_provider_adapter_even_without_third_party_import(self):
        self.write("lib/fcc_harness_client.py", "# No imports yet\n")
        self.write("lib/gateway_policy.py", "import fcc_harness_client\n")
        failures = self.violations("native-dependencies")
        self.assertEqual(len(failures), 1)
        self.assertIn("provider code", failures[0]["message"])

    def test_native_rejects_third_party_and_parent_relative_import(self):
        for source in ("import anthropic\n", "from ..external import run\n"):
            with self.subTest(source=source):
                self.write("lib/gateway_policy.py", source)
                self.assertEqual(len(self.violations("native-dependencies")), 1)

    def test_local_packages_are_explicitly_rejected_before_stdlib_classification(self):
        for package in ("local_package", "email"):
            self.write(f"lib/{package}/__init__.py", "from . import helpers\n")
            self.write(f"lib/{package}/helpers.py", "VALUE = 1\n")
            for source in (f"import {package}\n", f"from .{package} import helpers\n",
                           f"from lib import {package}\n"):
                for module, rule in (("task_recipes", "pure-core"), ("gateway_policy", "native-dependencies")):
                    with self.subTest(package=package, source=source, rule=rule):
                        self.write(f"lib/{module}.py", source)
                        failures = self.violations(rule)
                        self.assertEqual(len(failures), 1)
                        self.assertEqual(failures[0]["path"], f"lib/{module}.py")
                        self.assertIn("Local Python packages", failures[0]["message"])
                        self.write(f"lib/{module}.py", "")

    def test_local_package_is_rejected_even_when_same_named_module_exists(self):
        self.write("lib/email.py", "VALUE = 1\n")
        self.write("lib/email/__init__.py", "VALUE = 2\n")
        self.write("lib/gateway_policy.py", "import email\n")
        failures = self.violations("native-dependencies")
        self.assertEqual(len(failures), 1)
        self.assertIn("Local Python packages", failures[0]["message"])

    def test_dynamic_python_imports_are_visible_in_native_closure(self):
        for source in (
            "__import__('other')\n",
            "import importlib as il\nil.import_module('other')\n",
            "from importlib import import_module as load\nload('other')\n",
        ):
            with self.subTest(source=source):
                self.write("lib/gateway_policy.py", source)
                failures = self.violations("native-dependencies")
                self.assertEqual(len(failures), 1)
                self.assertIn("Dynamic imports", failures[0]["message"])

    def test_python_string_content_is_not_an_import(self):
        imports, dynamic = python_imports("source = 'import free_claude_code'\n# import subprocess\n")
        self.assertEqual((imports, dynamic), ([], []))

    def test_browser_allows_reviewed_packages_and_local_lazy_modules(self):
        self.write("workbench/ui/src/app.js", """
import {Terminal} from '@xterm/xterm';
import {FitAddon} from '@xterm/addon-fit';
import '@xterm/xterm/css/xterm.css';
export {load} from './detail.js';
const detail = import('./detail.js');
""")
        self.write("workbench/ui/src/detail.js", "export const load = () => 1;\n")
        self.assertFalse(self.violations())

    def test_browser_rejects_node_server_remote_and_unreviewed_packages(self):
        for specifier in ("node:fs", "fs", "../../server.js", "https://example.test/module.js", "new-package"):
            with self.subTest(specifier=specifier):
                self.write("workbench/ui/src/app.js", f"import thing from '{specifier}';\n")
                self.assertEqual(len(self.violations("browser-imports")), 1)

    def test_browser_detects_reexports_dynamic_require_and_escaped_literals(self):
        for source in (
            "export * from 'node:fs';\n",
            "export {readFile} from 'node:fs';\n",
            "const fs = import('node:fs');\n",
            "const fs = require('node:fs');\n",
            r"import '\x6eode:fs';",
            r"import '\u006eode:fs';",
        ):
            with self.subTest(source=source):
                self.write("workbench/ui/src/app.js", source)
                self.assertEqual(len(self.violations("browser-imports")), 1)

    def test_browser_rejects_computed_imports(self):
        for source in ("import(name)", "require(name)", "import(`./${name}.js`)", "import('./' + name)"):
            with self.subTest(source=source):
                self.write("workbench/ui/src/app.js", source)
                failures = self.violations("browser-imports")
                self.assertEqual(len(failures), 1)
                self.assertIn("Computed", failures[0]["message"])

    def test_browser_ignores_comments_strings_regex_and_template_text(self):
        imports, dynamic = browser_imports(r'''
// import 'node:fs';
/* require('node:fs'); */
const description = "import 'node:fs'";
const pattern = /import\('node:fs'\)/;
const text = `import('node:fs')`;
const url = import.meta.url;
client.import('something');
''')
        self.assertEqual((imports, dynamic), ([], []))

    def test_browser_inspects_nested_template_expressions(self):
        imports, dynamic = browser_imports("const text = `result ${`nested ${import('node:fs')}`}`;\n")
        self.assertEqual([item.module for item in imports], ["node:fs"])
        self.assertEqual(dynamic, [])

    def test_browser_named_binding_called_from_does_not_hide_module(self):
        imports, dynamic = browser_imports("import {from as source} from 'node:fs';\n")
        self.assertEqual([item.module for item in imports], ["node:fs"])
        self.assertEqual(dynamic, [])

    def test_export_heavy_browser_module_does_not_materialize_repeated_suffixes(self):
        class CountedTokens(list):
            examined = 0

            def __getitem__(self, index):
                # Count materialized elements, not platform-dependent elapsed time.
                self.examined += len(range(*index.indices(len(self)))) if isinstance(index, slice) else 1
                return super().__getitem__(index)

        source = "".join(f"export const value{i} = {i};\n" for i in range(2000))
        source += "import './side.js';\nexport {load} from './detail.js';\n"
        source += "const load = import('./lazy.js');\nrequire(name);\n"
        tokens = CountedTokens(js_tokens(source))
        with patch("architecture_checks.js_tokens", return_value=tokens):
            imports, dynamic = browser_imports(source)
        self.assertEqual([item.module for item in imports], ["./side.js", "./detail.js", "./lazy.js"])
        self.assertEqual(dynamic, [2004])
        self.assertLess(tokens.examined, 8 * len(tokens))

    def test_missing_syntax_invalid_and_oversized_sources_fail(self):
        (self.root / "lib/task_recipes.py").unlink()
        self.write("lib/routing_observation.py", "def broken(:\n")
        self.write("workbench/ui/src/app.js", "x" * (MAX_SOURCE_BYTES + 1))
        self.assertEqual(len(self.violations("source")), 3)

    def test_unterminated_browser_tokens_fail(self):
        for source in ("/* unfinished", "const s = 'unfinished", "const s = `unfinished"):
            with self.subTest(source=source):
                self.write("workbench/ui/src/app.js", source)
                self.assertEqual(len(self.violations("source")), 1)

    def test_symlink_sources_fail_without_reading_target(self):
        target = self.write("outside.py", "import json\n")
        selected = self.root / "lib/task_recipes.py"
        selected.unlink()
        selected.symlink_to(target)
        self.assertEqual(len(self.violations("source")), 1)

    def test_browser_source_is_required(self):
        (self.root / "workbench/ui/src/app.js").unlink()
        self.assertEqual(len(self.violations("source")), 1)

    def test_cli_reports_json_and_returns_failure_for_violation(self):
        command = [sys.executable, str(ROOT / "scripts/check-architecture.py"), "--root", str(self.root), "--json"]
        completed = subprocess.run(command, capture_output=True, text=True, timeout=10)
        self.assertEqual(completed.returncode, 0, completed.stderr)
        self.assertTrue(json.loads(completed.stdout)["ok"])
        self.write("lib/task_recipes.py", "import subprocess\n")
        completed = subprocess.run(command, capture_output=True, text=True, timeout=10)
        self.assertEqual(completed.returncode, 1, completed.stderr)
        self.assertFalse(json.loads(completed.stdout)["ok"])


if __name__ == "__main__":
    unittest.main()
