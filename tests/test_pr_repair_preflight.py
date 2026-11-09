import base64
from contextlib import contextmanager
import hashlib
import json
import os
from pathlib import Path
import signal
import subprocess
import sys
import tempfile
import time
import unittest
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'lib'))
import pr_repair_preflight as preflight


class PreflightTests(unittest.TestCase):
    @contextmanager
    def candidate(self, files=None, deletions=None):
        with tempfile.TemporaryDirectory(prefix='preflight-test-') as tmp:
            base = Path(tmp).resolve(); root = base / 'candidate'; root.mkdir()
            changes = {'additions': [], 'deletions': [{'path': x} for x in (deletions or [])]}
            for name, raw in (files or {}).items():
                path = root / name; path.parent.mkdir(parents=True, exist_ok=True); path.write_bytes(raw)
                changes['additions'].append({'path': name, 'contents': base64.b64encode(raw).decode()})
            manifest = {'schema_version': 1, 'source_root': str(root), 'file_changes': changes,
                        'candidate_sha256': preflight.candidate_digest(changes)}
            path = base / 'manifest.json'; path.write_text(json.dumps(manifest)); path.chmod(0o600)
            yield path, root, manifest

    def test_digest_matches_actual_controller_sorted_wire_contract(self):
        import github_pr_repair
        changes = {'deletions': [{'path': 'old/z'}, {'path': 'old/a'}],
                   'additions': [{'path': 'z.py', 'contents': 'YWJj'}, {'path': 'é/a.py', 'contents': ''}]}
        self.assertEqual(preflight.candidate_digest(changes), github_pr_repair.candidate_digest(changes))

    def test_valid_stdlib_syntax_only_changed_paths_not_executed(self):
        files = {'a.py': b'raise RuntimeError("must not execute")\n', 'a.json': b'{"ok":true}',
                 'a.xml': b'<root><leaf/></root>'}
        with self.candidate(files) as (path, root, manifest):
            (root / 'unrelated.py').write_bytes(b'!bad syntax')
            (root / 'vendor').mkdir(); (root / 'vendor/x.py').write_bytes(b'!bad syntax')
            result = preflight.run(path)
            self.assertEqual(result['status'], 'syntax_passed')
            self.assertFalse(result['functional_acceptance'])
            self.assertEqual({x['path'] for x in result['supported']}, set(files))
            self.assertEqual(result['candidate_sha256'], manifest['candidate_sha256'])
            for row in result['supported']:
                self.assertTrue(row['attempts'][0]['cleanup']['group_absent'])
                self.assertTrue(row['attempts'][0]['cleanup']['leader_reaped'])

    def test_actual_syntax_errors_fail_each_supported_stdlib_language(self):
        for name, raw in [('a.py', b'def missing(:'), ('a.json', b'{"x":}'),
                          ('a.xml', b'<root>'), ('nan.json', b'{"x":NaN}')]:
            with self.subTest(name=name), self.candidate({name: raw}) as (path, _, _):
                result = preflight.run(path)
                self.assertEqual(result['status'], 'failed')
                self.assertEqual(result['supported'][0]['reason'], 'syntax_error')

    def test_xml_entities_and_external_dtd_rejected_including_utf16(self):
        xml = '<!DOCTYPE root [<!ENTITY x SYSTEM "file:///etc/passwd">]><root>&x;</root>'
        for raw in (xml.encode(), xml.encode('utf-16')):
            with self.candidate({'a.xml': raw}) as (path, _, _):
                result = preflight.run(path)
                self.assertEqual(result['status'], 'not_locally_validated')
                self.assertEqual(result['unsupported'][0]['reason'], 'xml_dtd_entities_unsupported')

    def test_jsonc_is_unsupported_without_false_strict_json_failure(self):
        files = {name: b'{// comment\n"x":1,}' for name in
                 ['tsconfig.json', 'configs/tsconfig.build.json', 'jsconfig.json',
                  '.vscode/settings.json', '.vscode/launch.json', '.vscode/tasks.json', '.vscode/extensions.json']}
        with self.candidate(files) as (path, _, _):
            result = preflight.run(path)
            self.assertEqual(result['status'], 'not_locally_validated')
            self.assertEqual(len(result['unsupported']), len(files))
            self.assertTrue(all(x['reason'] == 'jsonc_parser_unavailable' for x in result['unsupported']))
        with self.candidate({'package.json': b'{// comment\n"x":1,}'}) as (path, _, _):
            self.assertEqual(preflight.run(path)['status'], 'failed')

    def test_unsupported_and_deletion_only_never_functional_acceptance(self):
        files = {name: b'not compiled' for name in ['x.ts', 'x.tsx', 'x.jsx', 'x.swift', 'x.rs', 'x.go', 'x.kt', 'x.gradle', 'x.jsonc']}
        with self.candidate(files) as (path, _, _):
            result = preflight.run(path)
            self.assertEqual(result['status'], 'not_locally_validated'); self.assertFalse(result['functional_acceptance'])
            self.assertEqual(len(result['unsupported']), len(files))
        with self.candidate(deletions=['gone/a.py']) as (path, _, _):
            result = preflight.run(path)
            self.assertEqual(result['status'], 'not_locally_validated'); self.assertEqual(result['supported'], [])
            self.assertEqual(result['deletions'], ['gone/a.py'])

    def test_candidate_digest_and_actual_bytes_both_required(self):
        with self.candidate({'x.py': b'x=1'}) as (path, root, manifest):
            manifest['candidate_sha256'] = '0' * 64; path.write_text(json.dumps(manifest))
            with self.assertRaisesRegex(ValueError, 'digest_mismatch'): preflight.run(path)
        with self.candidate({'x.py': b'x=1'}) as (path, root, _):
            (root / 'x.py').write_bytes(b'x=2')
            with self.assertRaisesRegex(ValueError, 'file_bytes_mismatch'): preflight.run(path)

    def test_schema_unknown_fields_duplicate_json_keys_and_missing_env_fail(self):
        with self.candidate({'x.py': b'x=1'}) as (path, _, manifest):
            for value in [dict(manifest, schema_version=True), dict(manifest, extra=1)]:
                path.write_text(json.dumps(value))
                with self.assertRaises(ValueError): preflight.run(path)
            path.write_text('{"schema_version":1,"schema_version":1}')
            with self.assertRaisesRegex(ValueError, 'duplicate_manifest_key'): preflight.run(path)
        with patch.dict(os.environ, {}, clear=True), patch('builtins.print') as output:
            self.assertEqual(preflight.main(), 1)
            self.assertIn('missing_protected_manifest', output.call_args.args[0])

    def test_invalid_candidate_paths_duplicate_overlap_base64_and_empty_rejected(self):
        bad = ['../x.py', '/x.py', '.git/config', 'a/../b', '.', 'a//b', 'a\\b', 'a\nx']
        for name in bad:
            with self.subTest(name=name), self.assertRaises(ValueError):
                preflight.normalize_changes({'additions': [{'path': name, 'contents': ''}], 'deletions': []})
        for changes in [
            {'additions': [], 'deletions': []},
            {'additions': [{'path': 'a', 'contents': ''}], 'deletions': [{'path': 'a'}]},
            {'additions': [{'path': 'a', 'contents': ''}, {'path': 'a/b', 'contents': ''}], 'deletions': []},
            {'additions': [{'path': 'a', 'contents': 'Zh=='}], 'deletions': []},
            {'additions': [{'path': 'a', 'contents': '!!!'}], 'deletions': []},
        ]:
            with self.subTest(changes=changes), self.assertRaises(ValueError): preflight.normalize_changes(changes)

    def test_input_counts_and_total_decoded_bytes_are_bounded(self):
        with self.assertRaisesRegex(ValueError, 'excessive'):
            preflight.normalize_changes({'additions': [], 'deletions': [{'path': str(i)} for i in range(101)]})
        half = base64.b64encode(b'x' * (preflight.MAX_BYTES // 2 + 1)).decode()
        with self.assertRaisesRegex(ValueError, 'candidate_byte_limit'):
            preflight.normalize_changes({'additions': [{'path': n, 'contents': half} for n in ['a','b']], 'deletions': []})
        with self.candidate({'a.py': b'a=1'}) as (path, _, _):
            path.write_bytes(b' ' * (preflight.MAX_MANIFEST + 1))
            with self.assertRaisesRegex(ValueError, 'oversized'): preflight.run(path)

    def test_manifest_must_be_protected_outside_candidate_and_no_links(self):
        with self.candidate({'a.py': b'a=1'}) as (path, root, _):
            inside = root / 'manifest.json'; inside.write_bytes(path.read_bytes())
            with self.assertRaisesRegex(ValueError, 'inside_candidate'): preflight.run(inside)
            link = path.parent / 'link.json'; link.symlink_to(path)
            with self.assertRaises(OSError): preflight.run(link)

    def test_manifest_group_writable_is_not_protected(self):
        with self.candidate({'a.py': b'a=1'}) as (path, _, _):
            path.chmod(0o660)
            with self.assertRaisesRegex(ValueError, 'unprotected_manifest'): preflight.run(path)

    def test_signal_denial_is_not_success_without_final_absence(self):
        real_kill = os.killpg
        def deny(pid, sig):
            if sig == 0: return None
            return real_kill(pid, sig)
        with patch.object(preflight.os, 'killpg', side_effect=deny):
            with self.assertRaisesRegex(ValueError, 'cleanup_unverified'):
                preflight._command([sys.executable, '-I', '-c', 'pass'], b'', time.monotonic()+6)

    def test_sigterm_during_parser_reaps_child_before_failed_report(self):
        with self.candidate({'a.py': b'a=1'}) as (path, root, _):
            marker = root.parent / 'pid'
            driver = (
                'import sys,os;sys.path.insert(0,' + repr(str(Path(preflight.__file__).parent)) + ');'
                'import pr_repair_preflight as p;'
                'p.PARSERS["python"]=' + repr('import os,time;open(' + repr(str(marker)) + ',"w").write(str(os.getpid()));time.sleep(30)') + ';'
                'raise SystemExit(p.main())'
            )
            process = subprocess.Popen([sys.executable, '-B', '-c', driver],
                env=dict(os.environ, HARNESS_REPAIR_MANIFEST=str(path)), stdout=subprocess.PIPE, stderr=subprocess.PIPE)
            try:
                limit = time.monotonic()+5
                while not marker.exists() and time.monotonic() < limit: time.sleep(.01)
                self.assertTrue(marker.exists())
                child = int(marker.read_text())
                process.send_signal(signal.SIGTERM)
                out, err = process.communicate(timeout=6)
                self.assertEqual(process.returncode, 1, err)
                self.assertEqual(json.loads(out)['error'], 'preflight_cancelled')
                with self.assertRaises(ProcessLookupError): os.kill(child, 0)
            finally:
                if process.poll() is None: process.kill(); process.wait(timeout=3)
                process.stdout.close(); process.stderr.close()

    def test_candidate_symlink_ancestors_and_special_files_rejected(self):
        for mode in ['filelink', 'directorylink', 'fifo', 'rootlink']:
            with self.subTest(mode=mode), self.candidate({'d/a.py': b'a=1'}) as (path, root, manifest):
                if mode == 'filelink':
                    p = root / 'd/a.py'; p.unlink(); p.symlink_to(path)
                elif mode == 'directorylink':
                    (root / 'd').rename(root / 'old'); (root / 'd').symlink_to(root / 'old')
                elif mode == 'rootlink':
                    alias = root.parent / 'alias'; alias.symlink_to(root); manifest['source_root'] = str(alias); path.write_text(json.dumps(manifest))
                else:
                    p = root / 'd/a.py'; p.unlink(); os.mkfifo(p)
                with self.assertRaises((OSError, ValueError)): preflight.run(path)

    def test_deletion_present_or_symlink_parent_rejected(self):
        with self.candidate(deletions=['gone.py']) as (path, root, _):
            (root / 'gone.py').write_text('x')
            with self.assertRaisesRegex(ValueError, 'still_present'): preflight.run(path)
        with self.candidate(deletions=['dir/gone.py']) as (path, root, _):
            (root / 'dir').symlink_to(path.parent)
            with self.assertRaises(OSError): preflight.run(path)

    def test_same_file_moved_into_replaced_parent_rejected_after_check(self):
        with self.candidate({'d/a.py': b'a=1'}) as (path, root, _):
            def mutate(*args):
                (root / 'd').rename(root / 'old'); (root / 'd').mkdir()
                (root / 'old/a.py').rename(root / 'd/a.py')
                return {'status': 'passed'}
            with patch.object(preflight, 'check_syntax', mutate):
                with self.assertRaisesRegex(ValueError, 'candidate_changed'): preflight.run(path)

    def test_manifest_mutation_and_source_mutation_after_check_fail(self):
        for target in ['manifest', 'source']:
            with self.subTest(target=target), self.candidate({'a.py': b'a=1'}) as (path, root, _):
                def mutate(*args):
                    if target == 'manifest': path.write_bytes(path.read_bytes() + b' ')
                    else: (root / 'a.py').write_bytes(b'a=2')
                    return {'status': 'passed'}
                with patch.object(preflight, 'check_syntax', mutate), self.assertRaises(ValueError): preflight.run(path)

    def test_missing_optional_parser_is_explicitly_unsupported(self):
        with self.candidate({'a.js': b'const x=1', 'a.sh': b'echo ok'}) as (path, _, _), patch.object(preflight.shutil, 'which', return_value=None):
            result = preflight.run(path)
            self.assertEqual(result['status'], 'not_locally_validated')
            self.assertEqual({r['reason'] for r in result['unsupported']}, {'node_unavailable', 'bash_unavailable'})

    @unittest.skipUnless(preflight.shutil.which('bash', path=preflight.TRUSTED_PATH), 'bash unavailable')
    def test_actual_shell_syntax_without_env_startup_or_script_execution(self):
        with self.candidate({'a.sh': b'touch "$HOME/should-not-exist"\n'}) as (path, root, _):
            startup = root.parent / 'startup'; sentinel = root.parent / 'executed'
            startup.write_text('touch ' + str(sentinel))
            with patch.dict(os.environ, {'BASH_ENV': str(startup), 'ENV': str(startup)}):
                self.assertEqual(preflight.run(path)['status'], 'syntax_passed')
            self.assertFalse(sentinel.exists())
        with self.candidate({'a.sh': b'if then\n'}) as (path, _, _):
            self.assertEqual(preflight.run(path)['status'], 'failed')

    @unittest.skipUnless(preflight.shutil.which('node', path=preflight.TRUSTED_PATH), 'node unavailable')
    def test_actual_node_cjs_esm_and_ambiguous_js_no_execution_or_node_options(self):
        files = {'a.cjs': b'require("missing");', 'a.mjs': b'import missing from "missing";', 'a.js': b'export const x=1;'}
        with self.candidate(files) as (path, root, _):
            sentinel = root.parent / 'executed'; injection = root.parent / 'inject.cjs'
            injection.write_text('require("fs").writeFileSync(' + json.dumps(str(sentinel)) + ',"bad");')
            with patch.dict(os.environ, {'NODE_OPTIONS': '--require=' + str(injection)}):
                result = preflight.run(path)
            self.assertEqual(result['status'], 'syntax_passed'); self.assertFalse(sentinel.exists())
        with self.candidate({'bad.js': b'function ( {'}) as (path, _, _):
            self.assertEqual(preflight.run(path)['status'], 'failed')

    def test_actual_timeout_and_output_cap_reap_owned_children(self):
        result = preflight._command([sys.executable, '-I', '-c', 'import time;time.sleep(30)'], b'', time.monotonic() + 4.08)
        self.assertEqual(result['reason'], 'timeout'); self.assertNotEqual(result['exit_code'], 0)
        self.assertTrue(result['cleanup']['leader_reaped']); self.assertTrue(result['cleanup']['group_absent'])
        result = preflight._command([sys.executable, '-I', '-c', 'import sys;sys.stdout.write("x"*100000)'], b'', time.monotonic() + 6)
        self.assertEqual(result['reason'], 'output_limit'); self.assertTrue(result['cleanup']['group_absent'])

    def test_expired_preparation_does_not_spawn(self):
        with patch.object(preflight.subprocess, 'Popen') as spawn:
            with self.assertRaises(TimeoutError): preflight._command(['unused'], b'', time.monotonic() + 3.9)
            spawn.assert_not_called()

    def test_one_absolute_deadline_is_shared_by_all_files(self):
        with self.candidate({'a.py': b'a=1', 'b.json': b'{}'}) as (path, _, _):
            deadlines = []
            def syntax(kind, raw, deadline): deadlines.append(deadline); return {'status': 'passed'}
            with patch.object(preflight, 'check_syntax', syntax): preflight.run(path)
            self.assertEqual(len(deadlines), 2); self.assertEqual(deadlines[0], deadlines[1])

    def test_cli_uses_exact_protected_manifest_path_and_structured_scope(self):
        with self.candidate({'a.py': b'a=1'}) as (path, _, manifest):
            env = dict(os.environ, HARNESS_REPAIR_MANIFEST=str(path), PYTHONDONTWRITEBYTECODE='1')
            done = subprocess.run([sys.executable, '-B', str(Path(preflight.__file__))], env=env, capture_output=True, timeout=25)
            self.assertEqual(done.returncode, 0, done.stderr)
            report = json.loads(done.stdout)
            self.assertEqual(report['candidate_sha256'], manifest['candidate_sha256'])
            self.assertFalse(report['functional_acceptance']); self.assertEqual(report['scope'], 'changed_files_syntax_only')


if __name__ == '__main__':
    unittest.main()
